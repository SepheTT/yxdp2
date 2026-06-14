"""A2.2/A2.3: evidence_convergence_json column DDL + plumbing (DB tests).

Requires a reachable PostgreSQL (PG_DSN). DB-mutating tests run inside a single
transaction that is rolled back in tearDown — fully isolated, nothing persists,
no fixed identifiers (UUID skill_code/name).
"""
from __future__ import annotations

import json
import unittest
import uuid

from app.core.database import fetch_one, get_conn


class TestEclColumn(unittest.TestCase):
    def test_column_exists(self):
        with get_conn() as conn:
            row = fetch_one(
                conn,
                """SELECT 1 FROM information_schema.columns
                   WHERE table_name = 'skill_versions'
                     AND column_name = 'evidence_convergence_json'""",
            )
            self.assertIsNotNone(
                row, "skill_versions.evidence_convergence_json column is missing"
            )


class TestEclPlumbing(unittest.TestCase):
    """evidence_convergence_json threads through create/publish/hide/eval-clone."""

    def setUp(self):
        self._ctx = get_conn()
        self.conn = self._ctx.__enter__()

    def tearDown(self):
        try:
            self.conn.rollback()  # undo everything — fully isolated, nothing persists
        finally:
            self._ctx.__exit__(None, None, None)

    def _make_skill(self) -> str:
        from app.services.skill_service import create_skill

        code = f"t-ecl-{uuid.uuid4().hex[:8]}"
        return create_skill(
            self.conn,
            {
                "skill_name": code,
                "skill_code": code,
                "skill_category": "compliance",
                "applicable_review_type": "ppi_compliance",
                "execution_profile": "general_flexible",
                "skill_scope": "general",
                "capability_type": "general_assistant",
                "skill_kind": "package",
                "domain_engine": "general",
                "capability_family": "general",
                "owner_user_id": "owner-ecl-test",
                "updated_by": "ecl-test",
                "visibility_scope": "system",
            },
        )

    def _make_version(self, sid: str) -> str:
        from app.services.skill_service import create_skill_version

        return create_skill_version(
            self.conn,
            sid,
            {
                "version_label": "v",
                "runtime_mode": "deep_agent",
                "execution_protocol": "tool_runtime_v1",
                "evidence_convergence": {"enabled": True, "kb_ref": "k"},
            },
        )

    def _ecl(self, vid: str):
        return fetch_one(
            self.conn,
            "SELECT evidence_convergence_json FROM skill_versions WHERE skill_version_id = %s",
            (vid,),
        )["evidence_convergence_json"]

    def test_create_skill_version_persists_ecl(self):
        vid = self._make_version(self._make_skill())
        raw = self._ecl(vid)
        self.assertIsNotNone(raw)
        self.assertTrue(json.loads(raw)["enabled"])

    def test_publish_keeps_ecl(self):
        from app.services.skill_service import publish_version

        sid = self._make_skill()
        vid = self._make_version(sid)
        # publish_version overwrites launch_contract_json but must NOT touch ECL
        publish_version(self.conn, sid, vid, "ecl plumbing test")
        self.assertIsNotNone(self._ecl(vid), "publish_version wiped evidence_convergence_json")

    def test_eval_clone_preserves_ecl(self):
        from app.services.skill_eval_service import _clone_version_with_overlay

        vid = self._make_version(self._make_skill())
        new_vid = _clone_version_with_overlay(self.conn, vid, {"version_label": "improved"})
        raw = self._ecl(new_vid)
        self.assertIsNotNone(raw, "eval-improve clone dropped ECL")
        self.assertTrue(json.loads(raw)["enabled"])

    def test_markdown_create_persists_ecl_via_overrides(self):
        """Materialize's persistence path: create_skill_from_markdown ->
        _create_general_version reads overrides['evidence_convergence'] (materialize
        re-parses skill.pkg.json into that override on the local-upload path)."""
        from app.services.skill_service import create_skill_from_markdown

        md = "---\nname: t\nexecution_profile: general_flexible\ncategory: general\n---\n\n# t\n\nbody\n"
        code = f"t-ecl-md-{uuid.uuid4().hex[:8]}"
        res = create_skill_from_markdown(
            self.conn,
            file_name="SKILL.md",
            markdown_text=md,
            overrides={
                "skill_code": code,
                "skill_name": code,
                "owner_user_id": "owner-ecl-test",
                "evidence_convergence": {"enabled": True, "kb_ref": "k"},
            },
        )
        raw = self._ecl(res["version_id"])
        self.assertIsNotNone(raw, "_create_general_version dropped ECL from overrides")
        self.assertTrue(json.loads(raw)["enabled"])

    def test_hidden_from_non_owner_visible_to_owner(self):
        from app.schemas.auth import CurrentUser
        from app.services.skill_access_policy import filter_skill_version_fields

        skill = {"owner_user_id": "owner-x"}
        version = {"evidence_convergence_json": "{}", "skill_id": "s"}
        non_owner = CurrentUser(
            user_id="someone-else", role="member", display_name="x", auth_method="jwt"
        )
        owner = CurrentUser(user_id="owner-x", role="member", display_name="o", auth_method="jwt")
        self.assertNotIn(
            "evidence_convergence_json", filter_skill_version_fields(dict(version), non_owner, skill)
        )
        self.assertIn(
            "evidence_convergence_json", filter_skill_version_fields(dict(version), owner, skill)
        )


if __name__ == "__main__":
    unittest.main()
