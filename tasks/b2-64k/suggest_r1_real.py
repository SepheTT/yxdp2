"""Bounded creation-only model validation; business PG remains read-only.

Reuses the production authoring call and scope-suggestion owner. Audit receipts
are redirected to this local experiment ledger, not the business database.
No patient text is loaded or sent; only the saved author's rules and guide.
"""
from dataclasses import replace
import json
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.parse import urlsplit

from readonly import configure,database
from measure_r0_continued import saved
from measure_r1 import authoring

HERE=Path(__file__).resolve().parent
LEDGER=HERE/'R1-semantic-calls.jsonl'
RESULT=HERE/'R1-semantic-suggestion.json'


def append(value):
    with LEDGER.open('a') as stream:stream.write(json.dumps(value,ensure_ascii=False)+'\n')


def main():
    configure()
    from app.services import authoring_reference_scope as owner,packet_v2_contract
    from app.llm.client import LLMClient
    from app.services.llm_registry_service import resolve_provider_for_model_name
    import httpx
    with database() as conn:
        _,pages=saved(conn,'PPI');checkpoint,user=authoring(conn,pages[0][1]['frozen'])
        catalog=owner.propose(conn,checkpoint,user_id=user)
        runtime=packet_v2_contract.authoring_bridge_runtime(conn,user_id=user,is_admin=True)
        assert runtime['model']=='qwen3.6-35b-a3b'
        resolved=resolve_provider_for_model_name(conn,model_name=runtime['model'],task_name='general_capability_authoring_v1')
        if RESULT.exists():
            saved_result=json.loads(RESULT.read_text())
            if owner.with_suggestion(catalog,saved_result).get('status')=='suggested':
                print('reused_saved_suggestion; model_calls=0');return
        if '--run' not in sys.argv:
            print('model_calls=0; explicit --run required');return
        events=[json.loads(line) for line in LEDGER.read_text().splitlines()] if LEDGER.exists() else []
        count=sum(e['event']=='sent' for e in events)
        def request(req):
            nonlocal count
            assert count<10,'R1 actual-call limit reached'
            assert req.method=='POST' and req.url.host==urlsplit(resolved.api_base).hostname
            payload=json.loads(req.content)
            assert payload['model']=='qwen3.6-35b-a3b'
            count+=1
            append(dict(event='sent',call_number=count,payload_hash=owner.digest(payload),model=payload['model'],
                enable_thinking=payload.get('enable_thinking'),max_tokens=payload['max_tokens']))
        def response(resp):
            resp.read()
            try:body=resp.json()
            except ValueError:body={}
            choice=(body.get('choices') or [{}])[0]
            append(dict(event='response',call_number=count,status=resp.status_code,usage=body.get('usage'),
                finish_reason=choice.get('finish_reason'),tool_calls=len((choice.get('message') or {}).get('tool_calls') or [])))
        def audit(**kwargs):
            append(dict(event='audit',call_number=count,request_hash=kwargs['request_hash'],
                status=kwargs['status_code'],usage=kwargs['usage'],elapsed_ms=kwargs['elapsed_ms'],
                error_type=type(kwargs['error']).__name__ if kwargs.get('error') else None))
        client=LLMClient()
        client.settings=replace(client.settings,llm_retry_attempts=0,redis_url='',llm_mock_mode=False)
        client._http.close()
        client._http=httpx.Client(timeout=httpx.Timeout(300,connect=15),trust_env=False,follow_redirects=False,
            event_hooks=dict(request=[request],response=[response]))
        client._record_attempt_audit=audit
        with patch('app.llm.client.get_conn',database):
            try:
                result=owner.make_suggestions(conn,checkpoint,catalog,runtime,user_id=user,llm_client=client)
            except Exception as exc:
                append(dict(event='failed',error_type=type(exc).__name__,calls=count))
                print(json.dumps(dict(status='failed',error_type=type(exc).__name__,calls=count)))
                raise SystemExit(1)
            finally:client._http.close()
        RESULT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(dict(status='success',calls=result['model_calls'],
            suggested=sum(len(a['suggested']) for a in result['aspects']),
            possible=sum(len(a['possible']) for a in result['aspects']),
            pages=result['pages']),ensure_ascii=False))
        conn.rollback()


if __name__=='__main__':main()
