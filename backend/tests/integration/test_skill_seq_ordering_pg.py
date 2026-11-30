"""Exercise the production list queries against an isolated PostgreSQL schema."""
from __future__ import annotations

import json
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1.capability_library import router as capability_router
from app.api.v1.skills import router as skills_router
from app.core.database import execute, fetch_one, get_conn
from app.core.database_pg import init_pg_tables, skills
from app.schemas.auth import CurrentUser
from app.services.capability_library_service import _candidate_rows, list_capability_library
from app.services.skill_service import list_skills
from backend.tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


FIXTURES = [
    # id, seq, update day, display name, category
    ("high", 10, 1, "Z seq-fixture", "用药"),
    ("two", 2, 8, "C seq-fixture", "收费"),
    ("tie-a", 2, 7, "A seq-fixture", "检验"),
    ("tie-z", 2, 7, "B seq-fixture", "用药"),
    ("zero", 0, 9, "D seq-fixture", "收费"),
    ("negative", -3, 10, "E seq-fixture", "检验"),
    ("null-new", None, 11, "F seq-fixture", "用药"),
    ("null-old", None, 6, "G seq-fixture", "收费"),
]
SQL_ORDER = ["high", "two", "tie-a", "tie-z", "zero", "negative", "null-new", "null-old"]
CAPABILITY_ORDER = ["high", "two", "tie-z", "tie-a", "zero", "negative", "null-new", "null-old"]
# Mainline order (updated_at desc, skill_id desc) — unchanged unless seq is requested.
MAINLINE_ORDER = ["null-new", "negative", "zero", "two", "tie-z", "tie-a", "null-old", "high"]
MAINLINE_SQL_ORDER = ["null-new", "negative", "zero", "two", "tie-a", "tie-z", "null-old", "high"]


class SkillSeqOrderingPgTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix="test_skill_seq")

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def setUp(self):
        self.conn = self.enterContext(get_conn())
        self.addCleanup(self.conn.rollback)
        self.actor = CurrentUser(user_id="seq-user", role="member", display_name="Test", auth_method="test")
        self.subject = {"user_id": self.actor.user_id, "role": self.actor.role}
        for index, (sid, seq, day, name, category) in enumerate(FIXTURES):
            stamp = f"2026-01-{day:02d}T00:00:00Z"
            profile = {"schema_version": "agent_product_profile_v1", "agent_enabled": True,
                       "display_name": name, "short_description": "seq-fixture", "use_cases": ["seq-fixture"],
                       "product_category": category, "tags": []}
            execute(self.conn, """INSERT INTO skills(
                skill_id,seq,skill_name,skill_code,skill_category,applicable_review_type,
                status,execution_profile,skill_scope,visibility_scope,owner_user_id,updated_by,
                agent_product_profile_json,created_at,updated_at
            ) VALUES(%s,%s,%s,%s,%s,'general_task','published','general_flexible','general',
                     'system','system','system',%s::jsonb,%s,%s)""",
                (sid, seq, name, sid, category, json.dumps(profile), stamp, stamp))
            # Two published versions ensure list ordering never changes latest-version selection.
            for label, version_day in (("old", 1), ("new", 2)):
                execute(self.conn, """INSERT INTO skill_versions(
                    skill_version_id,skill_id,version_label,is_published,clinical_intent,
                    runtime_mode,runtime_status,bundle_status,input_schema_json,output_object_types_json,created_at
                ) VALUES(%s,%s,%s,1,'seq-fixture','default','ready','ready','{"fields":[]}',
                         '["text"]',%s)""",
                    (f"{sid}-{label}", sid, label, f"2025-12-{version_day:02d}T00:00:00Z"))
            execute(self.conn, """INSERT INTO skill_market_listings(
                listing_id,skill_id,version_id,status,display_name,tags,install_count,created_at,updated_at
            ) VALUES(%s,%s,%s,'published',%s,'[]',%s,%s,%s)""",
                (f"listing-{sid}", sid, f"{sid}-new", name, 100 - index, stamp, stamp))
            for user_id in ("seq-user", "system"):
                execute(self.conn, """INSERT INTO skill_installs(
                    install_id,user_id,listing_id,installed_skill_id,installed_version_id,
                    pin_version,status,installed_at,updated_at
                ) VALUES(%s,%s,%s,%s,%s,FALSE,'active',%s,%s)""",
                    (f"{user_id}-{sid}", user_id, f"listing-{sid}", sid, f"{sid}-new", stamp, stamp))
        # A larger priority must not bypass the existing entitlement predicate.
        execute(self.conn, """INSERT INTO skills(
            skill_id,seq,skill_name,skill_code,skill_category,applicable_review_type,
            status,execution_profile,visibility_scope,owner_user_id,created_at,updated_at
        ) VALUES('hidden',999,'hidden seq-fixture','hidden','用药','general_task',
                 'published','general_flexible','user','other','2026-01-20','2026-01-20')""")

    @staticmethod
    def ids(rows, key="skill_id"):
        return [row[key] for row in rows]

    def skills(self, **kwargs):
        return list_skills(self.conn, user_id="seq-user", role="member", keyword="seq-fixture", **kwargs)

    def capabilities(self, **kwargs):
        return list_capability_library(self.conn, subject=self.subject, query="seq-fixture", **kwargs)

    def test_default_and_updated_at_keep_mainline_order_seq_only_on_request(self):
        candidates = _candidate_rows(self.conn, subject=self.subject)
        self.assertEqual(self.ids(candidates), MAINLINE_SQL_ORDER)
        self.assertEqual(self.ids(self.capabilities()["items"]), MAINLINE_ORDER)
        for sort, expected in (("updated_at", MAINLINE_ORDER), ("seq", CAPABILITY_ORDER)):
            rows = []
            for page in (1, 2, 3):
                result = self.capabilities(sort=sort, page=page, page_size=3)
                self.assertEqual(result["total"], 8)
                rows.extend(result["items"])
            self.assertEqual(self.ids(rows), expected, sort)
            self.assertEqual(len(set(self.ids(rows))), 8)
            self.assertTrue(all(row["resolved_version_id"] == f"{row['skill_id']}-new" for row in rows))
        seq_rows = self.capabilities(sort="seq")["items"]
        self.assertEqual([row["seq"] for row in seq_rows], [10, 2, 2, 2, 0, -3, None, None])

    def test_null_seq_preserves_old_order_and_permission_filter_counts(self):
        before = self.capabilities(category="用药")
        execute(self.conn, "UPDATE skills SET seq = NULL")
        after = self.capabilities(category="用药")
        for key in ("total", "facets", "kind_facets", "lifecycle_facets"):
            self.assertEqual(before[key], after[key])
        self.assertEqual(after["total"], 3)
        self.assertNotIn("hidden", self.ids(after["items"]))
        self.assertEqual(self.ids(self.skills()),
            ["null-new", "negative", "zero", "two", "tie-a", "tie-z", "null-old", "high"])
        self.assertEqual(self.ids(self.capabilities()["items"]),
            ["null-new", "negative", "zero", "two", "tie-z", "tie-a", "null-old", "high"])

    def test_both_http_list_contracts_return_integer_or_null_seq(self):
        app = FastAPI()
        app.include_router(skills_router, prefix="/api/v1")
        app.include_router(capability_router, prefix="/api/v1")
        app.dependency_overrides[get_db] = lambda: self.conn
        app.dependency_overrides[get_current_user] = lambda: self.actor
        with TestClient(app) as client:
            skills_response = client.get("/api/v1/skills?keyword=seq-fixture&sort_by=updated_at&sort_order=desc")
            capability_response = client.get("/api/v1/capability-library?sort=updated_at&q=seq-fixture&page_size=48")
            seq_response = client.get("/api/v1/capability-library?sort=seq&q=seq-fixture&page_size=48")
        self.assertEqual(skills_response.status_code, 200)
        self.assertEqual(capability_response.status_code, 200)
        # Hospital branch: seq ordering is ported for the capability library only;
        # the mainline /skills list keeps its own order (seq ordering of other
        # lists is left to the colleague, see HANDOVER).
        capability_rows = capability_response.json()["data"]["items"]
        self.assertEqual(self.ids(capability_rows), MAINLINE_ORDER)
        seq_rows = seq_response.json()["data"]["items"]
        self.assertEqual(self.ids(seq_rows), CAPABILITY_ORDER)
        self.assertEqual([row["seq"] for row in seq_rows], [10, 2, 2, 2, 0, -3, None, None])


