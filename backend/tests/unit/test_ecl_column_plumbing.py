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
        publish_version(self.conn, sid, vid, "ecl plumbing test", user_id="author-1")
        self.assertIsNotNone(self._ecl(vid), "publish_version wiped evidence_convergence_json")

    def test_eval_clone_preserves_ecl(self):
        from app.services.skill_eval_service import _clone_version_with_overlay

        vid = self._make_version(self._make_skill())
        new_vid = _clone_version_with_overlay(self.conn, vid, {"version_label": "improved"})
        raw = self._ecl(new_vid)
        self.assertIsNotNone(raw, "eval-improve clone dropped ECL")
        self.assertTrue(json.loads(raw)["enabled"])

    def test_markdown_create_persists_ecl_via_overrides(self):
        """Covers only the persistence leg: create_skill_from_markdown ->
        _create_general_version reads overrides['evidence_convergence']. The full
        materialize chain (skill.pkg.json re-parse -> this call) is covered separately
        by test_materialize_local_package_real_path_persists_ecl."""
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

    def test_materialize_local_package_real_path_persists_ecl(self):
        """The REAL local-package materialize path (what POST .../materialize runs).

        Every other materialize test mocks create_skill_from_markdown, which is exactly
        why two defects slipped through: (1) materialize called it with raw_text= — a
        kwarg the function doesn't accept, an unconditional TypeError; (2) the ECL
        re-parse of skill.pkg.json was never exercised end-to-end. Here
        create_skill_from_markdown runs for real against a live conn; only the
        package-registry bookkeeping (get/update + portable payload) is stubbed.
        """
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from app.services.local_skill_package_service import materialize_local_skill_package
        from app.services.skill_package_service import create_skill_package

        code = f"t-ecl-mat-{uuid.uuid4().hex[:8]}"
        skill_md = (
            "---\n"
            f"name: {code}\n"
            "description: ecl materialize test\n"
            "execution_profile: general_flexible\n"
            "category: general\n"
            "---\n\n"
            f"# {code}\n\nbody\n"
        )
        pkg_json = json.dumps(
            {"skill_code": code, "evidence_convergence": {"enabled": True, "kb_ref": "k"}}
        )
        with tempfile.TemporaryDirectory() as tmp:
            bundle_root = Path(tmp) / "bundle"
            bundle_root.mkdir(parents=True, exist_ok=True)
            (bundle_root / "SKILL.md").write_text(skill_md, encoding="utf-8")
            (bundle_root / "skill.pkg.json").write_text(pkg_json, encoding="utf-8")
            # In production the import step creates the skill_packages row before
            # materialize references it (skill_versions.package_id FK). Mirror that.
            create_skill_package(
                self.conn,
                package_id="pkg-ecl",
                owner_user_id="owner-ecl-test",
                source_type="local_upload",
                pack_format="prompt_md",
                bundle_root_path=str(bundle_root),
            )
            item = {
                "package_id": "pkg-ecl",
                "bundle_root_path": str(bundle_root),
                "pack_format": "prompt_md",
                "compatibility_status": "compatible",
                "compatibility_report": {
                    "suggested_runtime_mode": "default",
                    "suggested_execution_protocol": "code_block_v1",
                },
                "manifest": {"entry": "SKILL.md"},
                "materialized_skill_id": None,
                "materialized_version_id": None,
                "source_ref": "SKILL.md",
            }
            with patch(
                "app.services.local_skill_package_service.get_skill_package",
                side_effect=[item, {"package_id": "pkg-ecl"}],
            ), patch(
                "app.services.local_skill_package_service.update_skill_package_materialization"
            ), patch(
                "app.services.local_skill_package_service._apply_portable_method_payload_to_version"
            ):
                result = materialize_local_skill_package(
                    self.conn,
                    package_id="pkg-ecl",
                    owner_user_id="owner-ecl-test",
                    is_admin=True,
                )
        raw = self._ecl(result["version_id"])
        self.assertIsNotNone(raw, "materialize dropped ECL from skill.pkg.json")
        self.assertTrue(json.loads(raw)["enabled"])

    def test_new_version_without_payload_inherits_ecl(self):
        """Real editor/API save (POST /skills/{id}/versions) does NOT send
        evidence_convergence (it's not in CreateSkillVersionRequest). Saving a new
        version of an ECL skill must inherit ECL from the previous published version,
        not silently NULL it out."""
        from app.services.skill_service import create_skill_version, publish_version

        sid = self._make_skill()
        v1 = self._make_version(sid)  # carries evidence_convergence
        publish_version(self.conn, sid, v1, "publish v1 with ECL", user_id="author-1")
        # v2: a normal edit save — payload has NO evidence_convergence key (real API shape)
        v2 = create_skill_version(
            self.conn,
            sid,
            {
                "version_label": "v2",
                "runtime_mode": "deep_agent",
                "execution_protocol": "tool_runtime_v1",
            },
        )
        raw = self._ecl(v2)
        self.assertIsNotNone(raw, "new version silently dropped ECL (must inherit from prev published)")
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
