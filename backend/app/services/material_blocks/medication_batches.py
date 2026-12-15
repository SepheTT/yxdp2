"""Host-owned medication batches inside the existing material report runtime.

No new jobs/model route/receipt authority. Every batch uses the same dispatcher,
RunBudget, cancellation callback and report gate. Only verified reports merge.
"""
from copy import deepcopy
import re
from fastapi import HTTPException

from app.services.material_blocks.assembly import DeliverySet, Preparation
from app.services.material_blocks.run_budget import RunBudget, BudgetExceeded, budget_scope
from app.services.patient_record_output_budget import encoded
from app.services import patient_record_result_contract as gate
from app.services.material_blocks.transaction import validate_report

# Soft output-size target: 24 entries x six dimensions already produces a long
# report. Same-drug groups stay together where possible; large groups subdivide.
# This is a scheduling target, never a maximum medication/batch count.
ENTRY_TARGET = 24
BATCH_INSTRUCTION = ('\n[宿主分批检查] 只为本批交付的entry_id填写台账；other_drugs_navigation仅是其他用药导航，不能引用。'
    '相互作用等维度若需要未交付的其他药原文，必须not_checked并说明所缺材料，不能据此声称无问题。')


def batch_budget(parent):
    # Existing retry/transport/QA limits apply per report batch. All batches share
    # the ORIGINAL encounter wall deadline, so batching cannot reset run time.
    return RunBudget(parent.limits, clock=parent.clock, started=parent.started,
        estimate_policy=parent.estimate_policy, payload_builder=parent.payload_builder)


def enumerate_medications(preparation):
    """Freeze the full ledger before optional background or original reads."""
    rows = []
    try:
        for row, payload in preparation.rows('patient_record_medication_list', {'detail': True}):
            rows.append((row, payload))
            if row.get('classification') == 'drug' and row.get('source_role') in ('order', 'discharge_medication'):
                preparation.delivery.expected[row['entry_id']] = deepcopy(row)
    except BudgetExceeded:
        preparation.delivery.expected_complete = False
    except HTTPException as exc:
        if exc.status_code != 409 or exc.detail != 'PATIENT_RECORD_MEDICATION_SNAPSHOT_UNAVAILABLE':
            raise
        # Preserve the old named-gap behavior; assembly handles this same 409.
        preparation.medication_rows = None
        return
    preparation.medication_rows = rows


def partitions(rows):
    grouped = {}
    for pair in rows:
        row = pair[0]
        if row.get('classification') != 'drug' or row.get('source_role') not in ('order', 'discharge_medication'):
            continue
        from app.services.material_blocks.label_catalog import group_key
        key = group_key(row)
        grouped.setdefault(key, []).append(pair)
    batches, pending = [], []
    for group in grouped.values():
        for offset in range(0, len(group), ENTRY_TARGET):
            chunk = group[offset:offset+ENTRY_TARGET]
            if pending and len(pending) + len(chunk) > ENTRY_TARGET:
                batches.append(pending)
                pending = []
            pending.extend(chunk)
    if pending:
        batches.append(pending)
    return batches


def scoped_materials(shared, medication):
    return [medication if m['block_id'] == 'record.medications' else deepcopy(m) for m in shared]


