"""Read-only model-view boundary and saved frozen-input compatibility replay."""
from readonly_probe import *
from app.services import patient_record_medication_tool as med, patient_record_sourceqa_facts as facts
from app.services.source_qa_service import generation_messages, initial_fact_delivery
from app.services.source_qa_contract import validate_frozen
from app.services.source_qa_failure import failure_notice
results = []
for rid in RUNS:
    _, _, state = load_run(rid)
    validate_frozen(state['source_qa_context'])
for rid, label in ((RUNS[0], 'MC02321'), (RUNS[2], 'MC00941')):
    _, ctx, state = load_run(rid)
    frozen = state['source_qa_context']
    projection = med.load_list(ctx)
    rows = med.SourceQAMedications(facts.medication_view(projection, frozen['question'])).navigation
    selected, unknown, excluded = facts.select_medications(rows, frozen['question'])
    audit = dict(selection_policy=facts.SELECTION_POLICY, medication_index=unknown, category_exclusions=excluded,
        medication_coverage=dict(complete=False, index_complete=projection['status']=='complete',
            target_count=len(selected), delivered_count=0, category_complete=False, target_facts_complete=not selected))
    traces = [dict(record_facts_audit=audit)]
    _, amount = generation_messages(frozen, {}, traces, None, True)
    error = None
    try:
        initial_fact_delivery(frozen, {}, traces)
    except ValueError as exc:
        error = str(exc)
    results.append(dict(label=label, enumerated=len(rows), selected=len(selected), unknown=len(unknown), excluded=len(excluded),
        index_only_input_bytes=amount, initial_input_target=int(frozen['max_input_bytes']*.7),
        error=error, failure=failure_notice(error, {'stage':'retrieving'}) if error else None,
        scope='Index-only lower bound: no diagnosis/selected originals/answerability; not full answer or prepared input.'))
write('navigation-after.json', dict(saved_frozen_contexts_valid=4, results=results))
print(json.dumps(results, ensure_ascii=False))
