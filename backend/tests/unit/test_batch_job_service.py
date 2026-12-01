"""Pure checks for batch job creation, control and the scheduler's patient summary steps; no database."""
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

    def test_pairs_the_launch_gate_refuses_are_recorded_as_not_run_with_its_message(self):
        patients = [{"id": "m1", "patient_name": "甲", "mc_code": "A", "patient_code": None},
                    {"id": "m2", "patient_name": "乙", "mc_code": "B", "patient_code": None}]
        blocked = [{"medcase_id": "m1", "agent_id": "s1", "agent_name": "用药审核",
                    "code": "PATIENT_RECORD_SOURCE_UNSUPPORTED", "message": "所选病历是早期导入的版本"}]
        with patch.object(service, "execute") as write, \
                patch.object(service, "fetch_one", side_effect=[None, {"skill_name": "用药审核"}]), \
                patch.object(service, "fetch_all", return_value=patients), \
                patch("app.services.medcase_read_state.read_states", return_value={
                    "m1": {"version_id": "v1"}, "m2": {"version_id": "v2"},
                }), \
                patch.object(service, "_load_runnable_version", return_value={}), \
                patch.object(service, "_encounter_field_key", return_value="encounter"), \
                patch.object(service, "record_blocks", return_value=blocked), \
                patch.object(service, "refresh_counts") as counts, \
                patch.object(service, "owned_job", return_value={"id": "new"}):
            service.create_job(None, user(), payload(agent_id="s1"))
        items = {c.args[2][2]: c.args[2] for c in write.call_args_list if "INTO batch_job_items" in c.args[1]}
        self.assertEqual(items["m1"][8:11], ("已跳过", "未运行：所选病历是早期导入的版本", True))
        self.assertEqual(items["m2"][8:11], ("待处理", None, False))
        counts.assert_called_once()

    def test_record_blocks_reuse_mainline_gate_without_prerun_refresh(self):
        states = {"m1": {"version_id": "v1"}, "m2": {"version_id": None}}
        agents = [{"id": "s1", "name": "用药审核", "version": {"skill_version_id": "sv"}}]
        block = {"code": "PATIENT_RECORD_SOURCE_UNSUPPORTED", "message": "早期导入的版本"}
        with patch("app.services.patient_record_run_context.source_requirement", return_value=block) as source, \
                patch("app.services.patient_record_run_context.version_prerequisite") as facts:
            result = service.record_blocks(None, user(), states, agents)
        self.assertEqual(result, [{"medcase_id": "m1", "agent_id": "s1", "agent_name": "用药审核",
                                   "code": "PATIENT_RECORD_SOURCE_UNSUPPORTED", "message": "早期导入的版本"}])
        source.assert_called_once()
        self.assertEqual(source.call_args.args[2], ["v1"])
        self.assertIs(source.call_args.kwargs["refreshable"], False)
        facts.assert_not_called()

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

    def test_submit_refusal_message_is_stored_instead_of_raw_detail(self):
        from app.services.agent_task_service import AgentTaskError

        item = {"id": "i1", "agent_id": "s1", "patient_code": "MC1", "patient_id": "m1", "agent_name": "a"}
        with patch.object(worker, "execute") as write, \
                patch.object(worker, "fetch_one", return_value={"role": "member"}), \
                patch("app.services.agent_task_service.submit_agent_task",
                      side_effect=AgentTaskError("PATIENT_RECORD_SOURCE_UNSUPPORTED", "所选病历是早期导入的版本")):
            worker._submit(_Conn(), item, self.job)
        failed = write.call_args_list[-1].args
        self.assertIn("status='失败'", failed[1])
        self.assertEqual(failed[2], ("所选病历是早期导入的版本", "i1"))

    def test_budget_exhausted_marks_remaining_items_not_run(self):
        with patch.object(worker, "fetch_one", return_value={"one": 1}), \
                patch("app.services.batch_job_budget.admission", return_value=(0, True)), \
                patch.object(worker, "refresh_counts"), \
                patch.object(worker, "execute") as write:
            self.assertEqual(worker._budget_slots(None, self.job, 5), 0)
        self.assertIn("status='已跳过'", write.call_args.args[1])
        self.assertEqual(write.call_args.args[2], ("未运行（超出本批用量上限）", "j1"))

    def test_budget_waits_while_running_items_may_still_spend(self):
        with patch.object(worker, "fetch_one", return_value={"one": 1}), \
                patch("app.services.batch_job_budget.admission", return_value=(0, False)), \
                patch.object(worker, "execute") as write:
            self.assertEqual(worker._budget_slots(None, self.job, 5), 0)
        write.assert_not_called()
        with patch.object(worker, "fetch_one", return_value={"one": 1}), \
                patch("app.services.batch_job_budget.admission", return_value=(9, False)):
            self.assertEqual(worker._budget_slots(None, self.job, 3), 3)


    def test_patient_with_fewer_than_two_reports_skips_summary(self):
        with patch.object(worker, "fetch_all", side_effect=[[], [{"id": "run1", "label": "a", "content": "x" * 40}]]), \
                patch.object(worker, "execute") as write:
            worker._advance_patient(None, self.patient, self.job)
        self.assertIn("已跳过", write.call_args.args[1])

    def test_four_reports_start_two_map_nodes_with_source_ids(self):
        reports = [{"id": f"run{i}", "label": f"智能体{i}", "content": "x" * 40} for i in range(4)]
        with patch.object(worker, "fetch_all", side_effect=[[], reports]), patch.object(worker, "execute") as write:
            worker._advance_patient(None, self.patient, self.job)
        nodes = [c.args[2] for c in write.call_args_list if "INTO batch_job_summary_nodes" in c.args[1]]
        self.assertEqual([(n[3], n[5], [i["id"] for i in json.loads(n[6])]) for n in nodes],
                         [("map", 0, ["run0", "run1", "run2"]), ("map", 1, ["run3"])])

    def test_single_finished_top_node_becomes_the_patient_report(self):
        nodes = [{"id": "n1", "level": 1, "sequence": 0, "status": "已完成", "content": "综合结论"}]
        with patch.object(worker, "fetch_all", return_value=nodes), patch.object(worker, "execute") as write:
            worker._advance_patient(None, self.patient, self.job)
        insert = write.call_args_list[0].args
        self.assertIn("INSERT INTO mda_medcase_result", insert[1])
        self.assertEqual(insert[2][:2], ("r1", "m1"))
        self.assertIn("已完成", write.call_args_list[1].args[1])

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

    def test_transport_error_is_retried_then_fails(self):
        node = {"id": "n1", "stage": "map", "level": 0, "inputs": [{"id": "run1", "label": "a", "content": "b"}],
                "retry_count": 0}
        for retry_count, expected in ((0, "待处理"), (3, "失败")):
            with patch.object(worker, "get_conn") as conn, \
                    patch.object(worker, "_guarded_node", side_effect=[node, {**node, "retry_count": retry_count}]), \
                    patch("app.services.general_task_service._call_llm_with_tools", side_effect=TimeoutError("slow")), \
                    patch.object(worker, "execute") as write:
                conn.return_value.__enter__.return_value = object.__new__(_Conn)
                worker.run_summary_node_sync("n1", "t1")
            self.assertIn(f"status='{expected}'", write.call_args.args[1])