def merge(results, delivery, materials, budget):
    """Merge already gated objects; never re-mint or broaden source receipts."""
    from app.services.material_blocks.runtime import annotate_report
    final = deepcopy(results[0])
    report = final['output_object']
    for key in ('facts', 'issues', 'ledger', 'gaps'):
        report[key] = []
    report.pop('scope_summary', None)
    report['summary_notes'] = []
    facts, issue_keys, gaps, rows = {}, {}, {}, {}
    warnings, audits, checks = [], [], {}
    for batch_no, result in enumerate(results, 1):
        current = result['output_object']
        mapping = {}
        for original in current['facts']:
            fact = deepcopy(original)
            fid = fact['fact_id']
            # Same shared fact deduplicates only when its checked contents match.
            while fid in facts and facts[fid] != fact:
                fid = f'b{batch_no}_{fid}'
                fact['fact_id'] = fid
            mapping[original['fact_id']] = fid
            facts.setdefault(fid, fact)
        numbering = {}
        for original in current.get('summary_notes', []):
            note = deepcopy(original)
            issue = note.get('issue', note)
            issue['fact_ids'] = [mapping.get(fid, fid) for fid in issue.get('fact_ids', [])]
            if 'unverified_fact_ids' in note:
                note['unverified_fact_ids'] = [mapping.get(fid, fid) for fid in note['unverified_fact_ids']]
            for field in gate.ISSUE_FIELDS:
                if field in issue:
                    issue[field] = re.sub(r'\{fact:([\w-]+)\}',
                        lambda m: '{fact:' + mapping.get(m[1], m[1]) + '}', issue[field])
            if note not in report['summary_notes']:
                report['summary_notes'].append(note)
        for original in current['issues']:
            issue = deepcopy(original)
            issue['fact_ids'] = [mapping.get(fid, fid) for fid in issue['fact_ids']]
            for field in gate.ISSUE_FIELDS:
                issue[field] = re.sub(r'\{fact:([\w-]+)\}',
                    lambda m: '{fact:' + mapping.get(m[1], m[1]) + '}', issue[field])
            old = issue.pop('issue_id')
            key = encoded(issue)
            if key not in issue_keys:
                issue_keys[key] = 'I' + str(len(report['issues'])+1)
                report['issues'].append({**issue, 'issue_id': issue_keys[key]})
            numbering['issue:' + old] = 'issue:' + issue_keys[key]
        for original in current['ledger']:
            row = deepcopy(original)
            for value in [row, *row.get('dimensions', {}).values()]:
                value['verdict'] = numbering.get(value['verdict'], value['verdict'])
                value['reason'] = re.sub(r'\bI[1-9][0-9]*\b', lambda m:
                    numbering.get('issue:'+m[0], 'issue:'+m[0])[6:], value.get('reason', ''))
            # Partitions are disjoint; duplicate ids must not silently overwrite.
            if row['entry_id'] in rows and rows[row['entry_id']] != row:
                row = {**row, 'verdict': 'not_checked', 'reason': '批次台账冲突，需补查'}
                row.pop('dimensions', None)
            rows[row['entry_id']] = row
        for original in current['gaps']:
            value = deepcopy(original)
            value['fact_ids'] = [mapping.get(fid, fid) for fid in value.get('fact_ids', [])]
            gaps.setdefault(encoded(value), value)
        for original in current.get('deterministic_checks', []):
            value = deepcopy(original)
            value['fact_ids'] = [mapping.get(fid, fid) for fid in value['fact_ids']]
            checks.setdefault(encoded(value), value)
        warnings.extend(result['warnings'])
        audits.append(result['audit'])
    report.update(facts=list(facts.values()), ledger=list(rows.values()), gaps=list(gaps.values()), ledger_missing_entries=[])
    report['ledger_status'] = 'partial' if any(gate.ledger_incomplete(r) for r in rows.values()) else 'complete'
    report['unreferenced_issue_count'] = sum(i['prose_check'] == 'unreferenced_mentions' for i in report['issues'])
    statuses = {i['basis_status'] for i in report['issues']}
    report['basis_status'] = 'unverified' if 'unverified' in statuses or len(statuses) > 1 else next(iter(statuses), 'not_found')
    report['record_evidence_status'] = 'partial' if any(r['output_object']['record_evidence_status'] == 'partial' for r in results) else 'verified' if facts else 'not_found'
    # Preserve per-batch coverage instead of the first batch's presentation.
    for key in ('label_coverage_summary', 'medication_kb_delivery', 'supplement_conflicts'):
        report.pop(key, None)
    if any(r['output_object'].get('label_coverage_summary', {}).get('status') == 'checked' for r in results):
        summaries = [r['output_object'].get('label_coverage_summary', {}) for r in results]
        report['label_coverage_summary'] = dict(status='checked', expected_complete=delivery.expected_complete,
            count_unit='medication_entry', advisory_only=True,
            product_selections=[p for s in summaries for p in s.get('product_selections', [])],
            reason_counts={code:sum(s.get('reason_counts', {}).get(code, 0) for s in summaries)
                           for code in {c for s in summaries for c in s.get('reason_counts', {})}},
            **{k:sum(s.get(k, 0) for s in summaries) for k in ('drug_total', 'matched_label', 'dosage_delivered',
                'no_label', 'budget_not_delivered', 'lookup_unknown', 'dosage_partial')})
    if any('medication_kb_delivery' in r['output_object'] for r in results):
        report['medication_kb_delivery'] = {key:list({encoded(p):p for r in results
            for p in r['output_object'].get('medication_kb_delivery', {}).get(key, [])}.values()) for key in ('delivered', 'omitted')}
    conflicts = {encoded(c):c for r in results for c in r['output_object'].get('supplement_conflicts', [])}
    if conflicts:
        report['supplement_conflicts'] = list(conflicts.values())
    report['removed_issue_count'] = sum(r['audit'].get('removed_issue_count', 0) for r in results)
    report['removed_fact_count'] = sum(r['audit'].get('removed_fact_count', 0) for r in results)
    report['medication_batches'] = dict(count=len(results), reports=[dict(batch_id=n, analysis_completion=r['output_object'].get('analysis_completion'),
        entry_ids=[e['entry_id'] for e in r['output_object']['ledger']], material_coverage=r['output_object'].get('material_coverage'),
        medication_kb_delivery=r['output_object'].get('medication_kb_delivery'), label_coverage_summary=r['output_object'].get('label_coverage_summary'))
        for n, r in enumerate(results, 1)])
    final.update(status='success', error=None, warnings=list(dict.fromkeys(warnings)))
    final['audit'] = dict(step='patient_record_result_contract', status='success', rejections=[], warnings=final['warnings'],
        batch_audits=audits, facts=report['facts'], issues=report['issues'], basis_status=report['basis_status'],
        clinical_review_status=report['clinical_review_status'], unreferenced_issue_count=report['unreferenced_issue_count'])
    incomplete = any(r['output_object'].get('analysis_completion') != 'completed' for r in results)
    final = annotate_report(final, delivery, materials, budget, bounded=incomplete)
    # Parent preparation may have deferred every medication original. Only the
    # gated child deliveries describe which calculations actually reached a model.
    final['output_object']['deterministic_checks'] = list(checks.values())
    return final


