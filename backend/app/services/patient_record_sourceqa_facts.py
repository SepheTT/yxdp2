"""Question-selected facts via the check reader; only delivered originals bind them."""
from copy import deepcopy
from dataclasses import replace
import json
import re
import uuid
import time
from app.services.patient_record_runtime_source import record_metric

from app.services.material_blocks.assembly import DeliverySet, Preparation, assemble
from app.services.material_blocks.registry import BLOCKS
from app.services.material_blocks.run_budget import RunBudget
from app.services.material_blocks.consistency import prepare_order_durations
from app.services import patient_record_sourceqa_index as index
from app.services.material_blocks.scope import screen, scope_classes as asset_scope_classes

NOTICE = ('整理字段是候选，事实仍须核对并引用旁附已交付原文；只回答本次病历记载，不判断用药合理性。'
          '用药时长/间隔照抄平台计算的display并引用其全部来源，禁止自行算术或四舍五入；'
          '医嘱起止不证明实际执行或连续给药。缺事实或缺字段须说明缺口，不代表无疾病或无用药。')


CLASS_NOTICE = ('问题指向药类时，先覆盖scope_screen=in_scope的每个条目，并逐条判断undetermined条目，引用对应药名事实；'
                '未收录类别不代表不是该类药。platform_calculations只适用于相同entry_id，缺起止/执行时间保留缺口。'
                '只有medication_coverage.complete=true且逐条引用药名事实并排除所有条目后，才允许作未记载/未使用该类药的否定陈述；'
                '否则只能说明本次已读清单尚不能确认，不能声称病历未记载。')



SELECTION_POLICY = 'question_selected_facts/v1'
INDEX_NOTICE = ('平台已按问题类别筛选完整事实。medication_index只供导航，不能引用或据此计算时长。'
    '先逐条判断索引药名是否属于所问类别；需引用或核对的条目使用kind=lookup，query严格写成entry_id:编号1,编号2，'
    '一次最多32个编号（重复也计数），只能从本次展示的medication_index选择；索引本身不可引用。'
    '预算不足时须说明未读条目，不能称已全部核对。平台复用patient_record_medication_list与patient_record_read_original读取完整事实、原文及display。'
    '不得把同组溶媒当作抗菌药。只总结已核对条目，不把所见条目概括为住院完整清单。'
    '只有medication_coverage.category_complete=true，或index_complete=true且索引每条均已取原文并逐条引用排除后，'
    '才可陈述未使用/未记载某类药；投影partial、索引未读或未逐条排除时禁止否定。')



def scope_classes(question):
    classes = asset_scope_classes(question)
    return [c for c in classes if not (c.startswith('literal:') and
        re.fullmatch(r'(?:这次|住院|用了|用过|哪些|什么|所有|全部|的|有|药|物|类)+', c[8:]))]

def select_medications(rows, question, entry_ids=None):
    """Class membership uses existing assets; clinical uncertainty never drops a name."""
    if not scope_classes(question) and entry_ids is None:
        return rows, [], []
    selected, unknown, excluded = [], [], []
    for row in rows:
        scope = screen(row.get('name') or row.get('name_raw'), question)
        from app.services.patient_record_medication_tool import medication_navigation
        nav = medication_navigation(row)
        if scope['status'] == 'undetermined':
            unknown.append(nav)
        elif scope['status'] == 'outside_scope':
            excluded.append(dict(entry_id=row['entry_id'], name=nav['name'],
                drug_classes=scope['drug_classes'], class_sources=scope['class_sources']))
        if (entry_ids is not None and row['entry_id'] in entry_ids or
                entry_ids is None and scope['status'] == 'in_scope'):
            selected.append(row)
    return selected, unknown, excluded


def lookup_entry_ids(query):
    # Existing navigation IDs inside the existing lookup query, no new wire schema.
    return set(re.findall(r'(?<![a-zA-Z0-9])(?:m_)?([a-f0-9]{24})(?![a-zA-Z0-9])', query))


