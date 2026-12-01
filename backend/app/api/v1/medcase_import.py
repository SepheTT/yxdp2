"""Submit authenticated imports to the hospital's existing task service."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import time
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_db
from app.api.v1.patient_records import _writer
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.medcase_categories import identity, validate_categories
from app.services import medcase_auto_read_service as auto_read
from app.core.database import execute, fetch_one, utc_now_iso

router = APIRouter(prefix="/medcase-import", tags=["medcase-import"])
logger = logging.getLogger(__name__)
NOT_CONFIGURED = "病案导入服务尚未配置，请管理员在后端配置 MEDCASE_IMPORT_API_URL 等参数"
# 普通药师看不懂配置项名；只有管理员看到上面那句。
NOT_CONFIGURED_MEMBER = "病案导入服务尚未开通，请联系管理员"


def not_configured_message(user: CurrentUser | None) -> str:
    return NOT_CONFIGURED if user is not None and user.is_admin else NOT_CONFIGURED_MEMBER


# The import service address, institution and service token are deployment
# configuration (MEDCASE_IMPORT_API_URL / MEDCASE_IMPORT_INST_ID /
# MEDCASE_IMPORT_TOKEN). They are read per call so submission, the query proxy
# and background polling share one source, and never reach the browser.
def _env_or_setting(env_name: str, setting: str) -> str:
    value = os.getenv(env_name)
    if value is None:
        from app.core.config import get_settings
        value = getattr(get_settings(), setting, "") or ""
    return str(value).strip()


def ext_inst_id() -> str:
    return _env_or_setting("MEDCASE_IMPORT_INST_ID", "medcase_import_inst_id")


def ext_token() -> str:
    return _env_or_setting("MEDCASE_IMPORT_TOKEN", "medcase_import_token")


def remote_headers(ext_user_id: str, inst_id: str | None = None) -> dict:
    return {"X-Ext-Token": ext_token(), "X-User-Id": ext_user_id,
            "X-Inst-Id": ext_inst_id() if inst_id is None else inst_id}


class ImportSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["inpatient", "discharged"]
    mc_codes: list[str] = Field(min_length=1, max_length=1000)
    category_ids: list[UUID] = Field(default_factory=list, max_length=100)


def sign_context(context: dict, key: str) -> str:
    payload = json.dumps(context, separators=(",", ":"), sort_keys=True).encode()
    encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    signature = hmac.new(key.encode(), encoded.encode(), hashlib.sha256).hexdigest()
    return f"{encoded}.{signature}"


def _import_api_url() -> str:
    return _env_or_setting("MEDCASE_IMPORT_API_URL", "medcase_import_api_url").rstrip("/")


def _signing_key() -> str:
    return _env_or_setting("MEDCASE_CATEGORY_SIGNING_KEY", "medcase_category_signing_key")


def _require_config(*, url: str | None = None, signing: bool = False, user: CurrentUser | None = None) -> str:
    """Every value the operation needs, checked before anything is recorded or sent."""
    url = _import_api_url() if url is None else url
    if not url or not ext_token() or not ext_inst_id() or (signing and len(_signing_key()) < 32):
        raise HTTPException(503, not_configured_message(user))
    return url


@router.post("")
def submit_import(body: ImportSubmission, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    url = _require_config(signing=True, user=user)
    key = _signing_key()

    codes = list(dict.fromkeys(
        code for value in body.mc_codes for code in re.split(r"[\s,，]+", value) if code
    ))
    inpatient = body.kind == "inpatient"
    if not codes or len(codes) > 1000 or (inpatient and (
        len(codes) > 20 or any(not re.fullmatch(r"[A-Za-z0-9]+-[0-9]+", code) for code in codes)
    )):
        raise HTTPException(422, "病案号为空、格式错误或超过批量限制")

    account = identity(conn, user.user_id)
    ext_id = account["external_id"]
    if not ext_id:
        raise HTTPException(422, "当前账号未配置医疗外部系统用户 ID")
    category_ids = validate_categories(conn, account["owner"], body.category_ids)
    context = {
        "version": 1,
        "user_id": account["owner"],
        "category_ids": category_ids,
        "kind": body.kind,
        "mc_codes": codes,
        "ext_user_id": ext_id,
        "inst_id": ext_inst_id(),
        "expires_at": int(time.time()) + 300,
    }
    submission = auto_read.register_submission(conn, user.user_id, account, body.kind, codes, ext_inst_id(), url)
    if submission:
        context['auto_read_submission_id'] = submission
    try:
        result = _send_import(url, ext_id, inpatient, codes, context, key, body.kind)
    except HTTPException as exc:
        if 400 <= exc.status_code < 500:
            auto_read.submission_rejected(conn, submission)
        else:
            auto_read.submission_unknown(conn, submission)
        raise
    auto_read.record_submission_result(conn, submission, body.kind, result)
    return ok(result)


def _send_import(url, ext_id, inpatient, codes, context, key, kind):
    path = "/medical-record-import/batch" if inpatient else "/tasks/import-mc-online"
    payload = {"mc_codes": codes if inpatient else ",".join(codes), "category_context": sign_context(context, key)}
    try:
        response = httpx.post(
            f"{url}/aimcapi{path}", json=payload, timeout=30,
            headers=remote_headers(ext_id),
        )
    except httpx.HTTPError as exc:
        logger.warning("Medcase import request failed kind=%s error=%s", kind, type(exc).__name__)
        raise HTTPException(502, "无法连接病案导入服务或请求超时，请检查任务列表后再重试") from exc

    if response.status_code >= 500:
        logger.warning("Medcase import upstream failed kind=%s status=%s", kind, response.status_code)
        if response.status_code == 503:
            raise HTTPException(502, "病案导入服务暂不可用，请检查远端服务和平台数据库同步配置")
        raise HTTPException(
            502,
            f"病案导入服务返回 HTTP {response.status_code}，请检查远端日志及其到平台数据库的连接",
        )

    try:
        result = response.json()
        if not isinstance(result, dict):
            raise ValueError("Expected a JSON object")
    except ValueError as exc:
        logger.warning("Medcase import returned invalid JSON kind=%s status=%s", kind, response.status_code)
        raise HTTPException(502, "病案导入服务响应格式无效，请检查任务列表后再重试") from exc

    if not response.is_success or result.get("success") is False:
        status = response.status_code if 400 <= response.status_code < 500 and response.status_code != 401 else 502
        detail = result.get("detail") or result.get("message") or "创建导入任务失败"
        raise HTTPException(status, detail)
    return result


class AutoReadQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['inpatient', 'discharged']
    task_ids: list[str] = Field(default_factory=list, max_length=100)


@router.get('/config')
def import_config(user: CurrentUser = Depends(_writer)):
    return ok({'auto_read_enabled': auto_read.enabled()})


@router.post('/auto-reads/query')
def query_auto_reads(body: AutoReadQuery, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(auto_read.query_jobs(conn, user.user_id, body.task_ids, body.kind))


@router.post('/auto-reads/{job_id}/retry')
def retry_auto_read(job_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(auto_read.retry_read(conn, job_id, user.user_id))


class RemoteRetry(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['inpatient', 'discharged']
    task_id: str = Field(min_length=1, max_length=100)


@router.post('/retry')
def retry_remote_import(body: RemoteRetry, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return _remote_action(conn, user, body, 'retry')


@router.post('/cancel')
def cancel_remote_import(body: RemoteRetry, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    if body.kind != 'discharged':
        raise HTTPException(422, '仅出院导入支持取消')
    return _remote_action(conn, user, body, 'cancel')


def _remote_action(conn, user, body, action):
    from urllib.parse import quote
    job = fetch_one(conn, 'SELECT * FROM medcase_auto_read_jobs WHERE actor_id=%s AND kind=%s AND remote_task_id=%s FOR UPDATE',
                    (user.user_id, body.kind, body.task_id))
    account = identity(conn, user.user_id)
    if not account['external_id']:
        raise HTTPException(422, '当前账号未配置医疗外部系统用户 ID')
    if job:
        auto_read.actor(conn, job)
    url = _require_config(url=job['api_url'] if job else None, user=user)
    path = '/medical-record-import/tasks/' if body.kind == 'inpatient' else '/tasks/'
    task_id = quote(body.task_id, safe='')
    headers = remote_headers(account['external_id'])
    try:
        if body.kind == 'discharged' and not job:
            # The external detail/retry endpoints do not establish ownership on
            # their own. Verify the task's recorded scope before acting on it.
            detail = httpx.get(url + '/aimcapi/tasks/taskInfo?task_id=' + task_id + '&include_logs=false',
                               timeout=5, headers=headers)
            detail.raise_for_status()
            task = detail.json()
            data = task.get('task_data') if isinstance(task, dict) else None
            if (not isinstance(data, dict) or task.get('id') != body.task_id or
                    task.get('task_type') != 'import_medical_record_online' or
                    data.get('userid') != account['external_id'] or data.get('instid') != ext_inst_id()):
                raise HTTPException(404, '导入任务不存在或无权操作')
            context = data.get('category_context')
            context = context if isinstance(context, dict) else {}
            job = fetch_one(conn, """SELECT * FROM medcase_auto_read_jobs WHERE actor_id=%s AND kind='discharged'
                AND submission_id=%s AND mc_code=%s FOR UPDATE""", (user.user_id, context.get('auto_read_submission_id'), data.get('mc_code')))
            if job:
                auto_read.require_task_context(task, job)
                auto_read.actor(conn, job)
        response = httpx.put(url + '/aimcapi' + path + task_id + '/' + action, timeout=20, headers=headers)
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or result.get('success') is not True:
            raise ValueError('invalid result')
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, '导入操作未确认成功，请刷新外部任务状态后再试') from exc
    if job:
        execute(conn, """UPDATE medcase_auto_read_jobs SET status=%s,remote_status=NULL,remote_task_id=%s,
            error_code=NULL,attempts=0,next_attempt_at=0,updated_at=%s WHERE job_id=%s""",
            ('cancelled' if action == 'cancel' else 'waiting_remote', body.task_id, utc_now_iso(), job['job_id']))
    return ok(result)


# ── Read-only query proxy ────────────────────────────────────────────────
# The import page used to call the import service straight from the browser
# with a fixed token. These endpoints forward the same GET requests from the
# backend: the external user id comes from the signed-in account, the token,
# institution and address from deployment configuration. Responses are passed
# through unchanged inside the platform's ``ok`` envelope.
def _proxy_get(conn, user: CurrentUser, path: str, params: dict | None = None):
    url = _require_config(user=user)
    account = identity(conn, user.user_id)
    if not account["external_id"]:
        raise HTTPException(422, "当前账号未配置医疗外部系统用户 ID，请联系管理员在用户管理中填写")
    query = {key: value for key, value in (params or {}).items() if value not in (None, "")}
    try:
        response = httpx.get(f"{url}/aimcapi{path}", params=query, timeout=15,
                             headers=remote_headers(account["external_id"]))
    except httpx.HTTPError as exc:
        logger.warning("Medcase import query failed path=%s error=%s", path, type(exc).__name__)
        raise HTTPException(502, "无法连接病案导入服务或请求超时，请稍后重试") from exc
    try:
        result = response.json()
    except ValueError as exc:
        raise HTTPException(502, f"病案导入服务返回格式无效 (HTTP {response.status_code})") from exc
    if response.status_code >= 500:
        raise HTTPException(502, f"病案导入服务暂不可用 (HTTP {response.status_code})")
    if not response.is_success or (isinstance(result, dict) and result.get("success") is False):
        status = response.status_code if 400 <= response.status_code < 500 and response.status_code != 401 else 502
        detail = (result.get("detail") or result.get("message")) if isinstance(result, dict) else None
        raise HTTPException(status, detail if isinstance(detail, str) and detail else "病案导入服务查询失败")
    return ok(result)


@router.get("/medical-record-import/tasks")
def list_inpatient_import_tasks(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=200),
                                user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return _proxy_get(conn, user, "/medical-record-import/tasks", {"page": page, "page_size": page_size})


@router.get("/medical-record-import/batch/{batch_id}")
def get_inpatient_import_batch(batch_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    from urllib.parse import quote
    return _proxy_get(conn, user, "/medical-record-import/batch/" + quote(batch_id, safe=""))


@router.get("/tasks")
def list_discharged_import_tasks(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=200),
                                 scope: Literal["all", "mine"] = "all", status: str | None = Query(None, max_length=40),
                                 user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return _proxy_get(conn, user, "/tasks", {"page": page, "page_size": page_size, "scope": scope, "status": status})


@router.get("/tasks/taskInfo")
def get_discharged_import_task(task_id: str = Query(min_length=1, max_length=100),
                               user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return _proxy_get(conn, user, "/tasks/taskInfo", {"task_id": task_id, "include_logs": "false"})


@router.get("/tasks/{task_id}/logs")
def get_discharged_import_task_logs(task_id: str, limit: int = Query(50, ge=1, le=500),
                                    user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    from urllib.parse import quote
    return _proxy_get(conn, user, "/tasks/" + quote(task_id, safe="") + "/logs", {"limit": limit})

