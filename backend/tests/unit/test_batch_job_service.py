"""Pure checks for batch job creation, control and the scheduler's patient report steps; no database."""
import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.schemas.auth import CurrentUser
from app.services import batch_job_service as service
from app.services import batch_job_worker as worker


def user(user_id="u1", role="member"):
    return CurrentUser(user_id=user_id, role=role, display_name="x", auth_method="debug")


def payload(**extra):
    return {"job_name": "药学分析", "medcase_ids": ["m1", "m2"], "agent_id": None, "group_id": None,
            "concurrency": 2, "scheduled_at": None, "request_id": "r1", **extra}


class CreateJobTests(unittest.TestCase):
    def test_same_request_id_with_other_parameters_conflicts(self):
        with patch.object(service, "execute"), \
                patch.object(service, "fetch_one", return_value={"id": "j1", "request_hash": "other"}):
            with self.assertRaises(HTTPException) as conflict:
                service.create_job(None, user(), payload(agent_id="s1"))
        self.assertEqual(conflict.exception.status_code, 409)

    def test_single_agent_creates_temporary_group_and_items_per_medcase(self):
        patients = [{"id": "m2", "patient_name": "乙", "mc_code": "B", "patient_code": None},
                    {"id": "m1", "patient_name": "甲", "mc_code": "A", "patient_code": None}]
        with patch.object(service, "execute") as write, \
                patch.object(service, "fetch_one", side_effect=[None, {"skill_name": "用药审核"}]), \
                patch.object(service, "fetch_all", return_value=patients), \
                patch("app.services.medcase_read_state.read_states", return_value={
                    "m1": {"version_id": "v1"}, "m2": {"version_id": "v2"},
                }), \
                patch.object(service, "_load_runnable_version", return_value={}), \
                patch.object(service, "_encounter_field_key", return_value="encounter"), \
                patch.object(service, "owned_job", return_value={"id": "new"}):
            service.create_job(None, user(), payload(agent_id="s1"))
        sql = [c.args[1].split()[2] for c in write.call_args_list if c.args[1].lstrip().startswith("INSERT")]
        self.assertEqual(sql, ["mda_agent_groups", "mda_agent_group_members", "batch_jobs",
                               "batch_job_patients", "batch_job_items", "batch_job_patients", "batch_job_items"])
        items = [c.args[2] for c in write.call_args_list if "INTO batch_job_items" in c.args[1]]
        self.assertEqual([(i[2], i[4], i[5]) for i in items], [("m1", "A", "s1"), ("m2", "B", "s1")])

    def test_skill_without_medcase_input_is_rejected_by_name(self):
        with patch.object(service, "execute"), \
                patch.object(service, "fetch_one", side_effect=[None, {"skill_name": "通用问答"}]), \
                patch.object(service, "fetch_all", return_value=[{"id": "m1"}, {"id": "m2"}]), \
                patch("app.services.medcase_read_state.read_states", return_value={
                    "m1": {"version_id": "v1"}, "m2": {"version_id": "v2"},
                }), \
                patch.object(service, "_load_runnable_version", return_value={}), \
                patch.object(service, "_encounter_field_key", side_effect=ValueError("agent_task_skill_not_encounter")):
            with self.assertRaises(HTTPException) as rejected:
                service.create_job(None, user(), payload(agent_id="s1"))
        self.assertEqual(rejected.exception.status_code, 422)
        self.assertIn("通用问答", rejected.exception.detail)

    def test_missing_medcase_rejects_whole_batch(self):
        with patch.object(service, "execute"), patch.object(service, "fetch_one", return_value=None), \
                patch.object(service, "fetch_all", return_value=[{"id": "m1"}]):
            with self.assertRaises(HTTPException) as missing:
                service.create_job(None, user(), payload(agent_id="s1"))
        self.assertEqual(missing.exception.status_code, 404)


class ControlJobTests(unittest.TestCase):
    def test_cannot_pause_a_finished_job(self):
        with patch.object(service, "owned_job", return_value={"status": "已完成"}), \
                patch.object(service, "execute") as write:
            with self.assertRaises(HTTPException) as denied:
                service.control_job(None, user(), "j1", "pause")
        self.assertEqual(denied.exception.status_code, 409)
        write.assert_not_called()

    def test_stop_skips_unfinished_items_nodes_and_patients(self):
        with patch.object(service, "owned_job", return_value={"status": "运行中"}), \
                patch.object(service, "execute") as write:
            service.control_job(None, user(), "j1", "stop")
        tables = [c.args[1].split()[1] for c in write.call_args_list]
        self.assertEqual(tables, ["batch_jobs", "batch_job_items", "batch_job_summary_nodes", "batch_job_patients",
                                  "batch_jobs"])