def navigation_from_traces(traces):
    # The initial enumeration is authoritative, including budget-deferred targets.
    return next((t['record_facts_audit'] for t in traces
        if t.get('record_facts_audit', {}).get('selection_policy') == SELECTION_POLICY), None)


def fact_name_filter(rows, question, category):
    """Exact named tests/diagnoses only; unsupported category taxonomies stay broad."""
    if category not in ('lab_result', 'diagnosis'):
        return rows
    names = {str((r.get('fields') or {}).get('name') or '') for r in rows}
    mentioned = {n for n in names if len(n) >= 2 and n.casefold() in question.casefold()}
    if not mentioned:
        return rows
    return [r for r in rows if (r.get('fields') or {}).get('name') in mentioned]

def medication_view(result, question):
    """QA retains uncertain orders without promoting their clinical status."""
    rows = [*result.get('items', []), *[i for i in result.get('unresolved_items', [])
            if i.get('source_role') in ('order', 'discharge_medication')]]
    rows.sort(key=lambda i: medication_priority(i, question))
    return {**result, 'items': rows}


def medication_priority(row, question):
    return {'in_scope': 0, 'undetermined': 1, 'outside_scope': 2}.get(
        screen(row.get('name') or row.get('name_raw'), question)['status'], 1)


def requested_blocks(question):
    # Dimension navigation; class navigation reuses the existing scope assets.
    patterns = [('medications', r'药|医嘱|给药|疗程|用了|用过|停用|时长|多久|间隔'), ('diagnoses', r'诊断|疾病|病因'),
                ('basics', r'过敏|基本信息|年龄|性别|体重'), ('procedures', r'手术|操作|切皮'),
                ('key_labs', r'检验|化验|血常规|生化|指标|肌酐|尿素|肾功能|肝功能|CRP|血红蛋白|白细胞'), ('exams', r'检查|影像|CT|MRI|超声'),
                ('vitals', r'生命体征|体温|血压|心率|血氧'), ('billing', r'费用|收费')]
    return [kind for kind, pattern in patterns if re.search(pattern, question, re.I)]


def prepare(conn, frozen, version, run, budget, check, *, entry_ids=None):
    started = time.monotonic()
    progress = dict(stage='start', responses=0, prepared_chars=0, original_pages=0, original_chars=0)
    try:
        return _prepare(conn, frozen, version, run, budget, check, entry_ids=entry_ids, progress=progress)
    except BaseException as exc:
        progress['failure'] = type(exc).__name__
        # Budget/error codes only; never persist arbitrary exception text.
        code = str(getattr(exc, 'detail', None) or exc)
        progress['reason'] = code if re.fullmatch(r'(?:PATIENT_RECORD|SNAPSHOT|source_qa|medication)_[A-Za-z0-9_]+', code) else None
        raise
    finally:
        prefetch = progress.pop('budget', None)
        if prefetch is not None:
            progress.update(responses=prefetch.responses, prepared_chars=prefetch.prepared_chars,
                reason=prefetch.reason or progress.get('reason'),
                prefetch_seconds=prefetch.clock()-prefetch.prefetch_started,
                prefetch_time_exceeded=prefetch.clock()-prefetch.prefetch_started >= prefetch.limits['max_prefetch_seconds'])
        record_metric('preparation', time.monotonic()-started, **progress)


