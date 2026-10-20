"""Saved success receipts must not turn unchecked table items into release proof."""
from contextlib import ExitStack
import json
import unittest
from unittest.mock import MagicMock, patch

from app.services import content_deployment_service as service
from app.services.common_result_exit_service import seal_submission


def items_report(*codes):
    return dict(schema_version="check_items/v1",
                items=[dict(object_id=str(i), check_id="check", conclusion_code=code,
                            completion_state="not_checked" if code == "not_checked" else "done")
                       for i, code in enumerate(codes)],
                completion=dict(counts={code: codes.count(code) for code in set(codes)},
                                host_missing_pairs=codes.count("not_checked")))


class ContentProofCoverageTests(unittest.TestCase):
    def setUp(self):
        self.conn = MagicMock()
        self.refs = dict(skill_id="skill", skill_version_id="version", owner_user_id="owner",
                         release_metadata=dict(deployment_id="dep"),
                         judge_refs=dict(skill_id="judge", skill_version_id="judge-version"))
        self.item = dict(asset_key="asset", family="general_skill", status="validation_required",
                         content_hash="content", target_refs_json=json.dumps(self.refs))
        self.run = self.saved_run(items_report("no_concern"))
        self.children = []
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(service, "_load_deployment", return_value=dict(status="validation_required")))
        stack.enter_context(patch.object(service, "_check_general_target"))
        stack.enter_context(patch.object(service, "_check_general_batch_target"))
        stack.enter_context(patch.object(service, "_items", return_value=[]))
        stack.enter_context(patch.object(service, "_general_material_fingerprint", return_value="material"))
        stack.enter_context(patch.object(service, "fetch_one", side_effect=self.fetch))
        stack.enter_context(patch.object(service, "fetch_all", side_effect=lambda *args: self.children))
        stack.enter_context(patch.object(service, "get_content_deployment", side_effect=self.project))

    def saved_run(self, obj, *, child=False):
        version = "judge-version" if child else "version"
        run_id = "child" if child else "run"
        sealed = seal_submission(dict(output="Public fixture", output_object=obj, trace={}),
                                 run_id=run_id, version=dict(skill_version_id=version))
        return dict(run_id=run_id, skill_id="judge" if child else "skill", skill_version_id=version,
                    user_id="owner", status="success", run_purpose="studio_eval", ended_at="fixture",
                    inputs_json=json.dumps(dict(input_text="fixture")),
                    skill_version_snapshot_json=json.dumps(dict(content_release_proof=dict(
                        schema_version="content_release_target_run/v1", deployment_id="dep",
                        content_hash="content", material_hash="material"))),
                    output=sealed["output"], output_object_json=json.dumps(obj),
                    agent_trace_json=json.dumps(sealed["trace"]))

    def fetch(self, conn, sql, params=None):
        if "FROM content_deployment_items WHERE import_id=%s AND asset_key=%s" in sql:
            return self.item
        if "FROM general_runs" in sql:
            return self.run
        if "FROM skills WHERE" in sql:
            return dict(skill_id="skill")
        if "FROM skill_versions WHERE" in sql:
            return dict(skill_version_id="version")
        if "COUNT(*)" in sql:
            return dict(n=0)
        raise AssertionError("unexpected proof query")

    def project(self, *args):
        for call in self.conn.execute.call_args_list:
            sql, params = call.args
            if "status='validation_failed'" in sql:
                return dict(status="validation_failed", error_code=params[0], detail=params[1])
        return dict(status="ready_to_activate")

    def validate(self):
        return service.validate_content_deployment_asset(self.conn, "dep", asset_key="asset", proof_run_id="run")

    def assert_rejected(self, count):
        result = self.validate()
        self.assertTrue(result.get("error_code") == "general_saved_version_proof_not_checked",
                        "unchecked proof was accepted or misclassified")
        self.assertTrue(str(count) in result.get("detail", "") and "重跑" in result.get("detail", ""),
                        "unchecked count or rerun instruction missing")
        self.assertTrue(not any("SET status='validated'" in c.args[0] for c in self.conn.execute.call_args_list),
                        "unchecked proof marked asset validated")

    def test_success_with_all_sixteen_unchecked_rejected(self):
        self.run = self.saved_run(items_report(*(["not_checked"] * 16)))
        self.assert_rejected(16)

    def test_mixed_checked_and_unchecked_rejected(self):
        self.run = self.saved_run(items_report("no_concern", "not_checked", "manual_required"))
        self.assert_rejected(1)

    def test_completion_count_catches_counted_only_items(self):
        obj = items_report("no_concern")
        obj["completion"]["counts"]["not_checked"] = 16
        self.run = self.saved_run(obj)
        self.assert_rejected(16)

    def test_complete_and_manual_results_still_validate(self):
        for code in ("no_concern", "manual_required", "not_applicable", "out_of_scope", "issue"):
            with self.subTest(code=code):
                self.conn.reset_mock()
                self.run = self.saved_run(items_report(code))
                self.assertTrue(self.validate()["status"] == "ready_to_activate", "complete proof rejected")

    def test_table_batch_saved_reports_count_without_duplicate_children(self):
        obj = dict(reports=[dict(status="success", result=dict(check_items_report=items_report(
            "not_checked", "not_checked"))), dict(status="success", result=dict(
                check_items_report=items_report("not_checked")))])
        self.run = self.saved_run(obj)
        self.assert_rejected(3)

    def test_checker_report_and_table_summary_unchecked_rejected(self):
        reports = [dict(schema_version="check_runner/v1", completion=dict(counts=dict(not_checked=16))),
                   dict(check_runner_summary=dict(cells=dict(not_checked=16)))]
        for obj in reports:
            with self.subTest(shape=next(iter(obj))):
                self.conn.reset_mock()
                self.run = self.saved_run(obj)
                self.assert_rejected(16)

    def test_batch_child_coverage_checked_even_when_parent_is_text(self):
        self.item["family"] = "general_workflow_v2"
        self.refs["source_payload"] = dict(fixture=True)
        self.item["target_refs_json"] = json.dumps(self.refs)
        self.run = self.saved_run(dict())
        self.children = [self.saved_run(items_report(*(["not_checked"] * 16)), child=True)]
        self.assert_rejected(16)

    def test_invalid_submission_still_rejected_first(self):
        self.run["output_object_json"] = json.dumps(items_report("not_checked"))
        self.assertTrue(self.validate().get("error_code") == "general_saved_version_submission_invalid",
                        "submission integrity check bypassed")

    def test_workflow_proof_without_general_source_payload_also_checks_coverage(self):
        self.item["family"] = "general_workflow_v2"
        self.run = self.saved_run(dict(reports=[dict(result=dict(
            check_items_report=items_report(*(["not_checked"] * 16))))]))
        self.assert_rejected(16)


if __name__ == "__main__":
    unittest.main()