class BatchBudgetTests(unittest.TestCase):
    def test_admission_counts_used_and_unspent_frozen_allowance_of_running_items(self):
        from app.services import batch_job_budget as budget

        rows = [{"status": "已完成", "used": 200_000, "snapshot": None},
                {"status": "运行中", "used": 100_000, "snapshot": json.dumps({"_runtime_limits": {"C": 500_000}})},
                {"status": "运行中", "used": 0, "snapshot": None}]
        with patch.object(budget, "fetch_all", return_value=rows):
            usage = budget.job_usage(None, "j1")
            self.assertEqual(usage, {"used": 300_000, "reserved": 400_000 + 360_000, "running": 2})
            self.assertEqual(budget.admission(None, "j1", limit=1_800_000), (2, False))
            self.assertEqual(budget.admission(None, "j1", limit=1_100_000), (0, False))
        with patch.object(budget, "fetch_all", return_value=rows[:1]):
            self.assertEqual(budget.admission(None, "j1", limit=500_000), (0, True))

    def test_limit_comes_from_deployment_setting_with_a_derived_default(self):
        from app.services import batch_job_budget as budget

        with patch.dict("os.environ", {budget.ENV_NAME: "2000000"}):
            self.assertEqual(budget.token_limit(), 2_000_000)
        with patch.dict("os.environ", {budget.ENV_NAME: "abc"}):
            self.assertEqual(budget.token_limit(), budget.DEFAULT_TOKEN_LIMIT)
        self.assertEqual(budget.DEFAULT_TOKEN_LIMIT, 360_000 * 50)

class _Conn:
    def commit(self):
        pass

    def rollback(self):
        pass


if __name__ == "__main__":
    unittest.main()