def _prepare(conn, frozen, version, run, budget, check, *, entry_ids=None, progress):
    context = {**frozen['patient_record_context'], 'general_run_id': frozen['patient_record_context'].get('general_run_id')}
    kinds = ['medications'] if entry_ids is not None else requested_blocks(frozen['question'])
    audit = dict(requested_dimensions=kinds, generation_id=context.get('generation_id'), facts=0,
                 computed=0, original_chars=0, delivered_dimensions={}, gaps=[])
    if not kinds:
        return [], audit
    if not context.get('generation_id'):
        if context.get('facts_availability',{}).get('notice'):
            audit['gaps'].append(context['facts_availability']['notice'])
            audit['facts_availability']=context['facts_availability']
        audit['gaps'].append('无已发布事实代次，退回原文读取；不能把事实缺失解释为无用药或无疾病。')
        return [], audit
    from app.services import patient_record_slim_tools as slim, patient_record_qa_evidence as evidence
    from app.services.patient_record_medication_tool import SourceQAMedications, material_list, MedicationInput, medication_navigation
    from app.services.patient_record_qa_contract import ToolInput
    medication_index, exclusions, enumerated_ids, target_ids = {}, {}, set(), set()
    enumeration_finished = False
    medication_projection = None
    def dispatch_body(name, params):
        nonlocal medication_projection
        progress['stage'] = ('details' if params.get('detail') else 'navigation') if name == 'patient_record_medication_list' else name
        check()
        call_id = str(uuid.uuid4())
        if name == 'patient_record_medication_list':
            if medication_projection is None:
                started = time.monotonic()
                try:
                    projection = material_list(context)
                finally:
                    record_metric('medication_projection', time.monotonic()-started)
                medication_projection = SourceQAMedications(medication_view(projection, frozen['question']))
                audit['medication_projection_status'] = projection.get('status')
            result = medication_projection.page(MedicationInput(**params), navigation_only=not params.get('detail'))
        else:
            args = ToolInput(tool=name, binding_revision=context.get('revision', 1), **params)
            result = slim.EXECUTORS[name](conn, context, version, run, args, call_id)
            # Same host envelope as the tool catalog: compact sources rely on it.
            result = {**result, 'tool': name, 'qa_run_id': context['qa_run_id'], 'tool_call_id': call_id,
                      **{k: context.get(k) for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')}}
        if name == 'patient_record_read_original':
            progress['original_pages'] += 1
            progress['original_chars'] += sum(len(i.get('text', '')) for i in result.get('items', []))
        evidence.mark_returned(conn, context, call_id, result)
        # Source receipt inserts hold a foreign-key lock on this QA run. Release
        # it before the next cancellation checkpoint uses its own FOR UPDATE
        # connection, as the existing tool transport does after each delivery.
        conn.commit()
        return result
    def dispatch(name, params):
        started = time.monotonic()
        phase = ('details' if params.get('detail') else 'navigation') if name == 'patient_record_medication_list' else name
        try:
            return dispatch_body(name, params)
        finally:
            record_metric('prepare_' + phase, time.monotonic()-started)
    delivery = DeliverySet(context)
    delivery.facts_first = True
    preparation = Preparation(dispatch, RunBudget(), delivery)
    progress['budget'] = preparation.budget
    named = None
    materials = []
    if 'medications' in kinds:
        # Every navigation, selected detail and original page uses this same budget.
        all_pairs = list(preparation.rows('patient_record_medication_list', {}))
        rows = [row for row, _ in all_pairs]
        if entry_ids is None:
            from app.services.patient_record_sourceqa_names import named_selection
            named = named_selection(rows, frozen['question'], candidates=medication_projection.name_candidates())
            if named:
                audit['medication_selection'] = named
        selected, unknown, excluded = select_medications(rows, frozen['question'], entry_ids)
        if named and named['selected_ids']:
            selected = [r for r in rows if r['entry_id'] in named['selected_ids']]
            unknown, excluded = [], []
        elif named:
            audit['gaps'].append(dict(code='named_medication_not_matched',
                detail='导航未匹配请求药名，继续原文回退；不能据此认定未使用。'))

        selected_ids = {r['entry_id'] for r in selected}
        medication_projection.select(selected_ids if entry_ids is None else entry_ids)
        preparation.medication_rows = list(preparation.rows('patient_record_medication_list', {'detail': True})) if selected_ids else []
        medication_index.update((r['entry_id'], r) for r in unknown)
        exclusions.update((r['entry_id'], r) for r in excluded)
        enumerated_ids.update(r['entry_id'] for r in rows)
        target_ids.update(r['entry_id'] for r in rows if medication_priority(r, frozen['question']) == 0)
        enumeration_finished = bool(all_pairs) and not all_pairs[-1][1].get('has_more')
    for kind in kinds:
        block = BLOCKS.get('record.'+kind) or replace(BLOCKS['record.diagnoses'], id='record.'+kind)
        params = {'names': []} if kind == 'basics' else {}
        if kind in ('diagnoses', 'key_labs'):
            from app.services.material_blocks.assembly import CATEGORY
            candidates = [r for r, _ in preparation.rows('patient_record_list_records',
                {'category':CATEGORY[kind], 'detail':True})]
            selected = fact_name_filter(candidates, frozen['question'], CATEGORY[kind])
            if len(selected) < len(candidates):
                params['names'] = list(dict.fromkeys((r.get('fields') or {})['name'] for r in selected))
                audit.setdefault('name_filters', {})[kind] = params['names']
        if kind == 'key_labs' and '异常' in frozen['question']:
            params['abnormal_only'] = True
        material = assemble(preparation, block, params, 100000)
        audit['gaps'].extend(material.get('gaps', []))
        if kind == 'medications':
            material['items'].sort(key=lambda row: medication_priority(row, frozen['question']))
        materials.append(material)
    # Translate the existing check reader's exact physical windows to the shared
    # QA source identity. Never use a fact's stored excerpt as delivered evidence.
    pages = {}
    def units_for(original):
        source = original['source']; page = source['page_no']
        if page not in pages:
            started = time.monotonic()
            try:
                pages[page] = index.page_units(conn, context, version, run, page)
            finally:
                record_metric('page_units', time.monotonic()-started)
        if source.get('physical_spans'):
            # A read-time fragment ID is not a stored unit. Reuse the existing
            # literal physical-window mapper for each delivered intersection.
            matches = []; cursor = source['start']
            for span in source['physical_spans']:
                a, b = max(source['start'],span['chunk_start']), min(source['end'],span['chunk_end'])
                if a >= b: continue
                gap = original['text'][cursor-source['start']:a-source['start']]
                if gap not in ('', '\n'):
                    raise ValueError('PATIENT_RECORD_FACT_ORIGINAL_NOT_MAPPED')
                physical = {k:v for k,v in source.items() if k != 'physical_spans'}
                physical.update(unit_id=span['unit_id'],representation=span['representation'],
                    start=span['start']+a-span['chunk_start'],end=span['start']+b-span['chunk_start'])
                matches.extend(units_for(dict(text=original['text'][a-source['start']:b-source['start']],source=physical)))
                cursor = b
            if original['text'][cursor-source['start']:] not in ('', '\n'):
                raise ValueError('PATIENT_RECORD_FACT_ORIGINAL_NOT_MAPPED')
            return matches
        matches = []
        for parent in pages[page]:
            for span in parent.get('locators') or parent.get('physical_spans', []):
                if span['unit_id'] != source['unit_id']:
                    continue
                lo, hi = ('unit_start', 'unit_end') if parent.get('locators') else ('start', 'end')
                if not parent.get('locators') and span.get('representation') != source['representation']:
                    continue
                a, b = max(source['start'], span[lo]), min(source['end'], span[hi])
                if a < b:
                    start = span['chunk_start'] + a-span[lo]
                    part = index.bounded_unit(parent, start, start+b-a)
                    if part['evidence_text'] != original['text'][a-source['start']:b-source['start']]:
                        raise ValueError('PATIENT_RECORD_FACT_ORIGINAL_CHANGED')
                    matches.append(part)
        if sum(len(u['evidence_text']) for u in matches) != len(original['text']):
            raise ValueError('PATIENT_RECORD_FACT_ORIGINAL_NOT_MAPPED')
        return matches
    progress['stage'] = 'mapping'
    units, kept, refs = {}, [], {}
    budget.begin()
    for material in materials:
        selected = {**material, 'items': [], 'originals': []}
        lookup = {(o['source']['source_ref'], o['source']['start'], o['source']['end']): o
                  for o in material['originals']}
        for item in material['items']:
            check()
            originals, mapped = [], {}
            for ref in item.get('record_refs', []):
                span = ref['subrange']; key = (ref['source_ref'], span['start'], span['end'])
                original = lookup.get(key)
                if original is None:
                    continue
                originals.append(original)
                mapped[key] = units_for(original)
            if not mapped:
                audit['gaps'].append({'code': 'fact_original_missing', 'fact_id': item.get('fact_id')})
                continue
            additions = {u['chunk_id']: u for group in mapped.values() for u in group if u['chunk_id'] not in units}
            amount = sum(len(u['text'].encode()) for u in additions.values())
            if amount > budget.remaining_bytes:
                audit['gaps'].append({'code': 'fact_read_budget', 'fact_id': item.get('fact_id')})
                continue
            budget.consume(amount, per_call_remaining=budget.remaining_bytes)
            units.update(additions)
            refs.update({key: [u['chunk_id'] for u in group] for key, group in mapped.items()})
            selected['items'].append(deepcopy(item))
            selected['originals'].extend(originals)
        kept.append(selected)
    prepare_order_durations(kept)
    facts, calculations = [], []
    def citations(row):
        result = []
        for ref in row.get('record_refs', []):
            span = ref['subrange']; key = (ref['source_ref'], span['start'], span['end'])
            if key not in refs:
                return []  # No partially bound calculation or fact.
            result.extend(refs[key])
        return list(dict.fromkeys(result))
    for material in kept:
        for row in material['items']:
            facts.append({k: deepcopy(v) for k, v in row.items() if k not in ('record_refs', 'originals')}
                         | {'source_chunks': citations(row), 'dimension': material['block_id']})
        for row in material.get('computed_facts', []):
            bound = citations(row)
            if row['status'] == 'computed' and not bound:
                continue
            calculations.append({k: deepcopy(v) for k, v in row.items() if k != 'record_refs'}
                                | {'source_chunks': bound})
        audit['delivered_dimensions'][material['block_id'].split('.')[1]] = len(material['items'])
        if not material['items']:
            audit['gaps'].append({'code': 'dimension_facts_missing', 'dimension': material['block_id'],
                                  'detail': '该维度未交付事实，退回原文读取；不代表病历无此记载。'})
    audit.update(facts=len(facts), computed=sum(c['status']=='computed' for c in calculations),
                 original_chars=sum(len(u['evidence_text']) for u in units.values()))
    medication_items = [i for m in materials if m['block_id'] == 'record.medications' for i in m['items']]
    medication_facts = [f for f in facts if f['dimension'] == 'record.medications']
    coverage = dict(enumerated_count=len(medication_items), delivered_count=len(medication_facts),
                    complete=bool(medication_items) and len(medication_items) == len(medication_facts)
                    and audit.get('medication_projection_status') == 'complete' and not audit['gaps'])
    if scope_classes(frozen['question']):
        delivered_ids = {f.get('entry_id') for f in medication_facts}
        index_complete = enumeration_finished and audit.get('medication_projection_status') == 'complete'
        coverage = dict(complete=False, enumerated_count=len(enumerated_ids), delivered_count=len(medication_facts),
            index_complete=index_complete, target_count=len(target_ids),
            category_complete=index_complete and not medication_index and target_ids <= delivered_ids,
            target_facts_complete=target_ids <= delivered_ids)
        audit['medication_selection'] = dict(kind='class', requested_classes=scope_classes(frozen['question']), selected_ids=sorted(selected_ids))
        audit.update(selection_policy=SELECTION_POLICY, medication_index=list(medication_index.values()),
                     category_exclusions=list(exclusions.values()),
                     target_medication_index=[medication_navigation(r) for r in rows if r['entry_id'] in target_ids])
        if entry_ids is not None:
            audit['lookup_requested_ids'] = sorted(entry_ids)
            audit['lookup_delivered_ids'] = sorted(delivered_ids)
    elif entry_ids is not None:
        audit['lookup_requested_ids'] = sorted(entry_ids)
        audit['lookup_delivered_ids'] = sorted(f.get('entry_id') for f in medication_facts)
    if entry_ids is not None:
        delivered = set(audit.get('lookup_delivered_ids', []))
        audit['lookup_unread_ids'] = sorted(set(entry_ids) - delivered)
        audit['lookup_unread_reason'] = 'fact_original_not_delivered' if audit['lookup_unread_ids'] else None
    delivered_ids = {f.get('entry_id') for f in medication_facts}
    if named:
        coverage['complete'] = False
        coverage['scope'] = 'named_medications_only' if named['selected_ids'] else 'named_unmatched_fallback'
    if audit.get('medication_selection'):
        audit['medication_selection'].update(navigation_total=len(enumerated_ids), delivered_ids=sorted(delivered_ids),
            unread_ids=sorted(enumerated_ids - delivered_ids),
            selected_unread_ids=sorted(set(audit['medication_selection']['selected_ids']) - delivered_ids))
    progress['stage'] = 'complete'
    audit['prefetch'] = dict(responses=preparation.budget.responses, prepared_chars=preparation.budget.prepared_chars)
    audit['medication_coverage'] = coverage
    if units:
        next(iter(units.values()))['_record_fact_packet'] = dict(facts=facts, calculations=calculations,
                                                               notice=NOTICE, medication_coverage=coverage,
                    **{k:audit[k] for k in ('selection_policy', 'medication_index', 'category_exclusions') if k in audit})
    if not facts:
        audit['gaps'].append('对应维度事实缺失或原文未交付，退回原文读取；不能据此否认病历记载。')
    return list(units.values()), audit


def model_materials(sources, *, citation_refs=None, question=None, navigation=None):
    """Both generator and independent reviewer see the same bound computations."""
    identities = {u['chunk_id']: sid for sid, u in sources.items()}
    facts, calculations = [], []
    coverages = []
    modern_rows = set()
    modern_calculations = set()
    seen = set()
    for unit in sources.values():
        packet = unit.get('_record_fact_packet') or {}
        if packet:
            coverages.append(packet.get('medication_coverage') or {})
        for key, target in (('facts', facts), ('calculations', calculations)):
            for row in packet.get(key, []):
                chunks = row['source_chunks']
                if (not chunks and row.get('status') != 'missing') or any(cid not in identities for cid in chunks):
                    continue
                citations = [identities[cid] for cid in chunks]
                if citation_refs is not None and (not citations or not set(citations) <= citation_refs):
                    continue
                visible = {k: v for k, v in row.items() if k != 'source_chunks'} | {'citations': citations}
                identity = (key, json.dumps(visible, ensure_ascii=False, sort_keys=True))
                if identity not in seen:
                    seen.add(identity)
                    target.append(visible)
                    if packet.get('selection_policy') == SELECTION_POLICY:
                        (modern_rows if key == 'facts' else modern_calculations).add(id(visible))
    medications = [f for f in facts if f.get('dimension') == 'record.medications']
    coverage = dict(complete=bool(coverages) and all(c.get('complete') and
                    c.get('delivered_count') == len(medications) for c in coverages),
                    delivered_count=len(medications))
    selected_medications = [r for r in medications if id(r) in modern_rows]
    if question and scope_classes(question):
        # This classification/sorting is the existing fourth-round contract.
        for row in medications:
            fields = row.get('fields') or row
            classification = screen(fields.get('name') or fields.get('name_raw'), question)
            row['scope_screen'] = {k:classification[k] for k in ('status', 'drug_classes', 'class_sources') if k in classification}
        facts.sort(key=lambda row: medication_priority(row.get('fields') or row, question)
                   if row.get('dimension') == 'record.medications' else 3)
    # Keep clinical values, spellings that differ, identities and all citations.
    # Repeated navigation aliases and missing-computation boilerplate add no evidence.
    for row in selected_medications:
        for raw_key, key in (('name_raw', 'name'), ('route_raw', 'route'), ('frequency_raw', 'frequency')):
            if row.get(raw_key) == row.get(key):
                row.pop(raw_key, None)
        row.pop('duration_fact_id', None)  # calculations bind by the same entry_id
    calculations = [{k:v for k,v in row.items() if k in
        ('entry_id', 'fact_id', 'status', 'missing', 'citations')}
        if id(row) in modern_calculations and row.get('status') == 'missing' else row for row in calculations]
    packets = [u.get('_record_fact_packet', {}) for u in sources.values()]
    selected = next((p for p in [navigation or {}, *packets] if p.get('selection_policy') == SELECTION_POLICY), None)
    result = dict(facts=facts, platform_calculations=calculations, notice=NOTICE + CLASS_NOTICE,
                  medication_coverage=coverage)
    if selected is not None:
        coverage = dict(selected.get('medication_coverage') or {})
        visible_ids = {r.get('entry_id') for r in medications}
        coverage['index_read_complete'] = bool(coverage.get('index_complete')) and all(
            row['entry_id'] in visible_ids for row in selected.get('medication_index', []))
        # Citation-scoped review cannot claim delivery of the complete target class.
        if citation_refs is not None:
            coverage['category_complete'] = False
        result.update(selection_policy=SELECTION_POLICY, medication_index=selected.get('medication_index', []),
            category_exclusions=selected.get('category_exclusions', []), medication_coverage=coverage,
            notice=NOTICE + INDEX_NOTICE)
    return result


def negative_issue(segment, materials, question):
    """A supported model verdict cannot waive enumeration and actual-read prerequisites."""
    if materials.get('selection_policy') != SELECTION_POLICY or not scope_classes(question):
        return None
    from app.services.material_blocks.scope import class_labels
    labels = [label for cls in scope_classes(question) for label in class_labels(cls)]
    # Denial recognition only, never a drug-name classification rule.
    if 'antibiotics' in scope_classes(question):
        labels.append('头孢类')
    label_pattern = '|'.join(re.escape(label) for label in labels)
    negative = r'(?:未使用|未用过|未用|未见|未发现|未记录|未记载|未给予|未应用|没有使用|没有用|没有记载|没有记录|不含|均非|无)'
    # Evaluate each clause; statements forbidding/qualifying a denial are gaps, not denials.
    clauses = re.split(r'[，,、。；;！!?？\n]|但|然而|不过', segment['text'])
    claim = any(not re.search(r'不能|无法|尚不能|不足以|不代表|不能排除|未确认|是否|不得|禁止', clause) and
        (re.search(negative + r'[^，,]{0,30}(?:' + label_pattern + ')', clause, re.I) or
         re.search('(?:' + label_pattern + ')' + r'[^，,]{0,20}' + negative, clause, re.I)) for clause in clauses)
    if not claim:
        return None
    coverage = materials.get('medication_coverage', {})
    if coverage.get('category_complete') and coverage.get('target_count') == 0:
        return None
    refs = set(segment.get('evidence_unit_refs', []))
    rows = {r.get('entry_id'):r for r in materials.get('facts', []) if r.get('dimension') == 'record.medications'}
    if (coverage.get('index_complete') and coverage.get('index_read_complete') and
            coverage.get('target_count') == 0 and all(
                rows.get(i['entry_id'], {}).get('citations') and
                set(rows[i['entry_id']]['citations']) <= refs for i in materials.get('medication_index', []))):
        return None  # Independent semantic review must still prove per-item exclusion.
    return dict(segment_id=segment['segment_id'], reason='类别否定未满足完整筛选或完整索引逐条取读、引用排除的前提',
                missing_evidence='缺完整覆盖与逐条排除依据；只能说明已读材料尚不能确认')