def run_batches(*, materials, preparation, budget, steps, report_prompt, report_format,
                per_medication, inputs, plan, agent_args):
    from app.services.material_blocks import medication_lookup, supplements
    from app.services.material_blocks.registry import BLOCKS
    from app.services.material_blocks.runtime import run_record_agent, select_materials, select_medication_materials, no_judgement, annotate_report, REPORT_INSTRUCTION
    report_prompt += BATCH_INSTRUCTION
    queue = [(pairs, None) for pairs in partitions(preparation.medication_rows)]
    union = preparation.delivery
    results, snapshots = [], []
    if preparation.budget is not budget:
        snapshots.append(preparation.budget.snapshot())
    steps.append(dict(step='material_batch_plan', entry_count=len(union.expected), initial_batches=len(queue),
        entry_target=ENTRY_TARGET, concurrency=1,
        budget_scope='existing_limits_per_batch; shared_encounter_wall_deadline'))
    while queue:
        pairs, candidates = queue.pop(0)
        child = batch_budget(budget)
        delivered = DeliverySet(agent_args['context'])
        delivered.expected = {row['entry_id']: deepcopy(row) for row, _ in pairs}
        delivered.expected_complete = union.expected_complete
        delivered.scope_universe = union.expected
        delivered.ledger_mode = 'medication_entries'
        prep = Preparation(agent_args['tool_set'].dispatch, child, delivered, plan.get('profiles'),
                           set(agent_args['tool_set'].executors), agent_args['cancelled'])
        prep.medication_rows = pairs
        prep.original_cache = preparation.original_cache
        prep.projection_cache = preparation.projection_cache
        with budget_scope(child):
            medication = BLOCKS['record.medications'].executor(prep, BLOCKS['record.medications'], {}, BLOCKS['record.medications'].max_chars)
            batch = scoped_materials(materials, medication)
            names = {(i.get('name') or i.get('name_raw'), i.get('route') or i.get('route_raw'))
                     for i in union.expected.values() if i['entry_id'] not in delivered.expected}
            medication['other_drugs_navigation'] = [dict(name=name, route=route) for name,route in sorted(names, key=encoded)]
            # Full-encounter same-drug spans were computed before partitioning.
            # Carry those exact host calculations through same-drug splits.
            global_medications = next(m for m in materials if m['block_id']=='record.medications')
            global_items = {i['entry_id']:i for i in global_medications['items']}
            computed = []
            for item in medication['items']:
                if global_items.get(item['entry_id'], {}).get('computed'):
                    item['computed'] = deepcopy(global_items[item['entry_id']]['computed'])
                    computed.extend(item['computed'].values())
            if computed:
                medication['computed_note'] = global_medications['computed_note']
            from app.services.material_blocks.consistency import prepare_checks
            prepare_checks(batch, plan, agent_args['version_meta'], encounter_medications=global_medications)
            for item in medication['items']:
                if item.get('scope_screen'):
                    delivered.expected[item['entry_id']]['scope_screen'] = deepcopy(item['scope_screen'])
            # Check the actual medicine packet before the old fitter can shed
            # evidence. Oversized groups split, never fail the whole encounter.
            control = dict(instruction=REPORT_INSTRUCTION)
            reserve = (child.estimate_tokens(child.payload([], [], {'response_format': report_format}))
                       - child.estimate_tokens(child.payload([], [])) if report_format else 0)
            if per_medication:
                if candidates is None:
                    if agent_args['conn'] is not None or 'search_skill_kb' in agent_args['tool_set'].executors:
                        from app.services.material_blocks.label_sections import LabelReader
                        reader = LabelReader(agent_args['conn'], agent_args['run_id'], agent_args['context']['user_id'],
                            agent_args['registry'], checkpoint=child.remaining) if agent_args['conn'] is not None and agent_args['registry'] is not None else None
                        candidates = medication_lookup.lookup(batch, agent_args['tool_set'], child, agent_args['cancelled'], label_reader=reader)
                    else:
                        candidates = [dict(tool='search_skill_kb', entry_ids=[r['entry_id']], elapsed_seconds=0,
                            payload=dict(ok=False, error_code='lookup_unavailable', results=[])) for r,_ in pairs]
                selected, _, _ = select_medication_materials(batch, candidates, report_prompt, agent_args['user_input'], [], child,
                    control=control, response_format=report_format, reserve_tokens=reserve)
            else:
                selected = select_materials(batch, report_prompt, agent_args['user_input'], [], child,
                    extra=[dict(role='user', content=encoded(control))], reserve_tokens=reserve)
            lost = any(i.get('record_refs') and not next((s for m in selected if m['block_id']=='record.medications'
                for s in m['items'] if s['entry_id']==i['entry_id']), {}).get('record_refs') for i in medication['items'])
            if lost and len(pairs) > 1:
                middle = len(pairs)//2
                def subset(rows):
                    ids = {r['entry_id'] for r,_ in rows}
                    return [{**p, 'entry_ids':[i for i in p['entry_ids'] if i in ids]} for p in candidates
                            if ids.intersection(p['entry_ids'])] if candidates is not None else None
                queue[0:0] = [(pairs[:middle], subset(pairs[:middle])), (pairs[middle:], subset(pairs[middle:]))]
                snapshots.append(child.snapshot())
                steps.append(dict(step='material_batch_split', entry_count=len(pairs), reason='medication_evidence_input_budget'))
                continue
            # The child uses the unchanged lookup/report loop and exact receipts.
            # No source from another batch is admitted to its evidence gate.
            if lost:
                child.reason = 'input_cap'
                result = validate_report(agent_args['conn'], agent_args['run_id'], no_judgement(agent_args['context'], delivered),
                    agent_args['registry'], model_delivery=delivered, local_review=per_medication)
                result = annotate_report(result, delivered, batch, child, bounded=True)
                child_steps = []
            else:
                result, child_steps = run_record_agent(**{**agent_args, 'prompt': agent_args['prompt'] +
                    BATCH_INSTRUCTION},
                    _prepared=(batch, delivered, child, computed, candidates),
                    _draft_round_offset=sum(s['outer_attempts'] for s in snapshots))
        batch_id = len(results)+1
        for step in child_steps:
            step['batch_id'] = batch_id
        steps.extend(child_steps)
        snapshots.append(child.snapshot())
        # Shape/transport failure is local; frozen identity/ACL failures remain
        # authoritative and must never be converted to a missing-medication row.
        if result['status'] == 'failed':
            reasons = [r['reason'] for r in result['audit']['rejections']]
            if any('mismatch' in r or 'SCOPE' in r or 'CHANGED' in r or 'FORBIDDEN' in r for r in reasons):
                return result, steps
            result = validate_report(agent_args['conn'], agent_args['run_id'], no_judgement(agent_args['context'], delivered),
                agent_args['registry'], medication_deliveries=delivered.medications, model_delivery=delivered, local_review=per_medication)
            result = annotate_report(result, delivered, batch, child, bounded=True)
            if result['status'] == 'failed':
                return result, steps  # Even the omission report must pass frozen identity/ACL.
        reason = 'cancelled' if result['status'] == 'cancelled' or agent_args['cancelled']() else child.reason
        if result['output_object'].get('analysis_completion') == 'not_completed':
            reason = reason or 'batch_no_valid_judgement'
            for row in result['output_object']['ledger']:
                if row['verdict'] == 'not_checked':
                    row['reason'] = '未检查：批次未完成；' + reason
            result['output_object']['gaps'].append(dict(code='coverage_incomplete', fact_ids=[], batch_id=batch_id,
                entry_ids=[row['entry_id'] for row,_ in pairs], detail='批次未完成：' + reason))
        results.append(result)
        # Only actual model deliveries enter the final coverage union.
        union.medications.extend(delivered.medications)
        union.facts.update(delivered.facts)
        for ref, ranges in delivered.ranges.items():
            union.ranges.setdefault(ref, []).extend(ranges)
        union.kb_content.update(delivered.kb_content)
        union.supplement_receipts.update(delivered.supplement_receipts)
    final = merge(results, union, materials, budget)
    if agent_args['cancelled']():
        final['status'] = 'cancelled'
    # Aggregate actual accounting; child snapshots retain the exact per-batch
    # admission limits and reasons. No invented global attempt ceiling.
    snapshot = budget.snapshot()
    for key in ('attempts', 'outer_attempts', 'qa_attempts', 'input_tokens', 'prefetch_responses',
                'supplement_rounds', 'supplement_calls', 'qa_calls', 'kb_queries', 'host_kb_queries'):
        snapshot[key] += sum(s[key] for s in snapshots)
    steps.append(dict(step='material_run_budget', **snapshot, batch_count=len(results), accounting_scope='encounter_sum; admission_per_batch'))
    if supplements.frozen_inputs(agent_args['conn'], agent_args['run_id']):
        final[supplements.PRIVATE_KEY] = supplements.private_area(union, agent_args['conn'], agent_args['run_id'])
    return final, steps
