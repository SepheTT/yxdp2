import json
import os
import unittest
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from app.services.run_result_status_projection import (
    classify_run_result,
    get_run_result_status_key,
    project_batch_result_facts,
    project_run_result_facts,
    read_batch_result_status_rows,
)


class RunResultStatusProjectionTests(unittest.TestCase):
    def test_type_uses_the_frozen_contract_or_report_not_the_completion_label(self):
        self.assertEqual(classify_run_result({"schema_version": "check_items/v1"}), "check")
        self.assertEqual(classify_run_result(report={"schema_version": "check_runner/v1"}), "check")
        self.assertEqual(classify_run_result(report={"kind": "document_sections/v1"}), "check")
        self.assertEqual(classify_run_result(
            {"kind": "patient_record_report"}, {"record_writing": {}}
        ), "other")
        self.assertEqual(classify_run_result(declared_kind="other"), "other")
        self.assertEqual(classify_run_result(report={"label": "检查"}), "unknown")

    def test_record_question_uses_saved_material_plan_or_legacy_ledger_mode(self):
        report = {"encounter_ref": {"version_id": "synthetic"}, "facts": {}, "issues": []}
        self.assertEqual(classify_run_result(report=report), "check")
        self.assertEqual(classify_run_result(report={**report, "ledger_status": "not_applicable"}), "other")
        version = {"_material_plan_snapshot": {"plan": {"ledger_mode": "not_applicable"}}}
        self.assertEqual(classify_run_result(
            {"kind": "patient_record_report"}, {**report, "ledger": [{"entry_id": "navigation"}]}, version=version,
        ), "other")
        self.assertEqual(classify_run_result(
            report={**report, "schema_version": "check_items/v1"}, version=version,
        ), "check")

    def test_terminal_run_discards_stale_processing_but_keeps_published_issues(self):
        self.assertEqual(project_run_result_facts("success", "check", completion={"state": "processing", "manual_count": 3}), {
            "kind": "check", "state": "unknown", "has_issues": False,
            "needs_manual": False, "can_claim_clear": False,
        })
        facts = project_run_result_facts(
            "partial_failed", "check", completion={"state": "incomplete", "manual_count": 1},
            has_published_issues=True,
        )
        self.assertEqual((facts["state"], facts["has_issues"], facts["needs_manual"]), ("incomplete", True, True))
        self.assertFalse(project_run_result_facts(
            "success", "check", completion={"state": "complete", "issue_count": 1, "can_claim_clear": True},
        )["has_issues"])

    def test_other_success_ignores_generic_coverage_but_real_partial_delivery_is_unfinished(self):
        facts = project_run_result_facts(
            "success", "other", completion={"state": "coverage_unknown", "manual_count": 4},
        )
        self.assertEqual(facts["state"], "complete")
        self.assertFalse(facts["needs_manual"])
        self.assertFalse(facts["can_claim_clear"])
        self.assertEqual(project_run_result_facts(
            "success", "other", completion={"state": "incomplete", "record_writing": {"partial_delivery": True}},
        )["state"], "incomplete")

    def test_other_manual_uses_only_an_explicit_author_review_or_completion_count(self):
        for state, count in (("complete", 1), ("coverage_unknown", 3)):
            facts = project_run_result_facts("success", "other", author_completion={"state": state, "manual_count": count})
            self.assertTrue(facts["needs_manual"])
            self.assertNotIn("summary", facts)
            self.assertFalse(facts["can_claim_clear"])
        for state, count in (("complete", 0), ("complete", True), ("complete", "3"), ("processing", 3)):
            self.assertFalse(project_run_result_facts(
                "success", "other", author_completion={"state": state, "manual_count": count}
            )["needs_manual"])
        manual = project_run_result_facts("success", "other",
            author_completion={"state": "complete", "needs_manual": True})
        self.assertTrue(manual["needs_manual"])
        self.assertNotIn("summary", manual)
        self.assertFalse(project_run_result_facts(
            "success", "other", author_completion={"needs_manual": True}
        )["needs_manual"])

    def test_result_status_precedes_fallback_execution_and_matches_public_filters(self):
        check = {"kind": "check", "state": "incomplete", "has_issues": True, "needs_manual": True}
        self.assertEqual(get_run_result_status_key("running", check), "running")
        self.assertEqual(get_run_result_status_key("cancelled", check), "issue")
        self.assertEqual(get_run_result_status_key("success", {**check, "has_issues": False}), "unfinished")
        self.assertEqual(get_run_result_status_key("success", {"kind": "other", "needs_manual": True}), "manual")
        self.assertEqual(get_run_result_status_key("success", {"kind": "check", "state": "coverage_unknown"}), "manual")
        self.assertEqual(get_run_result_status_key("success", {"kind": "check", "state": "complete", "can_claim_clear": True}), "clear")
        self.assertEqual(get_run_result_status_key("success"), "completed")
        self.assertIsNone(get_run_result_status_key("unknown", check))

    def test_lightweight_batch_does_not_publish_candidate_issues_or_clear(self):
        issue = project_run_result_facts("success", "check",
            completion={"state": "complete", "issue_count": 1}, has_published_issues=True)
        clear = project_run_result_facts("success", "check",
            completion={"state": "complete", "can_claim_clear": True})
        neutral = {"kind": "check", "state": "unknown", "has_issues": False,
                   "needs_manual": False, "can_claim_clear": False}
        for facts in (issue, clear):
            items = [{"facts": facts, "active_child": False}]
            self.assertEqual(project_batch_result_facts("success", "check", items, expected_count=1), neutral)
        self.assertEqual(project_batch_result_facts("success", "other", [])["state"], "unknown")
        self.assertEqual(project_batch_result_facts("running", "check", [])["state"], "processing")
        self.assertEqual(project_batch_result_facts("cancelled", "check", [])["state"], "incomplete")

    def test_formal_detail_preserves_published_issue_even_if_the_frozen_ledger_has_missing_rows(self):
        items = [
            {"facts": project_run_result_facts("success", "check",
                completion={"state": "coverage_unknown"}, has_published_issues=True), "active_child": False},
            {"facts": project_run_result_facts("failed", "check"), "active_child": False},
            {"facts": None, "active_child": False},
        ]
        expected = {"kind": "check", "state": "incomplete", "has_issues": True,
                    "needs_manual": True, "can_claim_clear": False}
        detail = project_batch_result_facts("success", "check", items, expected_count=4, result_source="formal_detail")
        self.assertEqual(detail, expected)

    def test_batch_requires_all_clear_proofs_and_only_serves_verified_active_child(self):
        clear = project_run_result_facts("success", "check", completion={
            "state": "complete", "coverage_known": True, "can_claim_clear": True,
        })
        check_item = {"facts": clear, "active_child": False}
        formal = {"expected_count": 2, "result_source": "formal_detail"}
        self.assertTrue(project_batch_result_facts("success", "check", [check_item, check_item], **formal)["can_claim_clear"])
        self.assertFalse(project_batch_result_facts("success", "check", [check_item], **formal)["can_claim_clear"])
        for count in (None, True, 0, 3):
            self.assertFalse(project_batch_result_facts(
                "success", "check", [check_item, check_item], expected_count=count, result_source="formal_detail",
            )["can_claim_clear"])
        self.assertFalse(project_batch_result_facts("success", "check", [check_item, {
            "facts": None, "active_child": False,
        }], **formal)["can_claim_clear"])
        active = project_run_result_facts("running", "check")
        self.assertEqual(project_batch_result_facts("success", "check", [
            {"facts": active, "active_child": False}
        ], **formal)["state"], "incomplete")
        self.assertEqual(project_batch_result_facts("success", "check", [
            {"facts": active, "active_child": True}
        ], **formal)["state"], "processing")


