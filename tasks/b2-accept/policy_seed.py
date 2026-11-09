"""Copy the user-approved model transmission authorization from the local
business DB (read-only) into the isolated DB. Model entry only; endpoint must
equal the frozen route's api_base. Writes a receipt; prints no secrets."""
import json, hashlib, datetime
from common import install_env, PRIVATE, source_conn
install_env()
KEY = 'patient_record_processing_policy'
with source_conn() as b:
    src = json.loads(b.execute('SELECT setting_value_json FROM system_settings WHERE setting_key=%s', (KEY,)).fetchone()['setting_value_json'])
model = dict(src['model'])
assert model.get('configured') and model.get('mode') == 'external_authorized'
from app.core.database import get_conn, fetch_one, execute
from app.services.llm_registry_service import resolve_provider_for_model_name
from app.services.patient_record_models import SKILL_RUN_TASK
with get_conn() as conn:
    target = resolve_provider_for_model_name(conn, model_name='qwen3.6-35b-a3b', task_name=SKILL_RUN_TASK)
    assert model['endpoint'].rstrip('/') == target.api_base.rstrip('/'), 'endpoint differs from route'
    before = fetch_one(conn, 'SELECT setting_value_json FROM system_settings WHERE setting_key=%s', (KEY,))
    value = dict(model=dict(model, copied_from='local business DB pharmacy_review', copied_at=datetime.datetime.now(datetime.timezone.utc).isoformat()))
    if before:
        cur = json.loads(before['setting_value_json']); cur['model'] = value['model']; value = cur
        execute(conn, 'UPDATE system_settings SET setting_value_json=%s, updated_at=%s, updated_by=%s WHERE setting_key=%s',
            (json.dumps(value, ensure_ascii=False), value['model']['copied_at'], 'b2-accept-policy-seed', KEY))
    else:
        execute(conn, 'INSERT INTO system_settings(setting_key, setting_value_json, updated_at, updated_by) VALUES(%s,%s,%s,%s)',
            (KEY, json.dumps(value, ensure_ascii=False), value['model']['copied_at'], 'b2-accept-policy-seed'))
    conn.commit()
receipt = dict(at=datetime.datetime.now(datetime.timezone.utc).isoformat(), key=KEY, had_before=bool(before),
    model_endpoint_matches_route=True, source_updated_by=model.get('updated_by'),
    value_sha256=hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest())
(PRIVATE / 'policy-seed-receipt.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
print(json.dumps(receipt, ensure_ascii=False))