class CapabilityGroupFilterAndTagPgTests(SkillSeqOrderingPgTests):
    """Hospital wiring: agent-group filter and the skills.tag endpoints."""

    def test_group_filter_keeps_only_members_of_the_viewers_own_group(self):
        execute(self.conn, """INSERT INTO mda_agent_groups(id,name,created_by) VALUES
            ('g-own','own','seq-user'),('g-other','other','someone-else')""")
        execute(self.conn, """INSERT INTO mda_agent_group_members(group_id,agent_id,idx,created_by) VALUES
            ('g-own','high',0,'seq-user'),('g-own','two',1,'seq-user'),('g-other','zero',0,'someone-else')""")
        inside = self.capabilities(agent_group_id="g-own")
        self.assertEqual(sorted(self.ids(inside["items"])), ["high", "two"])
        self.assertEqual(inside["total"], 2)
        self.assertNotIn("zero", self.ids(inside["items"]))  # outside the group
        self.assertEqual(self.capabilities(agent_group_id="g-other")["items"], [])
        self.assertEqual(self.capabilities()["total"], 8)

    def test_tag_read_write_is_owner_or_admin_and_empty_clears(self):
        from app.services.capability_library_service import get_skill_tag, set_skill_tag

        with self.assertRaises(PermissionError):
            set_skill_tag(self.conn, skill_id="high", tag="x", subject=self.subject)
        admin = {"user_id": "admin-user", "role": "admin"}
        self.assertEqual(set_skill_tag(self.conn, skill_id="high", tag=" 重点 ", subject=admin),
                         {"skill_id": "high", "tag": "重点"})
        self.assertEqual(get_skill_tag(self.conn, skill_id="high", subject=admin)["tag"], "重点")
        item = next(row for row in self.capabilities()["items"] if row["skill_id"] == "high")
        self.assertEqual(item["tag"], "重点")
        owner = {"user_id": "other", "role": "member"}
        self.assertEqual(set_skill_tag(self.conn, skill_id="hidden", tag="自建", subject=owner)["tag"], "自建")
        self.assertEqual(set_skill_tag(self.conn, skill_id="high", tag="", subject=admin)["tag"], "")
        with self.assertRaises(LookupError):
            get_skill_tag(self.conn, skill_id="missing", subject=admin)
        with self.assertRaises(ValueError):
            set_skill_tag(self.conn, skill_id="high", tag="长" * 41, subject=admin)

    def test_tag_http_contract(self):
        app = FastAPI()
        app.include_router(capability_router, prefix="/api/v1")
        app.dependency_overrides[get_db] = lambda: self.conn
        admin = CurrentUser(user_id="admin-user", role="admin", display_name="A", auth_method="test")
        app.dependency_overrides[get_current_user] = lambda: admin
        with TestClient(app) as client:
            patched = client.patch("/api/v1/capability-library/high/tag", json={"tag": "门诊"})
            self.assertEqual(patched.status_code, 200, patched.text)
            self.assertEqual(patched.json()["data"], {"skill_id": "high", "tag": "门诊"})
            self.assertEqual(client.get("/api/v1/capability-library/high/tag").json()["data"]["tag"], "门诊")
            self.assertEqual(client.patch("/api/v1/capability-library/missing/tag", json={"tag": "x"}).status_code, 404)
            app.dependency_overrides[get_current_user] = lambda: self.actor
            self.assertEqual(client.patch("/api/v1/capability-library/high/tag", json={"tag": "x"}).status_code, 403)


class SkillSeqMigrationPgTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix="test_skill_seq_upgrade")

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def test_upgrade_twice_keeps_old_rows_null_without_default(self):
        self.assertTrue(skills.c.seq.nullable)
        self.assertIsNone(skills.c.seq.server_default)
        with get_conn() as conn:
            execute(conn, "ALTER TABLE skills DROP COLUMN seq")
            execute(conn, """INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,
                applicable_review_type,updated_by,created_at,updated_at)
                VALUES('legacy','Legacy','legacy','general','general_task','admin','old-created','old-updated')""")
            before = fetch_one(conn, "SELECT * FROM skills WHERE skill_id='legacy'")
            conn.commit()
        init_pg_tables()
        init_pg_tables()
        with get_conn() as conn:
            after = fetch_one(conn, "SELECT * FROM skills WHERE skill_id='legacy'")
            self.assertIsNone(after.pop("seq"))
            self.assertEqual(after, before)
            column = fetch_one(conn, """SELECT data_type,is_nullable,column_default
                FROM information_schema.columns
                WHERE table_schema = current_schema() AND table_name='skills' AND column_name='seq'""")
            self.assertEqual(column, {"data_type": "integer", "is_nullable": "YES", "column_default": None})
            execute(conn, "UPDATE skills SET seq=0 WHERE skill_id='legacy'")
            conn.commit()
        init_pg_tables()
        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, "SELECT seq FROM skills WHERE skill_id='legacy'")["seq"], 0)


if __name__ == "__main__":
    unittest.main()
