"""Scoped structure-replacement receipts. No model calls or global pause override."""
import json
import uuid

from app.core.database import execute, fetch_one, utc_now_iso

KEY = 'facts_maintenance'
OPS = 'rebuild_stale_record_facts/v1'
ACTIVE = ('requested', 'pending', 'running')
MESSAGES = {
    'required': '病历结构已更新，用药整理需要重新生成。你可以先查看原文或直接提问。',
    'running': '病历结构已更新，用药整理正在重建。本次先按病历原文查找。',
    'cancelled': '病历结构已更新，用药整理已暂停。你可以先查看原文或直接提问。',
    'failed': '病历结构已更新，用药整理暂未完成。你可以先查看原文；需要完整用药清单的检查请稍后重试。',
}


def request(row):
    return json.loads(row.get('state_json') or '{}').get(KEY) if row else None


def save(conn, sid, receipt):
    # Merge one field only: directory checkpoints and immutable artifacts stay intact.
    execute(conn, """UPDATE patient_record_structures SET
        state_json=(state_json::jsonb || jsonb_build_object(%s::text,%s::jsonb))::text
        WHERE structure_id=%s""", (KEY, json.dumps(receipt), sid))


def permission_sql(receipt, target='s', version='v', *, generation=None, active=True):
    """One predicate for scheduler scans AND the execution-time DB permission."""
    r,s,v=receipt,target,version
    predicate=f"""{v}.status='active' AND {s}.status='complete'
        AND {s}.version_id={v}.version_id AND {s}.parse_run_id={v}.parse_run_id
        AND {r}->>'reason'='structure_replaced'
        AND {r}->>'origin' IN ('structure_publication','{OPS}') AND {r}->>'request_id' IS NOT NULL
        AND {r}->>'version_id'={v}.version_id AND {r}->>'parse_run_id'={v}.parse_run_id
        AND {r}->>'target_structure_id'={s}.structure_id
        AND EXISTS (SELECT 1 FROM encounter_fact_generations old_g
            JOIN patient_record_structures old_s ON old_s.structure_id=old_g.structure_id
            WHERE old_g.generation_id={r}->>'from_generation_id'
            AND old_g.version_id={v}.version_id AND old_g.parse_run_id={v}.parse_run_id
            AND old_g.status IN ('published','superseded') AND old_g.structure_id<>{s}.structure_id
            AND old_s.version_id=old_g.version_id AND old_s.parse_run_id=old_g.parse_run_id AND old_s.status='superseded'
            AND old_g.structure_id={r}->>'from_structure_id' AND old_g.input_hash={r}->>'from_input_hash')"""
    if active:predicate+=f" AND {r}->>'status' IN ('requested','pending','running')"
    if generation:
        g=generation
        predicate+=f""" AND {r}->>'generation_id'={g}.generation_id
            AND {r}->>'request_id'={g}.state_json::jsonb->'facts_maintenance'->>'request_id'
            AND {g}.version_id={v}.version_id AND {g}.parse_run_id={v}.parse_run_id AND {g}.structure_id={s}.structure_id"""
    return '('+predicate+')'


def verified(conn, version, target, receipt, *, active=True):
    if not receipt or (active and receipt.get('status') not in ACTIVE): return False
    if (version['status'] != 'active' or target['status'] != 'complete'
            or receipt.get('reason') != 'structure_replaced'
            or receipt.get('origin') not in ('structure_publication', OPS)
            or not receipt.get('request_id')
            or any(receipt.get(k) != value for k, value in (
                ('version_id', version['version_id']), ('parse_run_id', version['parse_run_id']),
                ('target_structure_id', target['structure_id'])))
            or target['version_id'] != version['version_id']
            or target['parse_run_id'] != version['parse_run_id']): return False
    # A superseded published generation remains valid provenance; failed/pending
    # generations and foreign version/parse IDs cannot confer maintenance rights.
    return bool(fetch_one(conn,"""SELECT 1 FROM encounter_versions v
        JOIN patient_record_structures s ON s.version_id=v.version_id
        CROSS JOIN (SELECT %s::jsonb AS receipt) r
        WHERE v.version_id=%s AND s.structure_id=%s AND """+permission_sql('r.receipt',active=active),
        (json.dumps(receipt),version['version_id'],target['structure_id'])))


def auto_rebuild_enabled():
    """Automatic rebuild on structure replacement follows the global fact switch."""
    from app.services.patient_record_facts_storage import facts_enabled
    return facts_enabled()


