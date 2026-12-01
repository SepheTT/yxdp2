"""Unit tests / usage pattern for hospital-case → skill background tasks.

调用写法（进程内，不经 HTTP）::

    from app.services.agent_task_service import get_agent_task_result, submit_agent_task

    task = submit_agent_task(
        user_id="admin",
        skill_id="your_encounter_skill_id",
        hospital_case_id="124010052",  # 院内病案号
        # skill_version_id="...",      # 可选：钉死已发布版本
        # content="关注抗凝相关问题",   # 可选：额外 input_text
    )
    # task == {
    #   "run_id": "...",
    #   "encounter_id": "...",
    #   "version_id": "...",
    #   "hospital_case_id": "124010052",
    # }

    while True:
        result = get_agent_task_result(run_id=task["run_id"])
        if result["status"] in {"success", "failed", "cancelled"}:
            break
    # result["final_text"] / result["output_object"] / result["error_code"]
"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from app.services.agent_task_service import get_agent_task_result, submit_agent_task


def _conn_context() -> tuple[MagicMock, MagicMock]:
    conn = MagicMock()
    context = MagicMock()
    context.__enter__.return_value = conn
    context.__exit__.return_value = False
    return conn, context


class AgentTaskServiceTests(unittest.TestCase):
    def test_submit_requires_skill_and_hospital_case(self) -> None:
        with self.assertRaisesRegex(ValueError, "agent_task_skill_id_required"):
            submit_agent_task(user_id="admin", skill_id=" ", hospital_case_id="124010052")
        with self.assertRaisesRegex(ValueError, "agent_task_hospital_case_required"):
            submit_agent_task(user_id="admin", skill_id="skill-1", hospital_case_id="  ")

    def test_submit_launches_general_task_for_resolved_case(self) -> None:
        conn, context = _conn_context()
        user = MagicMock()
        version = {
            "skill_version_id": "ver-1",
            "input_schema": {"fields": [{"key": "record", "type": "encounter", "required": True}]},
        }
        with patch(
            "app.services.agent_task_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_task_service.load_user",
            return_value=user,
        ), patch(
            "app.services.agent_task_service._resolve_hospital_case",
            return_value={
                "encounter_id": "enc-1",
                "version_id": "evr-1",
                "hospital_case_id": "124010052",
            },
        ) as resolve, patch(
            "app.services.agent_task_service._load_runnable_version",
            return_value=version,
        ), patch(
            "app.services.agent_task_service.create_general_task",
            return_value={"run_id": "run-1", "status": "queued"},
        ) as create:
            task = submit_agent_task(
                user_id="admin",
                skill_id="skill-1",
                hospital_case_id="124010052",
                content="关注抗凝",
            )

        self.assertEqual(
            task,
            {
                "run_id": "run-1",
                "encounter_id": "enc-1",
                "version_id": "evr-1",
                "hospital_case_id": "124010052",
            },
        )
        resolve.assert_called_once()
        create.assert_called_once()
        payload = create.call_args.args[1]
        self.assertEqual(payload["skill_id"], "skill-1")
        self.assertEqual(
            payload["general_input"]["record"],
            {"encounter_id": "enc-1", "version_id": "evr-1"},
        )
        self.assertEqual(payload["input_text"], "关注抗凝")
        self.assertEqual(create.call_args.kwargs["skill_version_id"], "ver-1")
        self.assertEqual(create.call_args.kwargs["user_id"], "admin")

    def test_launch_refusal_keeps_the_plain_message_not_the_raw_dict(self) -> None:
        from fastapi import HTTPException
        from app.services.agent_task_service import AgentTaskError

        _, context = _conn_context()
        version = {"skill_version_id": "ver-1",
                   "input_schema": {"fields": [{"key": "record", "type": "encounter", "required": True}]}}
        refusal = HTTPException(409, {"code": "PATIENT_RECORD_SOURCE_UNSUPPORTED", "message": "所选病历是早期导入的版本"})
        with patch("app.services.agent_task_service.get_conn", return_value=context), \
                patch("app.services.agent_task_service.load_user", return_value=MagicMock()), \
                patch("app.services.agent_task_service._resolve_hospital_case",
                      return_value={"encounter_id": "e", "version_id": "v", "hospital_case_id": "1"}), \
                patch("app.services.agent_task_service._load_runnable_version", return_value=version), \
                patch("app.services.agent_task_service.create_general_task", side_effect=refusal):
            with self.assertRaises(AgentTaskError) as raised:
                submit_agent_task(user_id="admin", skill_id="skill-1", hospital_case_id="1")
        self.assertEqual(str(raised.exception), "PATIENT_RECORD_SOURCE_UNSUPPORTED")
        self.assertEqual(raised.exception.message, "所选病历是早期导入的版本")

    def test_submit_rejects_non_encounter_skill(self) -> None:
        _, context = _conn_context()
        with patch(
            "app.services.agent_task_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_task_service.load_user",
            return_value=MagicMock(),
        ), patch(
            "app.services.agent_task_service._resolve_hospital_case",
            return_value={
                "encounter_id": "enc-1",
                "version_id": "evr-1",
                "hospital_case_id": "124010052",
            },
        ), patch(
            "app.services.agent_task_service._load_runnable_version",
            return_value={"skill_version_id": "ver-1", "input_schema": {"fields": []}},
        ):
            with self.assertRaisesRegex(ValueError, "agent_task_skill_not_encounter"):
                submit_agent_task(
                    user_id="admin",
                    skill_id="skill-1",
                    hospital_case_id="124010052",
                )

    def test_resolve_hospital_case_not_found(self) -> None:
        from app.services.agent_task_service import _resolve_hospital_case

        conn = MagicMock()
        with patch(
            "app.services.agent_task_service.fetch_all",
            return_value=[],
        ), patch(
            "app.services.agent_task_service.normalize_identifier",
            return_value="124010052",
        ):
            with self.assertRaisesRegex(ValueError, "agent_task_hospital_case_not_found"):
                _resolve_hospital_case(
                    conn,
                    hospital_case_id="124010052",
                    user=MagicMock(),
                )

    def test_resolve_hospital_case_not_visible_keeps_permission_distinct(self) -> None:
        from fastapi import HTTPException

        from app.services.agent_task_service import _resolve_hospital_case

        conn = MagicMock()
        with patch(
            "app.services.agent_task_service.fetch_all",
            return_value=[{"encounter_id": "enc-exists"}],
        ), patch(
            "app.services.agent_task_service.fetch_one",
            return_value={"one": 1},
        ), patch(
            "app.services.agent_task_service.normalize_identifier",
            return_value="045742601",
        ), patch(
            "app.services.agent_task_service.versions.resolve",
            side_effect=lambda _c, eid: eid,
        ), patch(
            "app.services.agent_task_service.access.encounter",
            side_effect=HTTPException(404, "PATIENT_RECORD_ENCOUNTER_NOT_FOUND"),
        ):
            with self.assertRaisesRegex(ValueError, "agent_task_hospital_case_not_visible"):
                _resolve_hospital_case(
                    conn,
                    hospital_case_id="045742601",
                    user=MagicMock(),
                )

    def test_resolve_hospital_case_picks_latest_import(self) -> None:
        from app.services.agent_task_service import _resolve_hospital_case

        conn = MagicMock()
        # 第一次取病案号对应的 encounter，第二次按 id 取导入时间
        identifier_rows = [{"encounter_id": "a"}, {"encounter_id": "b"}]
        time_rows = [
            {"encounter_id": "a", "created_at": "2026-01-01T00:00:00+00:00"},
            {"encounter_id": "b", "created_at": "2026-06-01T00:00:00+00:00"},
        ]
        with patch(
            "app.services.agent_task_service.fetch_all",
            side_effect=[identifier_rows, time_rows],
        ), patch(
            "app.services.agent_task_service.normalize_identifier",
            return_value="124010052",
        ), patch(
            "app.services.agent_task_service.versions.resolve",
            side_effect=lambda _c, eid: eid,
        ), patch(
            "app.services.agent_task_service.access.encounter",
            side_effect=lambda _c, eid, _u: {"encounter_id": eid, "uploaded_by": "u"},
        ), patch(
            "app.services.agent_task_service.versions.versions",
            return_value=[],
        ), patch(
            "app.services.agent_task_service.versions.selection",
            return_value={"default_readable_version_id": "ver-1"},
        ):
            resolved = _resolve_hospital_case(
                conn,
                hospital_case_id="124010052",
                user=MagicMock(),
            )
        self.assertEqual(resolved["encounter_id"], "b")

    def test_get_result_running_and_success(self) -> None:
        _, context = _conn_context()
        with patch(
            "app.services.agent_task_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_task_service.get_general_task",
            return_value={"status": "queued", "skill_id": "skill-1", "output": None},
        ):
            running = get_agent_task_result(run_id="run-1")
        self.assertEqual(running["status"], "running")
        self.assertIsNone(running["final_text"])

        with patch(
            "app.services.agent_task_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_task_service.get_general_task",
            return_value={
                "status": "success",
                "skill_id": "skill-1",
                "output": "未见抗凝相关问题。",
                "output_object": {"issues": []},
                "error": None,
            },
        ):
            done = get_agent_task_result(run_id="run-1")
        self.assertEqual(done["status"], "success")
        self.assertEqual(done["final_text"], "未见抗凝相关问题。")
        self.assertEqual(done["output_object"], {"issues": []})

    def test_get_result_not_found(self) -> None:
        _, context = _conn_context()
        with patch(
            "app.services.agent_task_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_task_service.get_general_task",
            return_value=None,
        ):
            with self.assertRaisesRegex(ValueError, "agent_task_not_found"):
                get_agent_task_result(run_id="missing")


if __name__ == "__main__":
    unittest.main()
