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
from fastapi import APIRouter, Depends, HTTPException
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
EXT_INST_ID = os.getenv("MEDCASE_IMPORT_INST_ID", "")
EXT_TOKEN = os.getenv("MEDCASE_IMPORT_TOKEN", "")
DEVELOPMENT_URL = os.getenv("MEDCASE_IMPORT_API_URL", "")
PRODUCTION_URL = os.getenv("MEDCASE_IMPORT_API_URL", "")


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
    default_url = PRODUCTION_URL if os.getenv("APP_ENV", "").strip().lower() == "production" else DEVELOPMENT_URL
    return os.getenv("MEDCASE_IMPORT_API_URL", os.getenv("VITE_MED_EXT_API", default_url)).strip().rstrip("/")


@router.post("")
def submit_import(body: ImportSubmission, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    url = _import_api_url()
    key = os.getenv("MEDCASE_CATEGORY_SIGNING_KEY", "")
    if not url or len(key.strip()) < 32:
        raise HTTPException(503, "病案导入服务尚未配置")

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
        "inst_id": EXT_INST_ID,
        "expires_at": int(time.time()) + 300,
    }
    submission = auto_read.register_submission(conn, user.user_id, account, body.kind, codes, EXT_INST_ID, url)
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
            headers={"X-Ext-Token": EXT_TOKEN, "X-User-Id": ext_id, "X-Inst-Id": EXT_INST_ID},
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
    url = job['api_url'] if job else _import_api_url()
    path = '/medical-record-import/tasks/' if body.kind == 'inpatient' else '/tasks/'
    task_id = quote(body.task_id, safe='')
    headers = {'X-Ext-Token': EXT_TOKEN, 'X-User-Id': account['external_id'], 'X-Inst-Id': EXT_INST_ID}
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
                    data.get('userid') != account['external_id'] or data.get('instid') != EXT_INST_ID):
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