def register(conn, version_id, run_id, sid, *, origin='structure_publication', batch_id=None):
    # The common publication boundary already owns the target row. The ops path
    # takes the same row lock; no parse lock is added after a caller's version lock.
    target = fetch_one(conn, 'SELECT * FROM patient_record_structures WHERE structure_id=%s FOR UPDATE', (sid,))
    version = fetch_one(conn, 'SELECT * FROM encounter_versions WHERE version_id=%s', (version_id,))
    if not target or not version or run_id != version['parse_run_id']: return None
    if origin == 'structure_publication' and not auto_rebuild_enabled():
        # User decision (11-10): while the global switch pauses fact extraction,
        # a structure replacement must not start model work on its own. Readers
        # still show “需要重新生成”; an operator batch can request a rebuild.
        return None
    existing = request(target)
    if existing and not (origin=='structure_publication'
            and existing.get('from_generation_id')!=version['current_fact_generation_id']):
        return existing  # Same replacement: cancellation/failure is never auto-reset.
    receipt = dict(request_id=uuid.uuid4().hex, version_id=version_id, parse_run_id=run_id,
        target_structure_id=sid, from_generation_id=version['current_fact_generation_id'],
        reason='structure_replaced', origin=origin, status='requested', created_at=utc_now_iso())
    if batch_id: receipt['batch_id'] = batch_id
    source=fetch_one(conn,"""SELECT structure_id,input_hash FROM encounter_fact_generations
        WHERE generation_id=%s AND status='published' AND version_id=%s AND parse_run_id=%s
        AND snapshot_json::jsonb->>'version_id'=version_id AND snapshot_json::jsonb->>'parse_run_id'=parse_run_id
        AND snapshot_json::jsonb->>'structure_id'=structure_id""",(receipt['from_generation_id'],version_id,run_id))
    if not source:return None
    receipt.update(from_structure_id=source['structure_id'],from_input_hash=source['input_hash'])
    if not verified(conn, version, target, receipt): return None
    save(conn, sid, receipt)
    return receipt


def permit(conn, version, target, generation=None):
    receipt = request(target)
    if not verified(conn, version, target, receipt): return None
    if generation:
        bound = json.loads(generation.get('state_json') or '{}').get(KEY)
        if (not bound or bound.get('request_id') != receipt['request_id']
                or receipt.get('generation_id') != generation['generation_id']
                or any(generation[k] != receipt[r] for k, r in (
                    ('version_id','version_id'), ('parse_run_id','parse_run_id'),
                    ('structure_id','target_structure_id')))): return None
    return receipt


def generation_permit(conn, generation):
    version = fetch_one(conn, 'SELECT * FROM encounter_versions WHERE version_id=%s', (generation['version_id'],))
    target = fetch_one(conn, 'SELECT * FROM patient_record_structures WHERE structure_id=%s', (generation['structure_id'],))
    return permit(conn, version, target, generation) if version and target else None


def transition(conn, generation, status, error_code=None):
    bound = json.loads(generation.get('state_json') or '{}').get(KEY)
    if not bound: return
    # Compare-and-swap preserves explicit cancellation and newer requests.
    execute(conn, """UPDATE patient_record_structures SET state_json=jsonb_set(state_json::jsonb,
        ARRAY[%s], (state_json::jsonb->%s) || %s::jsonb)::text
        WHERE structure_id=%s AND state_json::jsonb->%s->>'request_id'=%s
        AND state_json::jsonb->%s->>'status' IN ('requested','pending','running')""",
        (KEY, KEY, json.dumps(dict(status=status, generation_id=generation['generation_id'], error_code=error_code)),
         generation['structure_id'], KEY, bound['request_id'], KEY))


def view(conn, target):
    receipt = request(target)
    version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s',(target['version_id'],)) if receipt else None
    if not receipt or not verified(conn,version,target,receipt,active=False):
        return dict(reason='stale_structure', maintenance_status='required', notice=MESSAGES['required'])
    status, error = receipt['status'], receipt.get('error_code')
    if receipt.get('generation_id') and status in ACTIVE:
        generation = fetch_one(conn, 'SELECT status,error_code FROM encounter_fact_generations WHERE generation_id=%s', (receipt['generation_id'],))
        if generation: status, error = generation['status'], generation['error_code']
    state = 'running' if status in ACTIVE else 'cancelled' if status in ('cancelled','superseded') else 'failed' if status == 'failed' else 'required'
    return dict(reason='stale_structure', maintenance_status=status, notice=MESSAGES[state], error_code=error)


