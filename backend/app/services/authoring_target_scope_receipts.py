"""Draft-owned target preparation; published versions retain only immutable locators."""
from copy import deepcopy
import json
import logging
from pydantic import BaseModel

from app.services.check_items_contract import digest, ItemIdentityError
from app.services import packet_target_selection as ledger


class ClassificationOutput(BaseModel):
    model_config = {'extra':'forbid'}
    items: list[dict]


def scope_snapshot(enumeration, source_rows, checks, declaration):
    return dict(objects=deepcopy(enumeration['objects']),object_ids=list(enumeration['objects']),
        check_ids=[c['check_id'] for c in checks],identity=deepcopy(enumeration['identity']),
        target_source_rows=deepcopy(source_rows),packet_v2=dict(fact_preparation=dict(classifications=[declaration])))


def compiled_scope(checkpoint, capabilities, confirmation, proposal, materials, reference_scopes):
    from app.services.authoring_runtime_bridge import compile_bridge
    compiled = compile_bridge(checkpoint,confirmation,capabilities,name='检查范围样例',
        target_suggestion=proposal,material_items=materials,reference_scopes=reference_scopes)
    spec = compiled['candidate']['skill_spec']
    declared = [d for d in spec['material_plan']['fact_preparation'].get('classifications') or [] if d.get('purpose')=='target']
    if len(declared)!=1:
        raise ItemIdentityError('target_class_authority_required')
    return declared[0],spec['output_schema']['result_contract']


def prepare(conn, row, checkpoint, capabilities, confirmation, proposal, materials, reference_scopes,
        enumeration, *, user_id, llm_client=None):
    from app.services import authoring_target_classification_sources as source_owner
    from app.services.packet_classification_sources import (
        TARGET_LABEL_MATCHING_KEY, TARGET_LABEL_MATCHING_POLICY, matching_policy,
    )
    from app.services import packet_classification_preparation as classes
    from app.services.packet_v2_contract import freeze_route, freeze_tokenizer, extract_profile
    from app.services.authoring_assist_service import _call
    from app.services.authoring_reference_scope import token_upper_counter
    from app.services.patient_record_identity import _authorize_transmission
    from app.services.patient_record_processing import processing_policy
    from app.services.material_blocks.run_budget import ACTIVE, BudgetExceeded, RunBudget, budget_scope
    declaration,contract = compiled_scope(checkpoint,capabilities,confirmation,proposal,materials,reference_scopes)
    snapshot = scope_snapshot(enumeration,contract['source_rows'],contract['checks'],declaration)
    rows = [member for obj in snapshot['objects'].values() for member in obj['members']]
    matching = {TARGET_LABEL_MATCHING_KEY: TARGET_LABEL_MATCHING_POLICY,
                'classification_request_contract': classes.NAME_INFERENCE_CONTRACT}
    with matching_policy(matching):
        identities = source_owner.read(conn,user_id,rows,declaration,
            target_label_matching_policy=matching[TARGET_LABEL_MATCHING_KEY])
    sources = {window['source_id']:ledger.stable_window_key(window) for identity in identities for window in identity['sources']}
    key = digest(dict(form_draft_id=str(row['form_draft_id']),actor=str(user_id),
        **matching,
        candidate_manifest_hash=ledger.candidate_manifest(snapshot),declaration_hash=digest(declaration),source_manifest_hash=digest(dict(windows=sources,authorities={i['identity_id']:i['source_authority_hash'] for i in identities if 'source_authority_hash' in i}))))
    state = (row.get('generation_json') or {}).get('runtime_bridge') or {}
    existing = (state.get('target_scope_receipts') or {}).get(key)
    if existing is not None:
        ledger.validate_receipt(snapshot,existing['receipt'])
        return existing
    route = freeze_route(conn,capabilities['packet_runtime'])
    frozen = dict(runtime_config=deepcopy(capabilities['packet_runtime']),capacity_contract=route['capacity_contract'],
        **matching, skill_version_id=str(row['form_draft_id']), content_hash=digest(declaration))
    frozen['tokenizer_artifact']=freeze_tokenizer({},frozen['runtime_config'])
    frozen['extract_profile']=extract_profile(frozen)
    capacity = frozen['extract_profile']['capacity_contract']
    upper = token_upper_counter(frozen['tokenizer_artifact'])

    def admit(resolved, payload):
        _authorize_transmission(processing_policy(conn), 'model', resolved.api_base)
        limits = resolved.model_capacity or {}
        input_upper = upper(payload)
        output_reserve = int(payload['max_tokens'])
        input_limit = min(capacity['input_budget'], int(limits.get('effective_input_tokens') or capacity['input_budget']))
        window = capacity['input_budget'] + capacity['output_reserve_tokens']
        if (input_upper > input_limit or input_upper + output_reserve > window
                or output_reserve > int(limits.get('output_tokens') or window)):
            raise ValueError('target_scope_sample_capacity_blocked')

    def submit(segment, budget):
        try:
            budget.remaining()
            if budget.reason:
                budget.stop(budget.reason)
        except BudgetExceeded:
            return classes.failed(segment, 'classification_preview_budget_exhausted')
        instruction = segment['request']['messages'][0]['content'].replace('。不调用工具。','。')
        output,error = _call(conn,ClassificationOutput,dict(instruction=instruction,
            request=json.loads(segment['request']['messages'][1]['content']),response_json_schema=ClassificationOutput.model_json_schema()),
            user_id=user_id,purpose='target_scope_classification',llm_client=llm_client,format_attempts=1,max_attempts=1,
            request_admission=admit)
        if isinstance(error, BudgetExceeded):
            return classes.failed(segment, 'classification_preview_budget_exhausted')
        response = (dict(finish_reason='stop',tool_calls=[],content=json.dumps(output.model_dump() if hasattr(output,'model_dump') else output,ensure_ascii=False))
            if error is None else None)
        checked = classes.process(segment, response)
        if checked['code'] or checked['rejected']:
            # Only fixed ledger issue codes are logged. No patient content,
            # identity values or model-supplied quotes cross this boundary.
            codes = {item['code'] for item in checked['rejected']}
            if checked['code']:
                codes.add(checked['code'])
            logging.getLogger(__name__).warning(
                'target_scope_sample_binding_rejected reasons=%s rejected_count=%d',
                sorted(codes),len(checked['rejected']))
        return checked

    # The preview and its one correction share transport attempts, input and wall time.
    plan = classes.plan(frozen,identities,[declaration],run_id=key)
    with budget_scope(ACTIVE.get() or RunBudget()) as budget:
        result = classes.finalize(plan,[submit(segment,budget) for segment in plan['segments']])
        missing = [list(classes.pair(c)) for c in result['cells'] if c['gap_codes'] == ['classification_cell_missing']]
        if missing and not budget.reason:
            repair = classes.repair_plan(frozen, plan, result, pending_cells=missing)
            correction = classes.finalize(repair,[submit(segment,budget) for segment in repair['segments']])
            result = classes.merge_results([result,correction])
    receipt = ledger.build_receipt(snapshot,declaration,result)
    value = dict(scope_key=key,form_draft_id=str(row['form_draft_id']),actor=str(user_id),
        source_version_id=enumeration['identity']['version_id'],receipt=receipt,receipt_hash=receipt['receipt_hash'],
        **{TARGET_LABEL_MATCHING_KEY: TARGET_LABEL_MATCHING_POLICY})
    value['hash']=digest(value)
    return value


