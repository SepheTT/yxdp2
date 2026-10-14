"""Question-selected facts via the check reader; only delivered originals bind them."""
from copy import deepcopy
from dataclasses import replace
import json
import re
import uuid

from app.services.material_blocks.assembly import DeliverySet, Preparation, assemble
from app.services.material_blocks.registry import BLOCKS
from app.services.material_blocks.run_budget import RunBudget
from app.services.material_blocks.consistency import prepare_order_durations
from app.services import patient_record_sourceqa_index as index

NOTICE = ('整理字段是候选，事实仍须核对并引用旁附已交付原文；只回答本次病历记载，不判断用药合理性。'
          '用药时长/间隔照抄平台计算的display并引用其全部来源，禁止自行算术或四舍五入；'
          '医嘱起止不证明实际执行或连续给药。缺事实或缺字段须说明缺口，不代表无疾病或无用药。')


def requested_blocks(question):
    # Dimension navigation only. No drug-class or clinical decision is made here.
    patterns = [('medications', r'药|医嘱|给药|疗程|用了|用过|停用|时长|多久|间隔'), ('diagnoses', r'诊断|疾病|病因'),
                ('basics', r'过敏|基本信息|年龄|性别|体重'), ('procedures', r'手术|操作|切皮'),
                ('key_labs', r'检验|化验|血常规|生化|指标'), ('exams', r'检查|影像|CT|MRI|超声'),
                ('vitals', r'生命体征|体温|血压|心率|血氧'), ('billing', r'费用|收费')]
    return [kind for kind, pattern in patterns if re.search(pattern, question, re.I)]


def prepare(conn, frozen, version, run, budget, check):
    context = {**frozen['patient_record_context'], 'general_run_id': frozen['patient_record_context'].get('general_run_id')}
    kinds = requested_blocks(frozen['question'])
    audit = dict(requested_dimensions=kinds, generation_id=context.get('generation_id'), facts=0,
                 computed=0, original_chars=0, delivered_dimensions={}, gaps=[])
    if not kinds:
        return [], audit
    if not context.get('generation_id'):
        audit['gaps'].append('无已发布事实代次，退回原文读取；不能把事实缺失解释为无用药或无疾病。')
        return [], audit
    from app.services import patient_record_slim_tools as slim, patient_record_qa_evidence as evidence
    from app.services.patient_record_medication_tool import bounded_list, material_list, MedicationInput
    from app.services.patient_record_qa_contract import ToolInput
    def dispatch(name, params):
        check()
        call_id = str(uuid.uuid4())
        if name == 'patient_record_medication_list':
            result = bounded_list(material_list(context), MedicationInput(**params), material_sources=True)
        else:
            args = ToolInput(tool=name, binding_revision=context.get('revision', 1), **params)
            result = slim.EXECUTORS[name](conn, context, version, run, args, call_id)
        evidence.mark_returned(conn, context, call_id, result)
        # Source receipt inserts hold a foreign-key lock on this QA run. Release
        # it before the next cancellation checkpoint uses its own FOR UPDATE
        # connection, as the existing tool transport does after each delivery.
        conn.commit()
        return result
    delivery = DeliverySet(context)
    delivery.facts_first = True
    preparation = Preparation(dispatch, RunBudget(), delivery)
    materials = []
    for kind in kinds:
        block = BLOCKS.get('record.'+kind) or replace(BLOCKS['record.diagnoses'], id='record.'+kind)
        params = {'names': []} if kind == 'basics' else {}
        if kind == 'key_labs' and '异常' in frozen['question']:
            params['abnormal_only'] = True
        material = assemble(preparation, block, params, 100000)
        audit['gaps'].extend(material.get('gaps', []))
        materials.append(material)
    # Translate the existing check reader's exact physical windows to the shared
    # QA source identity. Never use a fact's stored excerpt as delivered evidence.
    pages = {}
    def units_for(original):
        source = original['source']; page = source['page_no']
        if page not in pages:
            pages[page] = index.page_units(conn, context, version, run, page)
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
    if units:
        next(iter(units.values()))['_record_fact_packet'] = dict(facts=facts, calculations=calculations, notice=NOTICE)
    if not facts:
        audit['gaps'].append('对应维度事实缺失或原文未交付，退回原文读取；不能据此否认病历记载。')
    return list(units.values()), audit


def model_materials(sources):
    """Both generator and independent reviewer see the same bound computations."""
    identities = {u['chunk_id']: sid for sid, u in sources.items()}
    facts, calculations = [], []
    for unit in sources.values():
        packet = unit.get('_record_fact_packet') or {}
        for key, target in (('facts', facts), ('calculations', calculations)):
            for row in packet.get(key, []):
                chunks = row['source_chunks']
                if (not chunks and row.get('status') != 'missing') or any(cid not in identities for cid in chunks):
                    continue
                target.append({k: v for k, v in row.items() if k != 'source_chunks'}
                              | {'citations': [identities[cid] for cid in chunks]})
    return dict(facts=facts, platform_calculations=calculations, notice=NOTICE)