def control(conn, version_id, request_id, *, action, origin=OPS, batch_id=None):
    """Exact receipt only; callers never resume unrelated paused generations."""
    resume_digest=None
    if action=='resume':
        # HIS manifest verification may publish a changed directory. Do that
        # BEFORE taking structure/generation locks, avoiding old -> new row
        # lock inversion against a concurrent directory publication.
        candidate=fetch_one(conn,"SELECT * FROM patient_record_structures WHERE version_id=%s AND state_json::jsonb->%s->>'request_id'=%s",
            (version_id,KEY,request_id))
        saved=request(candidate)
        if not saved or saved['origin']!=origin or (batch_id and saved.get('batch_id')!=batch_id):
            raise ValueError('FACT_MAINTENANCE_SCOPE_INVALID')
        version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s',(version_id,))
        if not verified(conn,version,candidate,saved,active=False):raise ValueError('FACT_MAINTENANCE_INPUT_CHANGED')
        previous=fetch_one(conn,'SELECT * FROM encounter_fact_generations WHERE generation_id=%s AND version_id=%s AND parse_run_id=%s AND structure_id=%s',
            (saved.get('generation_id'),version_id,saved['parse_run_id'],candidate['structure_id']))
        if saved.get('generation_id') and not previous:raise ValueError('FACT_MAINTENANCE_SCOPE_INVALID')
        if previous:
            from app.services.patient_record_facts_storage import manifest
            _,resume_digest,_=manifest(conn,version,pinned=json.loads(previous['snapshot_json']))
            if resume_digest!=previous['input_hash']:raise ValueError('FACT_MAINTENANCE_INPUT_CHANGED')
    target = fetch_one(conn, """SELECT * FROM patient_record_structures WHERE version_id=%s
        AND state_json::jsonb->%s->>'request_id'=%s FOR UPDATE""", (version_id, KEY, request_id))
    receipt = request(target)
    if not receipt or receipt['origin'] != origin or (batch_id and receipt.get('batch_id') != batch_id):
        raise ValueError('FACT_MAINTENANCE_SCOPE_INVALID')
    generation = fetch_one(conn, 'SELECT * FROM encounter_fact_generations WHERE generation_id=%s FOR UPDATE',
                           (receipt.get('generation_id'),))
    if generation:
        bound=json.loads(generation.get('state_json') or '{}').get(KEY) or {}
        if (any(generation[k]!=receipt[r] for k,r in (('version_id','version_id'),
                ('parse_run_id','parse_run_id'),('structure_id','target_structure_id')))
                or generation['status'] in ('pending','running','failed') and bound.get('request_id')!=request_id):
            raise ValueError('FACT_MAINTENANCE_SCOPE_INVALID')
    if action == 'cancel':
        if receipt['status'] == 'completed': raise ValueError('FACT_MAINTENANCE_ALREADY_PUBLISHED')
        receipt['status'] = 'cancelled'
        if generation and generation['status'] in ('pending','running','failed'):
            execute(conn, """UPDATE encounter_fact_generations SET status='failed',error_code='FACT_MAINTENANCE_CANCELLED',
                lease_token=NULL,lease_until=0,updated_at=%s WHERE generation_id=%s""", (utc_now_iso(),generation['generation_id']))
    elif action == 'resume':
        version = fetch_one(conn, 'SELECT * FROM encounter_versions WHERE version_id=%s', (version_id,))
        if not verified(conn, version, target, receipt, active=False): raise ValueError('FACT_MAINTENANCE_INPUT_CHANGED')
        if receipt['status'] not in ('failed','cancelled') and not (generation and generation['status']=='failed'): return receipt
        if generation:
            if resume_digest != generation['input_hash']: raise ValueError('FACT_MAINTENANCE_INPUT_CHANGED')
            if generation['status'] != 'failed': raise ValueError('FACT_MAINTENANCE_NOT_RESUMABLE')
            execute(conn, """UPDATE encounter_fact_generations SET status='pending',attempts=0,error_code=NULL,
                lease_token=NULL,updated_at=%s WHERE generation_id=%s""", (utc_now_iso(),generation['generation_id']))
        receipt.update(status='pending' if generation else 'requested', error_code=None)
    else: raise ValueError('FACT_MAINTENANCE_ACTION_INVALID')
    save(conn, target['structure_id'], receipt)
    return receipt
