"""Hospital branch wiring: every hospital endpoint answers, the import query
proxy, the single medcase read rule and the optional mainline hooks."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.api.v1 import (
    agent_groups, batch_jobs, filex, medcase_categories, medcase_import, medcase_reports, medcases,
    org_tasks, pharmacy, skill_conversations,
)
from app.core.database import get_conn
from app.schemas.auth import CurrentUser
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema

HOSPITAL_ROUTERS = (agent_groups, batch_jobs, filex, medcase_categories, medcase_import, medcase_reports,
                    medcases, org_tasks, pharmacy, skill_conversations)
MEMBER = CurrentUser("hosp-member", "member", "成员", "test")
EXT_ID = "SYN-EXT-1"


def _app(user):
    app = FastAPI()
    for module in HOSPITAL_ROUTERS:
        app.include_router(module.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: user
    return app


def _concrete(path: str) -> str:
    values = {"kind": "stock", "action": "pause", "user_id": MEMBER.user_id}
    out = path
    while "{" in out:
        start, end = out.index("{"), out.index("}")
        name = out[start + 1:end]
        out = out[:start] + values.get(name, "missing-" + name.replace("_", "-")) + out[end + 1:]
    return out


class HospitalEndpointSmokeTest(unittest.TestCase):
    """Each of the ~73 hospital endpoints answers a member without a server error.

    Synthetic ids do not exist, so most answers are 404/422; the import proxy has
    no configured service here and must answer with a readable 503 instead.
    """

    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix="hospital_wiring")
        cls.addClassCleanup(tear_down_temp_pg_schema, cls)
        with get_conn() as conn:
            conn.execute("""INSERT INTO users(user_id,username,password_hash,role,med_ext_id,created_at,updated_at)
                VALUES (%s,%s,'unused','member',%s,'','') ON CONFLICT (user_id) DO NOTHING""",
                         (MEMBER.user_id, MEMBER.user_id, EXT_ID))
            conn.commit()

    def test_every_hospital_endpoint_answers_without_server_error(self):
        app = _app(MEMBER)
        routes = [(method, route.path) for route in app.routes if route.path.startswith("/api/v1/")
                  for method in sorted(getattr(route, "methods", ()) or ())]
        self.assertGreaterEqual(len(routes), 68)
        env = {key: "" for key in ("MEDCASE_IMPORT_API_URL", "MEDCASE_CATEGORY_SIGNING_KEY")}
        with patch.dict(os.environ, env), TestClient(app, raise_server_exceptions=False) as client:
            for method, path in routes:
                with self.subTest(method=method, path=path):
                    url = _concrete(path)
                    kwargs = {} if method in {"GET", "DELETE"} else {"json": {}}
                    if path == "/api/v1/medcase-import/tasks/taskInfo":
                        url += "?task_id=missing"
                    response = client.request(method, url, **kwargs)
                    if response.status_code == 503 and path.startswith("/api/v1/medcase-import"):
                        # readable, not a crash; members never see the setting name
                        self.assertIn("尚未开通，请联系管理员", response.json()["detail"])
                        continue
                    self.assertLess(response.status_code, 500, response.text[:300])

    def test_users_whole_row_copy_still_inserts_and_owner_id_is_derived(self):
        # Mainline code and fixtures copy users rows wholesale; the hospital owner
        # column must not reject that, and must follow the new row's user_id.
        with get_conn() as conn:
            conn.execute("""INSERT INTO users SELECT (jsonb_populate_record(NULL::users,
                to_jsonb(u) || jsonb_build_object('user_id','hosp-copy','username','hosp-copy','med_ext_id',NULL))).*
                FROM users u WHERE user_id=%s""", (MEMBER.user_id,))
            rows = conn.execute("""SELECT user_id, medcase_platform_user_id::text AS owner FROM users
                WHERE user_id IN (%s,'hosp-copy')""", (MEMBER.user_id,)).fetchall()
            conn.rollback()
        owners = {row["user_id"]: row["owner"] for row in rows}
        self.assertTrue(owners["hosp-copy"])
        self.assertNotEqual(owners["hosp-copy"], owners[MEMBER.user_id])

    def test_import_query_proxy_reports_missing_configuration(self):
        env = {"MEDCASE_IMPORT_API_URL": ""}
        with patch.dict(os.environ, env), TestClient(_app(MEMBER), raise_server_exceptions=False) as client:
            response = client.get("/api/v1/medcase-import/tasks")
        self.assertEqual(response.status_code, 503)
        self.assertIn("尚未开通，请联系管理员", response.json()["detail"])
        self.assertNotIn("MEDCASE_", response.json()["detail"])


class ImportQueryProxyTest(HospitalEndpointSmokeTest):
    """Browser asks the backend; the backend adds identity, token and institution."""

    def setUp(self):
        env = {"MEDCASE_IMPORT_API_URL": "http://import.test/", "MEDCASE_IMPORT_INST_ID": "SYN-INST",
               "MEDCASE_IMPORT_TOKEN": "synthetic-token"}
        self.enterContext(patch.dict(os.environ, env))
        self.client = self.enterContext(TestClient(_app(MEMBER), raise_server_exceptions=False))

    def test_every_query_is_forwarded_with_server_side_identity(self):
        cases = (
            ("/api/v1/medcase-import/medical-record-import/tasks?page=2&page_size=10",
             "http://import.test/aimcapi/medical-record-import/tasks", {"page": 2, "page_size": 10}),
            ("/api/v1/medcase-import/medical-record-import/batch/B%201",
             "http://import.test/aimcapi/medical-record-import/batch/B%201", {}),
            ("/api/v1/medcase-import/tasks?page=1&page_size=20&scope=mine&status=failed",
             "http://import.test/aimcapi/tasks", {"page": 1, "page_size": 20, "scope": "mine", "status": "failed"}),
            ("/api/v1/medcase-import/tasks/taskInfo?task_id=T1",
             "http://import.test/aimcapi/tasks/taskInfo", {"task_id": "T1", "include_logs": "false"}),
            ("/api/v1/medcase-import/tasks/T1/logs", "http://import.test/aimcapi/tasks/T1/logs", {"limit": 50}),
        )
        for url, upstream, params in cases:
            with self.subTest(url=url), patch.object(medcase_import.httpx, "get") as get:
                get.return_value = httpx.Response(200, json={"items": [], "total": 0})
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["data"], {"items": [], "total": 0})
                args, kwargs = get.call_args
                self.assertEqual(args, (upstream,))
                self.assertEqual(kwargs["params"], params)
                self.assertEqual(kwargs["headers"], {"X-Ext-Token": "synthetic-token", "X-User-Id": EXT_ID,
                                                     "X-Inst-Id": "SYN-INST"})

    def test_unreachable_and_rejecting_upstream_give_readable_errors(self):
        with patch.object(medcase_import.httpx, "get", side_effect=httpx.ConnectError("down")):
            response = self.client.get("/api/v1/medcase-import/tasks")
        self.assertEqual(response.status_code, 502)
        self.assertIn("无法连接病案导入服务", response.json()["detail"])
        with patch.object(medcase_import.httpx, "get",
                          return_value=httpx.Response(404, json={"detail": "任务不存在"})):
            response = self.client.get("/api/v1/medcase-import/tasks/taskInfo?task_id=T9")
        self.assertEqual((response.status_code, response.json()["detail"]), (404, "任务不存在"))
        with patch.object(medcase_import.httpx, "get", return_value=httpx.Response(500, text="boom")):
            response = self.client.get("/api/v1/medcase-import/tasks")
        self.assertEqual(response.status_code, 502)

    def test_missing_token_or_institution_stops_before_anything_is_recorded_or_sent(self):
        for missing in ("MEDCASE_IMPORT_TOKEN", "MEDCASE_IMPORT_INST_ID"):
            with self.subTest(missing=missing), patch.dict(os.environ, {
                    missing: "", "MEDCASE_CATEGORY_SIGNING_KEY": "synthetic-signing-key-" * 2}), \
                    patch.object(medcase_import.httpx, "get") as get, \
                    patch.object(medcase_import.httpx, "post") as post, \
                    patch.object(medcase_import.auto_read, "register_submission") as register:
                self.assertEqual(self.client.get("/api/v1/medcase-import/tasks").status_code, 503)
                submitted = self.client.post("/api/v1/medcase-import", json={"kind": "discharged", "mc_codes": ["A-1"]})
                self.assertEqual(submitted.status_code, 503, submitted.text)
                retried = self.client.post("/api/v1/medcase-import/retry", json={"kind": "discharged", "task_id": "T1"})
                self.assertEqual(retried.status_code, 503, retried.text)
                get.assert_not_called(); post.assert_not_called(); register.assert_not_called()

    def test_account_without_external_id_is_told_what_to_fix(self):
        with get_conn() as conn:
            conn.execute("""INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at)
                VALUES ('hosp-noext','hosp-noext','unused','member','','') ON CONFLICT (user_id) DO NOTHING""")
            conn.commit()
        user = CurrentUser("hosp-noext", "member", "无工号", "test")
        with TestClient(_app(user), raise_server_exceptions=False) as client, \
                patch.object(medcase_import.httpx, "get") as get:
            response = client.get("/api/v1/medcase-import/tasks")
        self.assertEqual(response.status_code, 422)
        self.assertIn("外部系统用户 ID", response.json()["detail"])
        get.assert_not_called()

    # The parent smoke tests are not repeated here.
    test_every_hospital_endpoint_answers_without_server_error = None
    test_import_query_proxy_reports_missing_configuration = None
    test_users_whole_row_copy_still_inserts_and_owner_id_is_derived = None


class MedcaseReadRuleTest(HospitalEndpointSmokeTest):
    """List, every detail read and manual read share one rule (all members)."""

    def setUp(self):
        with get_conn() as conn:
            conn.execute("""INSERT INTO mda_medcase_info(id,instid,mc_code,patient_name,visit_type)
                VALUES ('hosp-case','SYN','SYN-1','合成',2) ON CONFLICT (id) DO NOTHING""")
            conn.commit()

    def test_allowed_member_and_denied_accounts(self):
        reads = ("/api/v1/medcases", "/api/v1/medcases/hosp-case/workspace", "/api/v1/medcases/hosp-case/details",
                 "/api/v1/medcases/hosp-case/clinical-details?tab=orders", "/api/v1/medcases/hosp-case/details/x")
        other_member = CurrentUser("hosp-other", "member", "另一成员", "test")
        with TestClient(_app(other_member), raise_server_exceptions=False) as client:
            listed = client.get("/api/v1/medcases").json()["data"]
            self.assertIn("hosp-case", [item["id"] for item in listed["items"]])  # any member sees any case
            for url in reads[1:4]:
                self.assertEqual(client.get(url).status_code, 200, url)
            self.assertEqual(client.get(reads[4]).status_code, 404)  # unknown detail, not a permission error
        for denied in (CurrentUser("hosp-viewer", "viewer", "只读", "test"),
                       CurrentUser("hosp-chat", "member", "对话", "test", "chat_first")):
            with TestClient(_app(denied), raise_server_exceptions=False) as client:
                for url in reads:
                    self.assertEqual(client.get(url).status_code, 403, (denied.role, url))
                self.assertEqual(client.post("/api/v1/medcases/hosp-case/read").status_code, 403)

    def test_service_layer_enforces_the_rule_without_the_route_dependency(self):
        from fastapi import HTTPException
        from app.services import medcase_service

        denied = CurrentUser("hosp-chat", "member", "对话", "test", "chat_first")
        with get_conn() as conn:
            for call in (lambda: medcase_service.list_medcases(conn, denied, {}, page=1, page_size=5,
                                                               order_by="created_at", order_dir="desc"),
                         lambda: medcase_service.list_medcase_details(conn, denied, "hosp-case", category=None,
                                                                      keyword=None, visit_date=None, offset=0, limit=5),
                         lambda: medcase_service.get_medcase_detail(conn, denied, "hosp-case", "x"),
                         lambda: medcase_service.list_clinical_details(conn, denied, "hosp-case", tab="orders",
                                                                       filter_key="all", page=1)):
                with self.assertRaises(HTTPException) as caught:
                    call()
                self.assertEqual(caught.exception.status_code, 403)

    test_every_hospital_endpoint_answers_without_server_error = None
    test_import_query_proxy_reports_missing_configuration = None
    test_users_whole_row_copy_still_inserts_and_owner_id_is_derived = None


class OptionalMainlineHooksTest(unittest.TestCase):
    """Hooks added for the hospital pages leave mainline behaviour unchanged by default."""

    STREAM = ['data: {"choices":[{"delta":{"content":"第一"}}]}',
              'data: {"choices":[{"delta":{"content":"段"}, "finish_reason":"stop"}]}', "data: [DONE]"]

    def test_text_delta_tap_is_optional_and_display_only(self):
        from app.services.general_task_service import _parse_stream_tool_response

        plain = _parse_stream_tool_response(self.STREAM, strip_think=False)
        seen = []
        tapped = _parse_stream_tool_response(self.STREAM, strip_think=False, on_text_delta=seen.append)
        self.assertEqual(seen, ["第一", "段"])
        self.assertEqual(plain, tapped)

        def broken(_text):
            raise RuntimeError("display failure")
        self.assertEqual(_parse_stream_tool_response(self.STREAM, strip_think=False, on_text_delta=broken), plain)

    def _progress(self, options, *, include_report, reader="u", launcher="u"):
        import json
        from app.services import skill_run_router_service as router

        def fetch_one(_conn, sql, _params=()):
            if "production_skill_runs_view" in sql:
                return {"run_id": "r1", "runner_scope": "general", "status": "success", "skill_id": "s1"}
            if "skill_version_snapshot_json" in sql:
                return {"run_id": "r1", "status": "success", "user_id": launcher,
                        "skill_version_snapshot_json": None,
                        "options_json": json.dumps(options), "output_object_json": None}
            return {"output": "落库正文"}

        with patch.object(router, "fetch_one", side_effect=fetch_one), \
                patch.object(router, "_ensure_general_engine_enabled"), \
                patch.object(router, "_run_reader_error", return_value=None), \
                patch.object(router, "list_general_run_events", return_value=[]), \
                patch.object(router, "summarize_general_run_events", return_value={}), \
                patch.object(router, "check_run_technical_access", return_value=False), \
                patch.object(router, "read_business_progress", return_value=[]), \
                patch("app.services.run_report_service.report_text_and_sources",
                      return_value=("院内报告正文", {})) as assemble:
            result = router.get_skill_run_progress(None, "r1", after_seq=0, user_id=reader, role="member",
                                                   department=None, is_department_head=False,
                                                   include_report=include_report)
        return result, assemble

    def test_report_body_only_for_hospital_runs_and_only_on_request(self):
        plain, _ = self._progress({}, include_report=False)
        self.assertNotIn("report_text", plain)  # mainline progress payload unchanged
        ordinary, assemble = self._progress({}, include_report=True)
        self.assertEqual(ordinary["report_text"], "")  # ordinary run: no body, read via mainline endpoints
        assemble.assert_not_called()
        self.assertIs(ordinary["live_view"], False)  # stream shows no draft for it
        self.assertNotIn("live_view", plain)
        hospital, assemble = self._progress({"hospital_live_view": True}, include_report=True)
        self.assertEqual(hospital["report_text"], "院内报告正文")
        self.assertIs(hospital["live_view"], True)
        assemble.assert_called_once()

    def test_live_draft_only_for_the_run_launcher(self):
        # Another reader of the same run may lack the launcher's reference-material
        # rights; the draft is unchecked model text, so only the launcher gets it.
        other, assemble = self._progress({"hospital_live_view": True}, include_report=True,
                                         reader="colleague", launcher="u")
        self.assertIs(other["live_view"], False)
        self.assertEqual(other["report_text"], "院内报告正文")  # terminal body still read for this reader
        self.assertEqual(assemble.call_args.kwargs["user_id"], "colleague")
        admin_like, _ = self._progress({"hospital_live_view": True}, include_report=True,
                                       reader="", launcher="")
        self.assertIs(admin_like["live_view"], False)  # unknown identity never matches

    def test_refresh_flag_defaults_to_mainline_rule(self):
        from app.services import general_task_service as gts

        with patch.object(gts, "_create_general_task_internal", return_value={}) as inner:
            gts.create_general_task(None, {})
            self.assertIsNone(inner.call_args.kwargs["refresh_source"])
            gts.create_general_task(None, {}, refresh_patient_record_source=False)
            self.assertIs(inner.call_args.kwargs["refresh_source"], False)


if __name__ == "__main__":
    unittest.main()
