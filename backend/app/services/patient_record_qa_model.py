"""One physical attempt, exact patient route; no shared settings mutation."""
import asyncio
from dataclasses import replace
import httpx
from app.services import patient_record_models as models


def call_once(task, context, schema, version, policy, *, max_tokens, timeout, expected_model=None, resolved=None, expected_comparison=None):
    from app.core.database import get_conn
    from app.core.config import get_settings
    from app.llm.client import LLMClient
    from app.services.patient_record_identity import _authorize_transmission
    if task not in models.QA_TASKS:raise RuntimeError('PATIENT_RECORD_TASK_UNKNOWN')
    if expected_comparison is not None and models.comparison_enabled() != expected_comparison:
        raise RuntimeError('PATIENT_RECORD_QA_COMPARISON_CHANGED')
    if expected_model is not None and models.comparison_enabled() and expected_model != models.COMPARISON_MODEL:
        raise RuntimeError('PATIENT_RECORD_QA_COMPARISON_CHANGED')
    settings=get_settings()
    if not settings.llm_enabled or settings.llm_mock_mode:raise RuntimeError('MODEL_MOCK_REJECTED')
    try:
        with get_conn() as conn:
            target=resolved or models.resolve_model(conn,task);conn.commit()
        if expected_model is not None and target.model_name != expected_model:
            raise RuntimeError('PATIENT_RECORD_MODEL_MISMATCH')
        _authorize_transmission(policy,'model',target.api_base)
    except ValueError as exc:
        # Route/authorization is not a malformed model response: do not spend
        # the single response retry or consult a default provider.
        raise RuntimeError('PATIENT_RECORD_ROUTE_OR_AUTH_FAILED') from exc
    class Client(LLMClient):
        def _record_attempt_audit(self,**kw):
            self.usage=kw['usage']; self.controls=kw['generation_controls']
            super()._record_attempt_audit(**kw)
    client=Client()
    client.settings=replace(settings,llm_retry_attempts=0,llm_max_tokens=max_tokens,
        llm_enable_thinking=False if target.model_name==models.COMPARISON_MODEL else settings.llm_enable_thinking,
        patient_record_fact_request_priority=0 if settings.patient_record_fact_request_priority is not None else None)
    client._http.close()
    client._http=httpx.Client(timeout=httpx.Timeout(max(.1,timeout),connect=min(10,max(.1,timeout))))
    client.usage={}
    try:
        data,meta=client.call_structured_exact(task_name=task,context=context,output_model=schema,
            resolved=target,source_context={'source_kind':'patient_record','source_id':version},deterministic=True)
        models.validate_meta(meta, expected_model=target.model_name, task=task)
        return data,{**meta,**client.usage,'max_tokens':max_tokens,
                     'thinking':'provider_default' if target.model_name==models.COMPARISON_MODEL else 'disabled'}
    finally:client._http.close()


async def call(task,context,schema,version,policy,**limits):
    return await asyncio.to_thread(call_once,task,context,schema,version,policy,**limits)