class BatchResultStatusQueryTests(unittest.TestCase):
    def test_table_and_record_rows_share_one_query_with_exact_parent_pins(self):
        tag = f"ux-base-{uuid4().hex}"
        record, table, wrong_parent, child, table_child = (
            f"{tag}-{suffix}" for suffix in ("record", "table", "wrong", "child", "table-child")
        )
        with psycopg.connect(os.environ["TEST_PG_DSN"], row_factory=dict_row) as conn:
            try:
                conn.execute("""
                    INSERT INTO skills(skill_id, skill_code, skill_name, skill_category, applicable_review_type,
                                       created_at, updated_at)
                    VALUES (%s, %s, 'Synthetic', 'general', 'general_task', '2026-01-01', '2026-01-01')
                """, (tag, tag))
                for run_id, parent in [(record, None), (table, None), (wrong_parent, None),
                                       (child, record), (table_child, table)]:
                    inputs = {
                        record: {"_batch_check": {"inputs": {"encounters": [{"version_id": "first"}, {"version_id": "second"}]}}},
                        table: {"_table_review": {"item_count": 3}},
                    }.get(run_id)
                    conn.execute("""
                        INSERT INTO general_runs(run_id, skill_id, input_text, status, created_at, parent_run_id,
                                                 completion_state, completion_summary_json, options_json, inputs_json)
                        VALUES (%s, %s, '', 'success', '2026-01-01', %s, 'coverage_unknown', '{"state":"coverage_unknown"}', %s, %s)
                    """, (run_id, tag, parent, json.dumps({
                        "_table_object_binding": {"item_key": "row-1", "parent_run_id": table}
                    }) if run_id == table_child else None, json.dumps(inputs) if inputs else None))
                for parent, index, profile, direct_child, result in [
                    (record, 0, "encounter_batch_v1", child, None),
                    (table, 1, "user_table_review/v1", None, '{"result":{"child_run_id":"' + table_child + '"}}'),
                    # Legacy table reference to a different parent's child must not read that child's facts.
                    (wrong_parent, 2, "user_table_review/v1", None, '{"child_run":{"run_id":"' + child + '"}}'),
                ]:
                    conn.execute("""
                        INSERT INTO workflow_v2_iteration_items(parent_run_id, iteration_node_id, item_index,
                            profile, child_run_id, result_json, encounter_id, version_id, item_key, frozen_input_json,
                            status, created_at, updated_at)
                        VALUES (%s, 'judge', %s, %s, %s, %s, %s, %s, %s, %s, 'success', '2026-01-01', '2026-01-01')
                    """, (parent, index, profile, direct_child, result,
                          *(("synthetic-encounter", "synthetic-version", None, None) if parent == record
                            else (None, None, f"row-{index}", "{}"))))
                page = {row["parent_run_id"]: row for row in read_batch_result_status_rows(conn, [record, table])}
                single, = read_batch_result_status_rows(conn, [table])
                self.assertEqual(single, page[table])
                self.assertEqual(single["child_run_id"], table_child)
                self.assertEqual(single["completion_state"], "coverage_unknown")
                self.assertEqual(single["bound_item_key"], single["item_key"])
                self.assertEqual(single["bound_parent_run_id"], table)
                self.assertEqual(single["expected_count"], 3)
                self.assertEqual(page[record]["child_run_id"], child)
                self.assertEqual(page[record]["expected_count"], 2)
                self.assertNotIn(wrong_parent, page)
                wrong, = read_batch_result_status_rows(conn, [wrong_parent])
                self.assertIsNone(wrong["child_run_id"])
                self.assertIsNone(wrong["completion_summary_json"])
                self.assertIsNone(wrong["expected_count"])
                self.assertEqual(read_batch_result_status_rows(conn, []), [])
            finally:
                conn.rollback()


if __name__ == "__main__":
    unittest.main()
