"""Read-only local proof reproduction; loads credentials without displaying them."""
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))

from dotenv import load_dotenv

ENV_ROOT = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
load_dotenv(ENV_ROOT / '.env', override=False)
load_dotenv(ENV_ROOT / 'backend/.env', override=False)

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from app.core.config import get_settings
from app.core.database import loads_json
from app.services import per_check_packet_service as packets
from app.services.patient_record_publish_service import (
    trial_proof, version_fingerprint, encounter_trial_readiness,
)

RUN_ID = '48a6c4ee-9426-4a5b-86f4-26ca68a72055'
parts = conninfo_to_dict(get_settings().pg_dsn)
assert parts.get('host') in ('127.0.0.1', 'localhost') and not parts.get('service')
assert parts['dbname'] == 'pharmacy_review'
dsn = make_conninfo(**{**parts, 'hostaddr': '127.0.0.1'})

with psycopg.connect(dsn, row_factory=dict_row, options=(
        '-c default_transaction_read_only=on -c statement_timeout=30000 '
        '-c application_name=publish_proof_v2_readonly')) as conn:
    read_only = conn.execute('SHOW default_transaction_read_only').fetchone()['default_transaction_read_only']
    transaction_read_only = conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only']
    assert read_only == transaction_read_only == 'on'
    parent = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (RUN_ID,)).fetchone()
    version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
        (parent['skill_version_id'],)).fetchone()
    options = loads_json(parent['options_json'], {})
    report = loads_json(parent['output_object_json'], {})
    snapshot = loads_json(parent['skill_version_snapshot_json'], {})
    audits = conn.execute('''SELECT audit_call_id,model_name,status_code,error_kind,request_hash,
        generation_params_json FROM llm_call_audit WHERE run_id=%s ORDER BY created_at''', (RUN_ID,)).fetchall()
    pages = packets.store.packet_items(conn, RUN_ID)
    state_before = dict(parent=parent, version=version, audits=audits, pages=pages)
    assert packets.real_trial_audits(conn, parent) is True
    _, proof = trial_proof(conn, parent['skill_id'], parent['skill_version_id'], RUN_ID, lock=False)
    ready = encounter_trial_readiness(conn, skill_id=parent['skill_id'], version_id=parent['skill_version_id'],
        version=version, role='admin', run_id=RUN_ID)
    assert ready['trial_valid'] is True and ready['can_approve'] is True
    state_after = dict(
        parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (RUN_ID,)).fetchone(),
        version=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (parent['skill_version_id'],)).fetchone(),
        audits=conn.execute('''SELECT audit_call_id,model_name,status_code,error_kind,request_hash,
            generation_params_json FROM llm_call_audit WHERE run_id=%s ORDER BY created_at''', (RUN_ID,)).fetchall(),
        pages=packets.store.packet_items(conn, RUN_ID))
    assert state_before == state_after
    result = dict(checked_at=datetime.now(timezone.utc).isoformat(), workspace=str(ROOT),
        default_transaction_read_only=read_only, transaction_read_only=transaction_read_only,
        run_id=RUN_ID, run_status=parent['status'], run_purpose=parent['run_purpose'],
        skill_version_id=parent['skill_version_id'], execution_mode=report['execution_mode'],
        version_fingerprint_matches=version_fingerprint(version) == snapshot['encounter_trial_content_hash'],
        completion=report['completion'], packet_execution=report['packet_execution'],
        frozen_route=options['_packet_execution']['route_identity'], real_trial_audits=True, trial_proof=proof,
        readiness={k: ready[k] for k in ('trial_valid', 'reason', 'can_approve', 'approved', 'publish_reason')},
        is_published=version['is_published'], business_rows_unchanged=True,
        audits=[dict(audit_call_id=a['audit_call_id'], model_name=a['model_name'], status_code=a['status_code'],
            error_kind=a['error_kind'], request_hash_nonempty=bool((a['request_hash'] or '').strip()),
            **loads_json(a['generation_params_json'], {}).get('audit_metadata', {})) for a in audits],
        code_sha256={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in (
            ROOT / 'backend/app/services/per_check_packet_service.py',
            ROOT / 'backend/app/services/patient_record_publish_service.py')})
    conn.rollback()
print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
