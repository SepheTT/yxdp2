"""One local trial using this checkout, the exact prior version/input, no server restart.

No .env loading, application startup, route repair or model override. Runtime
credentials must already be supplied by the invoking process's environment.
"""
import asyncio
import json
import logging
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
os.environ['YXDP2_TEST_MODE'] = '1'  # config.py skips both .env files
os.environ['LLM_MOCK_MODE'] = 'false'
os.environ['MODEL_REGISTRY_ENABLED'] = 'true'
os.environ['PG_DSN'] = 'postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review'
logging.disable(logging.CRITICAL)  # Only the safe summary below is printed.

PRIOR_RUN = '0459e82c-3396-432f-8b00-9efe20f1fb9a'
VERSION = 'c18e1e41-14a2-4b6d-805a-2cf1879bf742'


async def main():
    from app.core.database import get_conn, fetch_one, loads_json
    from app.services.patient_record_models import resolve_skill_run_model
    from app.services.skill_run_service import stream_skill_run
    from app.services.check_result_completion import for_saved_run
    with get_conn() as conn:
        prior = fetch_one(conn, 'SELECT skill_id,skill_version_id,user_id,inputs_json FROM general_runs WHERE run_id=%s', (PRIOR_RUN,))
        assert prior and prior['skill_version_id'] == VERSION
        inputs = loads_json(prior['inputs_json'], {})['general_input']
        assert inputs['encounter'] == dict(encounter_id='1bcaec10-330d-4e21-b3df-c76a8c708991',
            version_id='f5214368-dce2-46af-8822-84da1a5ef67a')
        skill = fetch_one(conn, 'SELECT * FROM skills WHERE skill_id=%s', (prior['skill_id'],))
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (VERSION,))
        actor = fetch_one(conn, 'SELECT role FROM users WHERE user_id=%s', (prior['user_id'],))
        # Read-only exact-route preflight before any run INSERT or model call.
        model = resolve_skill_run_model(conn)
        print(json.dumps(dict(stage='preflight',model=model.model_name), ensure_ascii=False), flush=True)
        run_id, stream = await stream_skill_run(conn, skill, version,
            user_id=prior['user_id'],is_admin=actor['role']=='admin',inputs=inputs,
            source='label_unreadable_nonblocking_acceptance',run_purpose='studio_eval',
            lifecycle_enforcement='allow_non_active')
        conn.commit()
    print(json.dumps(dict(stage='started',run_id=run_id)), flush=True)
    async for _ in stream:
        pass
    with get_conn() as conn:
        row = fetch_one(conn, '''SELECT run_id,status,length(output) AS output_chars,error_stage,
            skill_version_snapshot_json,output_object_json,options_json,agent_trace_json
            FROM general_runs WHERE run_id=%s''', (run_id,))
        completion = for_saved_run(row) or {}
        frozen = loads_json(row['skill_version_snapshot_json'], {})
        print(json.dumps(dict(stage='finished',run_id=run_id,status=row['status'],
            output_chars=row['output_chars'],error_stage=row['error_stage'],
            completion_state=completion.get('state'),manual_count=completion.get('manual_count'),
            unavailable_references=frozen.get('_unavailable_references',[])),ensure_ascii=False),flush=True)
        return 0 if row['status']=='success' and row['output_chars'] else 1


if __name__ == '__main__':
    try:
        sys.exit(asyncio.run(main()))
    except Exception as exc:
        print(json.dumps(dict(stage='blocked',exception_type=type(exc).__name__)),flush=True)
        sys.exit(1)