class SchedulerTests(unittest.TestCase):
    patient = {"id": "p1", "job_id": "j1", "patient_id": "m1", "report_id": "r1"}
    job = {"id": "j1", "group_name": "组", "created_by": "u1"}

    def test_submit_errors_explain_missing_import(self):
        missing = worker.submit_error("agent_task_hospital_case_not_found", "0476828-1")
        self.assertIn("病历未导入", missing)
        self.assertIn("0476828-1", missing)
        self.assertIn("unknown_code", worker.submit_error("unknown_code"))

    def test_submit_error_distinguishes_hidden_record_from_missing_import(self):
        hidden = worker.submit_error("agent_task_hospital_case_not_visible", "045742601")
        self.assertIn("当前账号看不到", hidden)
        self.assertIn("045742601", hidden)
        self.assertNotIn("未导入", hidden)

    def test_patient_with_no_finished_item_is_skipped_without_a_report(self):
        with patch("app.services.hospital_summary_report.patient_summary", return_value=None), \
                patch.object(worker, "execute") as write:
            worker._advance_patient(None, self.patient, self.job)
        self.assertEqual(len(write.call_args_list), 1)
        self.assertIn("已跳过", write.call_args.args[1])

    def test_single_finished_item_becomes_the_patient_report_with_sources(self):
        built = ("# 患者综合报告\n结论 [S1]", {"S1": {"quote": "原文"}})
        with patch("app.services.hospital_summary_report.patient_summary", return_value=built) as build, \
                patch.object(worker, "execute") as write:
            worker._advance_patient(None, self.patient, self.job)
        build.assert_called_once_with(None, self.job, self.patient)
        insert = write.call_args_list[0].args
        self.assertIn("INSERT INTO mda_medcase_result", insert[1])
        self.assertEqual(insert[2][:2], ("r1", "m1"))
        self.assertEqual(insert[2][4], built[0])
        self.assertEqual(json.loads(insert[2][-1]), built[1])
        self.assertIn("已完成", write.call_args_list[1].args[1])

    def test_summary_build_error_fails_only_this_patient(self):
        with patch("app.services.hospital_summary_report.patient_summary", side_effect=RuntimeError("x")), \
                patch.object(worker, "execute") as write:
            worker._advance_patient(None, self.patient, self.job)
        self.assertIn("status='失败'", write.call_args.args[1])
        self.assertNotIn("INSERT INTO mda_medcase_result", write.call_args.args[1])

    def test_scheduler_no_longer_calls_a_model_for_summaries(self):
        self.assertFalse(hasattr(worker, "run_summary_node_sync"))
        self.assertFalse(hasattr(worker, "summary_prompt"))

    def test_finished_item_run_is_copied_into_the_report_table(self):
        items = [{"id": "i1", "job_id": "j1", "patient_id": "m1", "agent_id": "s1",
                  "agent_name": "用药审核", "result_id": "run1", "created_by": "u1"}]
        with patch.object(worker, "fetch_all", return_value=items), \
                patch("app.services.agent_task_service.get_agent_task_result",
                      return_value={"status": "success", "final_text": "单项结论"}), \
                patch.object(worker, "_report_text_and_sources", return_value=("单项结论", {})), \
                patch.object(worker, "execute") as write, \
                patch("app.services.batch_job_service.execute"):
            worker._collect_runs(None)
        inserts = [c.args for c in write.call_args_list if "INSERT INTO mda_medcase_result" in c.args[1]]
        self.assertEqual(len(inserts), 1)
        self.assertIn("'item'", inserts[0][1])
        self.assertEqual(inserts[0][2], ("run1", "m1", "s1", "用药审核报告", 4, "单项结论", "u1", "j1", "i1", "{}"))

    def test_failed_item_run_is_not_copied(self):
        items = [{"id": "i1", "job_id": "j1", "patient_id": "m1", "agent_id": "s1",
                  "agent_name": "用药审核", "result_id": "run1", "created_by": "u1"}]
        with patch.object(worker, "fetch_all", return_value=items), \
                patch("app.services.agent_task_service.get_agent_task_result",
                      return_value={"status": "failed", "error_code": "boom"}), \
                patch.object(worker, "execute") as write, \
                patch("app.services.batch_job_service.execute"):
            worker._collect_runs(None)
        self.assertFalse([c for c in write.call_args_list if "INSERT INTO mda_medcase_result" in c.args[1]])


if __name__ == "__main__":
    unittest.main()
