from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
import psycopg
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.rows import dict_row

from app.api.deps import get_current_user, get_db
from app.api.v1 import auth, medcase_categories, medcase_import, medcases, users
from app.api.v1.patient_records import _writer
from app.core.database_pg import init_pg_tables
from app.schemas.auth import CurrentUser
from app.services.bootstrap import ensure_seed_data
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema
from tests.integration.medcase_import_source import remote_import_service


class MedcaseImportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix="medcase_import")
        cls.addClassCleanup(tear_down_temp_pg_schema, cls)

    def setUp(self):
        self.conn = psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.app = FastAPI()
        for module in (auth, users, medcase_import, medcase_categories, medcases):
            self.app.include_router(module.router)
        self.app.dependency_overrides[get_db] = self.db
        self.app.dependency_overrides[get_current_user] = lambda: self.user
        self.app.dependency_overrides[_writer] = lambda: self.user
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def db(self):
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def add_user(self, user_id, external_id=None, role="member"):
        self.conn.execute("""INSERT INTO users(user_id,username,password_hash,role,med_ext_id,created_at,updated_at)
            VALUES (%s,%s,'unused',%s,%s,'','') ON CONFLICT (user_id) DO NOTHING""",
            (user_id, user_id, role, external_id))
        self.conn.commit()
        return CurrentUser(user_id, role, user_id, "jwt")

    def add_category(self, name, parent_id=None):
        response = self.client.post("/medcase-categories", json={"name": name, "parent_id": parent_id})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["data"]["id"]

    def test_legacy_identity_migration_and_least_privilege_mirror(self):
        self.user = self.add_user("admin", role="admin")
        self.conn.execute("UPDATE users SET med_ext_id='D100001' WHERE user_id='admin'")
        parent, child = uuid4(), uuid4()
        self.conn.execute("""INSERT INTO medcase_user_categories(id,user_id,name,parent_id)
            VALUES (%s,'admin','历史父分类',NULL),(%s,'admin','历史子分类',%s)""", (parent, child, parent))
        mcid = str(uuid4())
        self.conn.execute("INSERT INTO mda_medcase_info(id,userid) VALUES (%s,'D100001')", (mcid,))
        self.conn.execute("INSERT INTO medcase_user_category_links(user_id,category_id,medcase_id) VALUES ('admin',%s,%s)",
                          (child, mcid))
        self.conn.commit()
        for _ in range(2):
            init_pg_tables()
            ensure_seed_data(self.conn, ensure_retrieval_schema=False)
            self.conn.commit()
        owner = self.conn.execute("SELECT medcase_platform_user_id AS id, med_ext_id FROM users WHERE user_id='admin'").fetchone()
        self.assertEqual(owner["med_ext_id"], "D100001")
        self.assertEqual(self.conn.execute("SELECT platform_user_id FROM mda_medcase_info WHERE id=%s", (mcid,)).fetchone()["platform_user_id"], owner["id"])
        self.assertEqual(self.conn.execute("SELECT platform_user_id FROM mda_medcase_my WHERE id=%s", (mcid,)).fetchone()["platform_user_id"], owner["id"])
        self.assertEqual(self.conn.execute("SELECT user_id FROM medcase_user_category_links WHERE medcase_id=%s", (mcid,)).fetchone()["user_id"], str(owner["id"]))
        self.conn.commit()

        mirror = sql.Identifier(f"mirror_{uuid4().hex[:12]}")
        with self.conn.transaction():
            self.conn.execute(sql.SQL("CREATE ROLE {}").format(mirror))
            self.conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(sql.Identifier(self.schema), mirror))
            for privileges, relation in (
                ("SELECT (user_id,med_ext_id,medcase_platform_user_id)", "users"),
                ("SELECT, INSERT, UPDATE", "mda_medcase_info"),
                ("SELECT, INSERT, UPDATE", "mda_medcase_my"),
                ("SELECT, INSERT, UPDATE, DELETE", "mda_medcase_data"),
                ("SELECT (id,user_id), UPDATE (updated_at)", "medcase_user_categories"),
                ("SELECT, INSERT", "medcase_user_category_links"),
            ):
                self.conn.execute(sql.SQL("GRANT {} ON {} TO {}").format(sql.SQL(privileges), sql.Identifier(relation), mirror))
            self.conn.execute(sql.SQL("SET LOCAL ROLE {}").format(mirror))
            self.assertIsNotNone(self.conn.execute("""SELECT id FROM medcase_user_categories
                WHERE user_id=%s AND id=%s FOR KEY SHARE""", (str(owner["id"]), child)).fetchone())
            self.conn.execute("""INSERT INTO mda_medcase_info(id,userid,platform_user_id,mc_code)
                VALUES (%s,'D100001',%s,'SYN-1')
                ON CONFLICT (id) DO UPDATE SET userid=EXCLUDED.userid,
                platform_user_id=COALESCE(mda_medcase_info.platform_user_id,EXCLUDED.platform_user_id)""",
                (mcid, owner["id"]))
            self.conn.execute("""INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content)
                VALUES (%s,%s,'SUMMARY','CASE_INFO','synthetic')""", (str(uuid4()), mcid))
            self.conn.execute("""INSERT INTO medcase_user_category_links(user_id,category_id,medcase_id)
                VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""", (str(owner["id"]), child, mcid))
            self.conn.execute("RESET ROLE")
            self.conn.execute(sql.SQL("DROP OWNED BY {}").format(mirror))
            self.conn.execute(sql.SQL("DROP ROLE {}").format(mirror))

        self.assertEqual(self.client.get("/medcases", params={"category_id": str(parent)}).json()["data"]["total"], 1)
        response = self.client.get(f"/medcases/{mcid}/details")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.client.delete(f"/medcase-categories/{parent}").status_code, 200)
        self.assertEqual(self.client.get(f"/medcases/{mcid}/workspace").status_code, 200)

    def test_category_isolation_and_signed_submission(self):
        self.user = self.add_user(str(uuid4()), "SYNTH-A")
        category = self.add_category("父分类")
        child = self.add_category("子分类", category)
        self.assertEqual(self.client.patch(f"/medcase-categories/{child}", json={"name": " 新名 "}).status_code, 200)
        response = self.client.post("/medcases", json={"mc_code": "SYN-2", "category_ids": [child]})
        self.assertEqual(response.status_code, 200, response.text)
        mcid = response.json()["data"]["id"]
        self.assertEqual(self.client.get("/medcases", params={"category_id": category}).json()["data"]["total"], 1)

        original = self.user
        self.user = self.add_user(str(uuid4()))
        self.assertEqual(self.client.get("/medcase-categories").json()["data"], [])
        self.assertEqual(self.client.delete(f"/medcase-categories/{child}").status_code, 404)
        body = {"medcase_ids": [mcid], "category_ids": [child], "mode": "replace"}
        self.assertEqual(self.client.post("/medcase-categories/assign", json=body).status_code, 404)
        self.assertEqual(self.client.delete(f"/medcases/{mcid}").status_code, 403)

        key = "synthetic-key-" * 3
        with patch.dict(os.environ, {"MEDCASE_CATEGORY_SIGNING_KEY": key, "MEDCASE_IMPORT_API_URL": "http://import.test"}):
            self.assertEqual(self.client.post("/medcase-import", json={"kind": "inpatient", "mc_codes": ["A-1"]}).status_code, 422)
            self.user = original
            for kind, category_ids, path, external_codes in (
                ("inpatient", [child], "/medical-record-import/batch", ["A-1", "B-2"]),
                ("discharged", [], "/tasks/import-mc-online", "A-1,B-2"),
            ):
                with self.subTest(kind=kind), patch.object(medcase_import.httpx, "post") as post:
                    remote_result = {"success": True, "data": {"results": [{"mc_code": "A-1", "status": "failed"}]}}
                    post.return_value = httpx.Response(200, json=remote_result)
                    response = self.client.post("/medcase-import", json={
                        "kind": kind, "mc_codes": ["A-1，B-2", "A-1"], "category_ids": category_ids,
                    })
                    self.assertEqual(response.json()["data"], remote_result)
                    args, kwargs = post.call_args
                    self.assertEqual(args, (f"http://import.test/aimcapi{path}",))
                    self.assertEqual(kwargs["headers"], {
                        "X-Ext-Token": medcase_import.EXT_TOKEN, "X-User-Id": "SYNTH-A", "X-Inst-Id": "H2000",
                    })
                    self.assertEqual(kwargs["json"]["mc_codes"], external_codes)
                    encoded, signature = kwargs["json"]["category_context"].split(".")
                    self.assertEqual(signature, hmac.new(key.encode(), encoded.encode(), hashlib.sha256).hexdigest())
                    context = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
                    self.assertEqual(context["user_id"], original.user_id)
                    self.assertEqual(context["category_ids"], category_ids)
                    self.assertEqual(context["ext_user_id"], "SYNTH-A")
                    self.assertEqual(context["mc_codes"], ["A-1", "B-2"])

    def test_category_move_only_changes_direct_source_links(self):
        self.user = owner = self.add_user(str(uuid4()))
        source = self.add_category("原分类")
        child = self.add_category("子分类", source)
        target = self.add_category("目标分类")
        unrelated = self.add_category("其他分类")
        case_ids = []
        for category_ids in ([source, unrelated], [source, target], [child]):
            response = self.client.post("/medcases", json={"category_ids": category_ids})
            self.assertEqual(response.status_code, 200, response.text)
            case_ids.append(response.json()["data"]["id"])
        eligible, already_targeted, child_only = case_ids

        self.user = self.add_user(str(uuid4()))
        foreign_category = self.add_category("其他账号的分类")
        response = self.client.post("/medcase-categories/assign", json={
            "medcase_ids": [eligible], "category_ids": [foreign_category], "mode": "add",
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.user = owner

        def links():
            rows = self.conn.execute("""SELECT medcase_id, category_id::text AS category_id
                FROM medcase_user_category_links WHERE medcase_id=ANY(%s)""", (case_ids,)).fetchall()
            return {(row["medcase_id"], row["category_id"]) for row in rows}

        body = {
            "medcase_ids": [*case_ids, eligible], "category_ids": [target],
            "mode": "move", "source_category_id": source,
        }
        for override, status in (
            ({"source_category_id": None}, 422),
            ({"category_ids": []}, 422),
            ({"category_ids": [source]}, 422),
            ({"category_ids": [target, target]}, 422),
            ({"source_category_id": foreign_category}, 404),
            ({"category_ids": [foreign_category]}, 404),
        ):
            with self.subTest(override=override):
                response = self.client.post("/medcase-categories/assign", json={**body, **override})
                self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(links(), {
            (eligible, source), (eligible, unrelated), (eligible, foreign_category),
            (already_targeted, source), (already_targeted, target), (child_only, child),
        })

        for _ in range(2):
            response = self.client.post("/medcase-categories/assign", json=body)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(links(), {
                (eligible, target), (eligible, unrelated), (eligible, foreign_category),
                (already_targeted, target), (child_only, child),
            })

    def test_cross_service_signed_task_owner_contract(self):
        """Real platform bindings/signing -> remote routes -> persisted owner SQL."""
        key = "synthetic-contract-key-" * 3
        target = "http://medcase-contract.test"
        bindings = []
        for label in ("A", "B"):
            self.user = self.add_user(str(uuid4()), f"CONTRACT-{label}-{uuid4().hex[:8]}")
            category = self.add_category(f"合成分类{label}")
            identity = self.conn.execute("""SELECT medcase_platform_user_id::text AS owner, med_ext_id
                FROM users WHERE user_id=%s""", (self.user.user_id,)).fetchone()
            bindings.append((self.user, identity, category, f"CONTRACT-{label}"))

        with remote_import_service(signing_key=key, pg_dsn=os.environ["PG_DSN"]) as remote:
            requests = []

            def forward(url, **kwargs):
                self.assertEqual(url, target + "/aimcapi/tasks/import-mc-online")
                requests.append(kwargs)
                return remote.client.post(url, json=kwargs["json"], headers=kwargs["headers"])

            with patch.dict(os.environ, {"MEDCASE_CATEGORY_SIGNING_KEY": key, "MEDCASE_IMPORT_API_URL": target}), \
                    patch.object(medcase_import.auto_read, "enabled", return_value=False), \
                    patch.object(medcase_import.httpx, "post", side_effect=forward):
                for user, identity, category, code in bindings:
                    self.user = user
                    response = self.client.post("/medcase-import", json={
                        "kind": "discharged", "mc_codes": [code], "category_ids": [category],
                    })
                    self.assertEqual(response.status_code, 200, response.text)
                    result = response.json()["data"]["data"]["results"][0]
                    self.assertEqual(result["status"], "success", result)
                    sent = requests[-1]
                    self.assertEqual(sent["headers"], {
                        "X-Ext-Token": medcase_import.EXT_TOKEN,
                        "X-User-Id": identity["med_ext_id"], "X-Inst-Id": "H2000",
                    })

            from sqlalchemy import select
            from sqlalchemy.orm import Session

            with Session(remote.fixture.engine) as session:
                rows = session.execute(select(remote.fixture.TaskPO)).scalars().all()
                self.assertEqual(len(rows), 2)
                by_code = {json.loads(row.task_data)["mc_code"]: row for row in rows}
                for _, identity, category, code in bindings:
                    row = by_code[code]
                    data = json.loads(row.task_data)
                    self.assertEqual((row.userid, row.instid), (identity["med_ext_id"], "H2000"))
                    self.assertEqual((data["userid"], data["instid"]), (row.userid, row.instid))
                    context = data["category_context"]
                    self.assertEqual(context["user_id"], identity["owner"])
                    self.assertEqual(context["category_ids"], [category])
                    self.assertEqual((context["ext_user_id"], context["inst_id"]), (row.userid, row.instid))

            def assert_view(headers, scope, codes):
                response = remote.client.get("/aimcapi/tasks", headers=headers, params={"scope": scope})
                self.assertEqual(response.status_code, 200, response.text)
                data = response.json()
                self.assertEqual({task["task_entity_key"] for task in data["tasks"]}, {"sdent-" + code for code in codes})
                self.assertEqual(data["total"], len(codes))
                self.assertEqual((data["stats"]["pending"], data["stats"]["total"]), (len(codes), len(codes)))
                stats = remote.client.get("/aimcapi/tasks/stats", headers=headers, params={"scope": scope})
                self.assertEqual(stats.status_code, 200, stats.text)
                self.assertEqual(stats.json(), data["stats"])

            for request, (_, _, _, code) in zip(requests, bindings):
                assert_view(request["headers"], "mine", [code])
                assert_view(request["headers"], "all", [item[3] for item in bindings])
            assert_view({**requests[0]["headers"], "X-User-Id": "CONTRACT-UNRELATED"}, "mine", [])
            assert_view({**requests[0]["headers"], "X-Inst-Id": "OTHER-INSTITUTION"}, "mine", [])

            # Verify the route really checks signatures and header identity.
            first = requests[0]
            for headers, payload in (
                ({**first["headers"], "X-User-Id": requests[1]["headers"]["X-User-Id"]}, first["json"]),
                ({**first["headers"], "X-Inst-Id": "OTHER-INSTITUTION"}, first["json"]),
                (first["headers"], {**first["json"], "category_context": first["json"]["category_context"] + "0"}),
                (first["headers"], {**first["json"], "userid": requests[1]["headers"]["X-User-Id"]}),
            ):
                response = remote.client.post("/aimcapi/tasks/import-mc-online", headers=headers, json=payload)
                self.assertEqual(response.status_code, 403, response.text)

            # A valid signature cannot attach another platform user's category.
            encoded = first["json"]["category_context"].split(".")[0]
            context = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
            context["category_ids"] = [bindings[1][2]]
            response = remote.client.post("/aimcapi/tasks/import-mc-online", headers=first["headers"], json={
                **first["json"], "category_context": medcase_import.sign_context(context, key),
            })
            self.assertEqual(response.status_code, 404, response.text)
            assert_view(first["headers"], "all", [item[3] for item in bindings])

    def test_existing_menu_is_upgraded_once(self):
        self.add_user("admin", role="admin")
        ensure_seed_data(self.conn, ensure_retrieval_schema=False)
        self.conn.execute("DELETE FROM app_menus WHERE path='/med-cases/import'")
        ensure_seed_data(self.conn, ensure_retrieval_schema=False)
        menu = self.conn.execute("SELECT menu_id,name FROM app_menus WHERE path='/med-cases/import'").fetchone()
        self.assertEqual(menu["name"], "病案导入")
        rows = self.conn.execute("SELECT role_id FROM app_role_menus WHERE menu_id=%s", (menu["menu_id"],)).fetchall()
        self.assertEqual({row["role_id"] for row in rows}, {"member", "admin"})
        self.conn.execute("DELETE FROM app_role_menus WHERE menu_id=%s AND role_id='member'", (menu["menu_id"],))
        ensure_seed_data(self.conn, ensure_retrieval_schema=False)
        rows = self.conn.execute("SELECT role_id FROM app_role_menus WHERE menu_id=%s", (menu["menu_id"],)).fetchall()
        self.assertEqual({row["role_id"] for row in rows}, {"admin"})

    def test_admin_can_manage_external_binding_without_reseeding_on_restart(self):
        self.user = self.add_user("admin", role="admin")
        prefix = f"binding-{uuid4().hex[:10]}"
        created = self.client.post("/users", json={
            "username": prefix, "password": "synthetic-password", "med_ext_id": "  SYN-BIND  ",
        })
        self.assertEqual(created.status_code, 200, created.text)
        user_id = created.json()["data"]["user_id"]
        self.assertEqual(created.json()["data"]["med_ext_id"], "SYN-BIND")
        self.assertEqual(self.client.get("/users", params={"q": prefix}).json()["data"]["items"][0]["med_ext_id"], "SYN-BIND")

        duplicate = self.client.post("/users", json={
            "username": f"{prefix}-duplicate", "password": "synthetic-password", "med_ext_id": "SYN-BIND",
        })
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(self.client.get("/users", params={"q": f"{prefix}-duplicate"}).json()["data"]["total"], 0)
        self.assertEqual(self.client.patch("/users/admin", json={"med_ext_id": "SYN-BIND"}).status_code, 409)
        self.assertEqual(self.client.patch("/users/admin", json={"med_ext_id": "SYN\nBIND"}).status_code, 422)

        edited = self.client.patch(f"/users/{user_id}", json={"display_name": "测试账号"})
        self.assertEqual(edited.json()["data"]["med_ext_id"], "SYN-BIND")
        rebound = self.client.patch(f"/users/{user_id}", json={"med_ext_id": "SYN-NEW"})
        self.assertEqual(rebound.json()["data"]["med_ext_id"], "SYN-NEW")

        self.assertEqual(self.client.patch("/users/admin", json={"med_ext_id": "D100001"}).status_code, 200)
        unbound = self.client.patch("/users/admin", json={"med_ext_id": "  "})
        self.assertIsNone(unbound.json()["data"]["med_ext_id"])
        ensure_seed_data(self.conn, ensure_retrieval_schema=False)
        self.conn.commit()
        self.assertIsNone(self.client.get("/auth/me").json()["data"]["med_ext_id"])

        self.user = CurrentUser(user_id, "member", prefix, "jwt")
        self.assertEqual(self.client.get("/auth/me").json()["data"]["med_ext_id"], "SYN-NEW")
        self.assertEqual(self.client.patch(f"/users/{user_id}", json={"med_ext_id": "SYN-OTHER"}).status_code, 403)
