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


class PrecheckTests(unittest.TestCase):
    patients = [{"id": "m1"}, {"id": "m2"}]

    def _precheck(self, group, states=None):
        states = states if states is not None else {"m1": {"version_id": "v1"}, "m2": {"version_id": "v2"}}
        with patch.object(service, "_job_targets", return_value=(self.patients, ["m1", "m2"], states)), \
                patch.object(service.groups, "get_group", return_value=group), \
                patch.object(service, "_medcase_skills", side_effect=lambda conn, u, ids: [{"id": i, "name": i} for i in ids]), \
                patch.object(service, "record_blocks", return_value=[]):
            return service.precheck_job(None, user(), payload(group_id="g1"))

    def test_precheck_refuses_a_disabled_or_empty_group_like_create(self):
        for group in ({"status": 0, "members": [{"agent_id": "s1"}]}, {"status": 1, "members": []}):
            with self.subTest(group=group), self.assertRaises(HTTPException) as refused:
                self._precheck(group)
            self.assertEqual(refused.exception.status_code, 422)

    def test_precheck_refuses_too_many_items_like_create(self):
        group = {"status": 1, "members": [{"agent_id": f"s{i}"} for i in range(service.MAX_ITEMS // 2 + 1)]}
        with self.assertRaises(HTTPException) as refused:
            self._precheck(group)
        self.assertIn("不能超过", refused.exception.detail)

    def test_precheck_lists_records_not_yet_read(self):
        result = self._precheck({"status": 1, "members": [{"agent_id": "s1"}]}, states={"m1": {"version_id": "v1"}})
        self.assertEqual(result, {"blocked": [], "unread_ids": ["m2"]})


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

    def _dispatch(self, items, usages, allowances, limit, capacity=5):
        """Run the dispatcher with scripted job usage; return (submitted caps, writes)."""
        submitted = []
        usage_iter = iter(usages)
        with patch.object(worker, "fetch_all", return_value=items), \
                patch("app.services.batch_job_budget.token_limit", return_value=limit), \
                patch("app.services.batch_job_budget.item_allowance",
                      side_effect=lambda conn, job, item: allowances[item["id"]]), \
                patch("app.services.batch_job_budget.job_usage", side_effect=lambda conn, job_id: next(usage_iter)), \
                patch.object(worker, "_submit",
                             side_effect=lambda conn, item, job, token_cap=None: submitted.append((item["id"], token_cap))), \
                patch.object(worker, "execute") as write:
            worker._dispatch(_Conn(), self.job, capacity)
        return submitted, write

    def test_each_started_item_reserves_its_own_frozen_allowance(self):
        # Review case: 720k left, two records each frozen at 720k -> only one may start, capped at 720k.
        items = [{"id": "i1"}, {"id": "i2"}]
        usages = [{"used": 1_080_000, "reserved": 0, "running": 0},
                  {"used": 1_080_000, "reserved": 720_000, "running": 1}]
        submitted, write = self._dispatch(items, usages, {"i1": 720_000, "i2": 720_000}, limit=1_800_000)
        self.assertEqual(submitted, [("i1", 720_000)])
        write.assert_not_called()

    def test_item_that_never_fits_is_not_run_and_smaller_later_items_still_start(self):
        items = [{"id": "big"}, {"id": "small"}]
        usages = [{"used": 1_500_000, "reserved": 0, "running": 0},
                  {"used": 1_500_000, "reserved": 0, "running": 0}]
        submitted, write = self._dispatch(items, usages, {"big": 720_000, "small": 300_000}, limit=1_800_000)
        self.assertEqual(submitted, [("small", 300_000)])
        self.assertIn("status='已跳过'", write.call_args.args[1])
        self.assertEqual(write.call_args.args[2], ("未运行（超出本批用量上限）", "big"))

    def test_budget_waits_while_running_items_may_still_release_balance(self):
        items = [{"id": "i1"}]
        usages = [{"used": 0, "reserved": 1_500_000, "running": 1}]
        submitted, write = self._dispatch(items, usages, {"i1": 720_000}, limit=1_800_000)
        self.assertEqual(submitted, [])
        write.assert_not_called()

    def test_submit_passes_the_reserved_allowance_as_the_run_cap(self):
        item = {"id": "i1", "agent_id": "s1", "patient_code": "MC1", "patient_id": "m1", "agent_name": "a"}
        with patch.object(worker, "execute"), \
                patch.object(worker, "fetch_one", return_value={"role": "member"}), \
                patch("app.services.agent_task_service.submit_agent_task",
                      return_value={"run_id": "run1"}) as launch:
            worker._submit(_Conn(), item, self.job, token_cap=720_000)
        self.assertEqual(launch.call_args.kwargs["token_cap"], 720_000)

    def test_job_where_every_item_was_over_budget_is_not_run_rather_than_failed(self):
        counts = {"success_count": 0, "failed_count": 0, "skipped_count": 3}
        with patch.object(worker, "fetch_one", return_value={"n": 3}):
            self.assertEqual(worker._final_status(None, "j1", counts, 0),
                             ("未运行", "全部单项未运行（超出本批用量上限）"))
        with patch.object(worker, "fetch_one", return_value={"n": 1}):
            self.assertEqual(worker._final_status(None, "j1", counts, 0)[0], "未运行")
        self.assertEqual(worker._final_status(None, "j1", {"success_count": 0, "failed_count": 2, "skipped_count": 1}, 0),
                         ("失败", "单项运行失败，请查看明细"))
        self.assertEqual(worker._final_status(None, "j1", {"success_count": 2, "failed_count": 0, "skipped_count": 0}, 0),
                         ("已完成", None))

    def test_patient_with_no_finished_item_is_skipped_without_a_report(self):
        with patch("app.services.hospital_summary_report.patient_summary", return_value=None), \
                patch.object(worker, "execute") as write:
            worker._advance_patient(None, self.patient, self.job)
        self.assertEqual(len(write.call_args_list), 2)  # 旧汇总节点收尾 + 患者状态
        self.assertIn("已跳过", write.call_args.args[1])

    def test_single_finished_item_becomes_the_patient_report_with_sources(self):
        built = ("# 患者综合报告\n结论 [S1]", {"S1": {"quote": "原文"}})
        with patch("app.services.hospital_summary_report.patient_summary", return_value=built) as build, \
                patch.object(worker, "execute") as write:
            worker._advance_patient(None, self.patient, self.job)
        build.assert_called_once_with(None, self.job, self.patient)
        insert = write.call_args_list[1].args
        self.assertIn("INSERT INTO mda_medcase_result", insert[1])
        self.assertEqual(insert[2][:2], ("r1", "m1"))
        self.assertEqual(insert[2][4], built[0])
        self.assertEqual(json.loads(insert[2][-1]), built[1])
        self.assertIn("已完成", write.call_args_list[2].args[1])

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


class BatchBudgetTests(unittest.TestCase):
    def test_admission_counts_used_and_unspent_frozen_allowance_of_running_items(self):
        from app.services import batch_job_budget as budget

        rows = [{"status": "已完成", "used": 200_000, "snapshot": None},
                {"status": "运行中", "used": 100_000, "snapshot": json.dumps({"_runtime_limits": {"C": 500_000}})},
                {"status": "运行中", "used": 0, "snapshot": None}]
        with patch.object(budget, "fetch_all", return_value=rows):
            usage = budget.job_usage(None, "j1")
            self.assertEqual(usage, {"used": 300_000, "reserved": 400_000 + 360_000, "running": 2})
            self.assertEqual(budget.admit(None, "j1", 720_000, limit=1_800_000), "run")
            self.assertEqual(budget.admit(None, "j1", 720_000, limit=1_700_000), "wait")
        with patch.object(budget, "fetch_all", return_value=rows[:1]):
            self.assertEqual(budget.admit(None, "j1", 720_000, limit=500_000), "skip")

    def test_running_item_holds_its_hard_cap_not_its_smaller_launch_snapshot(self):
        """closure 第 5 条：上限 72 万，第一项 18 万字符算出 72 万并作为硬上限启动，启动快照只记 36 万，
        识别出 6 个对象后运行放宽；第二项（36 万）不得再被放行，两项合计获准不超过上限。"""
        from types import SimpleNamespace

        from app.services import batch_job_budget as budget
        from app.services.runtime_limits import (RUN_TOKEN_CAP_OPTION, apply_budget, cap_run_tokens,
                                                 derive_budget, record_text_budget)
        from app.services.tool_loop_budget import ToolLoopBudget

        limit = 720_000
        base = derive_budget(dict(S=100_000, O=8_000, capacity_source="test"), route="record", checks=[])
        base.update(C_base=base["C"], C_source="original_formula")
        first_allowance = record_text_budget(base, {"record_text_chars": 180_000})["C"]
        self.assertEqual(first_allowance, 720_000)
        launch_snapshot = cap_run_tokens(base, first_allowance)  # per-object runs keep the launch C
        self.assertEqual(launch_snapshot["C"], 360_000)
        loop = ToolLoopBudget(SimpleNamespace())
        apply_budget(loop, launch_snapshot, objects=6)
        self.assertLessEqual(loop.max_total_input, first_allowance)

        rows = [{"status": "运行中", "used": 0, "snapshot": json.dumps({"_runtime_limits": launch_snapshot}),
                 "options": json.dumps({RUN_TOKEN_CAP_OPTION: first_allowance})}]
        with patch.object(budget, "fetch_all", return_value=rows):
            self.assertEqual(budget.job_usage(None, "j1")["reserved"], 720_000)
            self.assertEqual(budget.admit(None, "j1", 360_000, limit=limit), "wait")

    def test_item_allowance_uses_the_mainline_record_freeze_for_this_record(self):
        from app.services import batch_job_budget as budget
        from app.services.runtime_limits import derive_budget

        frozen = derive_budget(dict(S=100_000, O=8_000, capacity_source="test"), route="record", checks=[])
        frozen.update(C_base=frozen["C"], C_source="original_formula")
        reader = CurrentUser(user_id="u1", role="member", display_name="x", auth_method="debug")
        with patch("app.services.patient_record_run_context.load_user", return_value=reader), \
                patch("app.services.agent_task_service._load_runnable_version", return_value={"skill_id": "s1"}), \
                patch("app.services.runtime_limits.freeze_version", return_value=frozen), \
                patch("app.services.medcase_read_state.read_states",
                      return_value={"m1": {"encounter_id": "e1", "version_id": "v1"}}), \
                patch("app.services.patient_record_run_context.authorized_version",
                      return_value=({}, {"parse_run_id": "pr1"})), \
                patch("app.services.runtime_limits.record_text_chars", return_value=180_000):
            allowance = budget.item_allowance(_Conn(), {"id": "j1", "created_by": "u1"},
                                              {"id": "i1", "agent_id": "s1", "patient_id": "m1"})
        self.assertEqual(allowance, 720_000)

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

    def transaction(self):
        from contextlib import nullcontext
        return nullcontext()

    def rollback(self):
        pass


if __name__ == "__main__":
    unittest.main()