def validate(conn, value, enumeration, declaration, contract, *, user_id):
    from app.services import authoring_target_classification_sources as source_owner
    if value.get('hash')!=digest({k:v for k,v in value.items() if k!='hash'}):
        raise ItemIdentityError('target_scope_receipt_invalid')
    snapshot = scope_snapshot(enumeration,contract['source_rows'],contract['checks'],declaration)
    ledger.validate_receipt(snapshot,value['receipt'])
    with ledger.matching_policy(value['receipt']):
        identities = source_owner.read(conn,user_id,[m for o in snapshot['objects'].values() for m in o['members']],declaration)
    actual = {ledger.stable_window_key(w) for i in identities for w in i['sources']}
    authorities={i['identity_id']:i['source_authority_hash'] for i in identities if 'source_authority_hash' in i}
    if actual!=set(value['receipt']['source_keys'].values()) or authorities!=value['receipt']['source_authorities']:
        raise ItemIdentityError('target_scope_source_changed')
    return value


def load_generation_receipt(conn, version, context, snapshot):
    """A version marker is checked against its exact applied immutable generation."""
    from app.core.database import fetch_one, loads_json
    from app.services.skill_reference_scope_service import meta, _exact_bridge_generation
    source = meta(version).get('form_source') or {}
    marker = source.get('runtime_bridge') or {}
    references = marker.get('target_scope_receipts') or []
    if not references:
        return None
    row = fetch_one(conn,'SELECT form_draft_id,owner_user_id,generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',
        (source.get('form_draft_id'),))
    if not row:
        raise ItemIdentityError('target_scope_generation_missing')
    row=dict(row,generation_json=loads_json(row['generation_json'],{}))
    generation = _exact_bridge_generation(row,source)
    applied = generation.get('apply_result') or {}
    if (applied.get('skill_id'),applied.get('version_id'))!=(version['skill_id'],version['skill_version_id']):
        raise ItemIdentityError('target_scope_generation_version_changed')
    saved = generation.get('target_scope_receipts') or {}
    for ref in references:
        value = saved.get(ref['scope_key'])
        if (value is None or value.get('hash')!=digest({k:v for k,v in value.items() if k!='hash'})
                or value.get('form_draft_id')!=str(source.get('workspace_root_id') or row['form_draft_id'])
                or value.get('actor')!=str(row['owner_user_id']) or value.get('scope_key')!=ref['scope_key']
                or value.get('hash')!=ref['hash'] or value.get('receipt_hash')!=ref['receipt_hash']
                or value.get('receipt_hash')!=value.get('receipt',{}).get('receipt_hash')):
            raise ItemIdentityError('target_scope_generation_receipt_changed')
        if value['source_version_id']==context['version_id']:
            ledger.validate_receipt(snapshot,value['receipt'])
            return value['receipt']
    return None
