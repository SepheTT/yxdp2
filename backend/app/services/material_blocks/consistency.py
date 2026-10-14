"""Source-bound arithmetic and conservative screening of the written requirement.

No guideline limits are built in. A threshold is activated only by the exact
written condition below; uncertain inputs/classifications stay undetermined.
"""
import re
import math
import hashlib
import json
from collections import defaultdict
from app.services.material_blocks.compute import _time, _core, MASS_TO_MG, FREQ_PER_DAY, _hours
from app.services.terminology_vocabulary import project_per_day

from app.services.material_blocks.scope import screen, requirements as scope_requirements, scope_classes
STAMP = r'\d{4}[-/]\d{1,2}[-/]\d{1,2}[ T]\d{1,2}:\d{2}(?::\d{2})?'


def originals(item, material):
    texts=[]
    for ref in item.get('record_refs',[]):
        for original in item.get('originals',[]) + material.get('originals',[]):
            source=original.get('source') or {}
            if source.get('source_ref')!=ref['source_ref']:continue
            text=original.get('text','');base=source.get('start',0)
            span=ref.get('subrange') or dict(start=base,end=base+len(text))
            texts.append(text[max(0,span['start']-base):max(0,span['end']-base)])
    return '\n'.join(dict.fromkeys(texts))


def bound(item, material, value):
    from app.services.patient_record_result_contract import _literal_field
    return bool(item.get('fact_id') and item.get('record_refs') and value is not None
                and str(value).strip() and _literal_field(str(value).strip(), originals(item, material)))


def prepare_order_durations(materials):
    """Facts-first consumption only: source-bound spans, no clinical decisions.

    Daily expansions merge by frozen entry/order identity, never by drug name.
    An order span does not prove continuous administrations or the actual dose.
    """
    from app.services.material_blocks.compute import time_difference
    meds = next((m for m in materials if m['block_id'] == 'record.medications'), None)
    if meds is None:
        return
    groups = defaultdict(list)
    for item in meds['items']:
        groups[item['entry_id']].append(item)

    def inputs_for(item, material, value):
        # Match each endpoint inside its own cited delivered interval. Joined
        # strings and neighbouring unrelated rows cannot manufacture a value.
        if not value or not _time(value):
            return []
        refs = []
        for ref in item.get('record_refs', []):
            partial = dict(item, record_refs=[ref])
            if bound(partial, material, value):
                refs.append(ref)
        return refs

    def emit(kind, entry, used, first=None, last=None, missing=()):
        fact_ids = list(dict.fromkeys(i['fact_id'] for i, _, _ in used))
        refs = list({json.dumps(r, sort_keys=True): r for _, _, rs in used for r in rs}.values())
        identity = json.dumps([kind, entry, first, last, fact_ids, refs], sort_keys=True)
        fact = dict(fact_id='calc_' + hashlib.sha256(identity.encode()).hexdigest()[:24],
                    kind=kind, entry_id=entry, dimension='medication', fact_ids=fact_ids,
                    record_refs=refs, algorithm_version='record_arithmetic/v1',
                    time_basis='医嘱时间（不证明实际执行或连续给药）',
                    start=first, stop=last, row_count=len(groups[entry]), missing=list(missing))
        if not missing:
            try:
                fact.update(time_difference(first, last))
            except ValueError as exc:
                fact['missing'].append(str(exc))
        fact['status'] = 'missing' if fact['missing'] else 'computed'
        prefix = '医嘱起止' if kind == 'order_duration' else '手术日期至医嘱停止间隔（不代表术后实际给药时长）'
        fact['text'] = ('时长无法计算：' + '；'.join(fact['missing']) if fact['missing']
                        else f'{prefix}：{first} → {last}；' + fact['text'])
        return fact

    procedures = [m for m in materials if m['block_id'] == 'record.procedures']
    surgery_dates = []
    for material in procedures:
        for item in material['items']:
            # Only explicitly labelled surgical dates; PACU/admission/anesthesia
            # are never substitutes. Multiple dates remain a disclosed conflict.
            for value in set(re.findall(r'(?:手术日期|手术开始(?:时间)?|切皮(?:时间)?)\s*[：:]\s*(\d{4}-\d{2}-\d{2})',
                                        originals(item, material))):
                refs = inputs_for(item, material, value)
                if refs:
                    surgery_dates.append((item, value, refs))
    out = []
    for entry, rows in groups.items():
        starts, stops = [], []
        for item in rows:
            for field, target in (('start_time', starts), ('stop_time', stops)):
                value = item.get(field)
                refs = inputs_for(item, meds, value)
                if refs:
                    target.append((item, value, refs))
        first = min(starts, key=lambda x: _time(x[1])) if starts else None
        last = max(stops, key=lambda x: _time(x[1])) if stops else None
        missing = ([] if first else ['缺开始时间或可定位原文']) + ([] if last else ['缺停止时间或可定位原文'])
        used = starts + stops
        out.append(emit('order_duration', entry, used, first[1] if first else None,
                        last[1] if last else None, missing))
        for item in rows:
            item['duration_fact_id'] = out[-1]['fact_id']
        if procedures:
            dates = {s[1] for s in surgery_dates}
            surgery = surgery_dates[0] if len(dates) == 1 else None
            gap = ([] if surgery else ['缺唯一且可定位的手术日期']) + ([] if last else ['缺停止时间或可定位原文'])
            # Postoperative day is a calendar-date difference; explicitly strip
            # the stop clock only for this separate, labelled date calculation.
            out.append(emit('postoperative_date_interval', entry,
                ([surgery] if surgery else []) + stops,
                surgery[1] if surgery else None, last[1][:10] if last else None, gap))
    meds['computed_facts'] = out
    meds['computed_note'] = ('时长/间隔/剂量换算只能引用平台computed_facts的fact_id，正文逐字使用display，禁止自行算术或四舍五入。'
        '日期差不含首日；时刻按时刻差。相同entry的按天展开行只算一次起止跨度，不证明连续用药；'
        '缺开始/停止或手术日期时保留显式缺口，不以医嘱时间冒充实际给药。')
    return out


def prepare_checks(materials, plan, version_meta, *, encounter_medications=None):
    """Run once after originals/supplements are ready, including rebuilt batches."""
    requirements = scope_requirements(version_meta)
    if plan and any(d['block'] == 'compute.medication_math' for d in plan['blocks']):
        prepare_consistency(materials, requirements, encounter_medications=encounter_medications)
    else:
        for material in materials:
            if material['block_id'] == 'record.medications':
                for item in material['items']:
                    if scope_classes(requirements):
                        item['scope_screen'] = screen(item.get('name'), requirements)


def prepare_consistency(materials, requirements, *, encounter_medications=None):
    meds = next((m for m in materials if m['block_id'] == 'record.medications'), None)
    if not meds:
        return
    out = []; items = meds['items']
    def emit(kind, used, value=None, unit=None, missing=(), text='', **extra):
        fact = dict(kind=kind, time_basis='医嘱时间（不证明实际执行）' if any(i.get('entry_id') for i in used) else '原文标注事件时间', fact_ids=list(dict.fromkeys(i['fact_id'] for i in used if i.get('fact_id'))),
                    status='missing' if missing else 'computed', missing=list(missing), **extra)
        if not missing:
            fact.update(value=value, unit=unit, text=text or f'{kind} {value} {unit}')
        out.append(fact)
        return fact
    weights = []
    for m in materials:
        if m['block_id'] != 'record.basics': continue
        for i in m['items']:
            f=i.get('fields') or {}; raw=f.get('value')
            match=re.fullmatch(r'\s*([0-9]+(?:\.[0-9]+)?)\s*(kg|公斤|千克)\s*', str(raw or ''), re.I)
            if '体重' in str(f.get('name')) and match and bound(i,m,raw) and float(match[1]) > 0:
                weights.append((float(match[1]),i))
    weight = weights[0] if weights and len({v for v,_ in weights}) == 1 else None
    groups=defaultdict(list)
    for i in items:
        # The whole-encounter navigation span is frozen before partitioning.
        # It is NOT a source-bound fact or a numeric citation authorization.
        span = i.get('computed', {}).get('same_drug_span')
        i.pop('computed',None)
        if span:
            i['computed'] = dict(same_drug_span=span)
        if scope_classes(requirements):
            i['scope_screen'] = screen(i.get('name'),requirements)
        start = _time(i.get('start_time')) if re.fullmatch(STAMP, str(i.get('start_time') or '')) else None
        stop = _time(i.get('stop_time')) if re.fullmatch(STAMP, str(i.get('stop_time') or '')) else None
        missing=[]
        if not start or not bound(i,meds,i.get('start_time')): missing.append('有原文出处的用药开始时间')
        if not stop or not bound(i,meds,i.get('stop_time')): missing.append('有原文出处的用药停止时间')
        if start and stop and stop<start: missing.append('停止早于开始，需核对')
        hours=(stop-start).total_seconds()/3600 if not missing else None
        emit('order_start_stop',[i],text=f"开始 {i.get('start_time')}；停止 {i.get('stop_time')}", missing=missing)
        emit('order_duration',[i],hours,'小时',missing,text='本条医嘱 '+_hours(hours) if hours is not None else '')
        try: dose=float(i.get('dose')); unit=str(i.get('unit') or '').lower()
        except (TypeError,ValueError): dose=None;unit=''
        missing=[]
        if not weight: missing.append('唯一且有原文出处的体重(kg)')
        if dose is None or not math.isfinite(dose) or dose<=0 or unit not in MASS_TO_MG or not all(bound(i,meds,i.get(k)) for k in ('dose','unit')):
            missing.append('有原文出处的正数质量剂量和单位(mg/g/ug)')
        perkg=dose*MASS_TO_MG[unit]/weight[0] if not missing else None
        used=[i]+([weight[1]] if weight else [])
        emit('single_dose_per_kg',used,perkg,'mg/kg',missing,
             text=f'单次 {perkg:.2f} mg/kg（体重 {weight[0]:g} kg）' if perkg is not None else '')
        freq=i.get('frequency_raw') or i.get('frequency'); daily=None
        if bound(i,meds,freq):
            if (i.get('terminology_ref') or {}).get('mode','legacy')=='legacy': daily=FREQ_PER_DAY.get(str(freq).lower())
            else:
                p=project_per_day((i.get('terminology') or {}).get('frequency') or {})
                if p.get('status')=='computed': daily=float(p['doses_per_day'])
        emit('daily_dose_per_kg',used,perkg*daily if perkg is not None and daily else None,'mg/kg/日',
             missing+([] if daily else ['有原文出处且可投影为每日次数的频次']),
             text=f'每日 {perkg*daily:.2f} mg/kg' if perkg is not None and daily else '')
    # Per-entry arithmetic uses the batch's originals. Group arithmetic must
    # use the full encounter, even when a same-drug group was split. Originals
    # absent from this packet remain missing, never promoted from navigation.
    visible = {i['entry_id']:i for i in items if i.get('entry_id')}
    visible_names = {_core(i.get('name')) for i in items}
    for original in (encounter_medications or meds)['items']:
        i = visible.get(original.get('entry_id'), original)
        name = _core(i.get('name'))
        if encounter_medications is not None and name not in visible_names:
            continue
        start = _time(i.get('start_time')) if re.fullmatch(STAMP, str(i.get('start_time') or '')) else None
        stop = _time(i.get('stop_time')) if re.fullmatch(STAMP, str(i.get('stop_time') or '')) else None
        groups[name].append((start,stop,i))
    missing_events=set()
    for name,rows in groups.items():
        if not name: continue
        used=[i for _,_,i in rows]
        if not all(s and bound(i,meds,i.get('start_time')) for s,_,i in rows):
            emit('same_drug_span',used,missing=['同名药各条有出处的开始时间'],
                 scope='whole_encounter', entry_count=len(rows));continue
        first=min(s for s,_,_ in rows)
        complete=all(t and bound(i,meds,i.get('stop_time')) and t>=s for s,t,i in rows)
        last=max(t for _,t,_ in rows if t) if complete else None
        if len(rows)>1:
            hours=(last-first).total_seconds()/3600 if last else None
            emit('same_drug_span',used,hours,'小时',[] if complete else ['同名药各条完整起止时间'],
                 text='同名药首次开始至最后停止 '+_hours(hours) if hours is not None else '',
                 scope='whole_encounter', entry_count=len(rows))
        if all((i.get('scope_screen') or {}).get('status') == 'outside_scope' for i in used):
            continue  # Arithmetic retained; irrelevant drugs need no surgical pairing.
        # Keep all procedure candidates separate. Never infer an operation-end
        # time from an admission date or silently substitute anesthesia for incision.
        for m in materials:
            if m['block_id']!='record.procedures':continue
            for procedure in m['items']:
                raw=originals(procedure,m)
                for label in ('切皮','手术开始','麻醉开始','手术结束'):
                    matches=re.findall(re.escape(label)+r'(?:时间)?[：:\s]*('+STAMP+r')',raw)
                    stamps={_time(v.replace('/','-').replace('T',' ')) for v in matches};stamps.discard(None)
                    if len(stamps)!=1:
                        key=(procedure.get('fact_id'),label)
                        if key not in missing_events:
                            emit('first_dose_to_'+label,[procedure],missing=[label+'精确日期和时间（缺失或冲突）'])
                            missing_events.add(key)
                        continue
                    time=next(iter(stamps)); hours=(time-first).total_seconds()/3600
                    if label=='手术结束':
                        if not complete:emit('postoperative_stop',used+[procedure],missing=['同名药完整停止时间']);continue
                        hours=(last-time).total_seconds()/3600
                    f=emit('postoperative_stop' if label=='手术结束' else 'first_dose_to_'+label,
                           used+[procedure],hours,'小时',text=f'{label}与同名药首次开始时间差 {hours:.2f} 小时' if label!='手术结束' else f'术后停止时间差 {hours:.2f} 小时')
                    # Exact, written perioperative condition; no new clinical limit.
                    if label=='切皮' and re.search(r'切皮前\s*0\.5[–—~-]1\s*小时',requirements):
                        special=any(x in name for x in ('万古霉素','左氧氟沙星','环丙沙星','莫西沙星'))
                        if special and not re.search(r'1[–—~-]2\s*小时',requirements):continue
                        lo,hi=(1,2) if special else (.5,1)
                        f['requirement_comparison']=dict(clinical_missing=['实际首剂执行记录'], operator='within',lower=lo,upper=hi,matched=lo<=hours<=hi,
                            requirement_excerpt='1–2 小时' if special else '切皮前 0.5–1 小时', applicability='需模型核对是否预防用药，宿主只比较数值')
                    if label=='手术结束' and re.search(r'术后\s*24\s*小时',requirements):
                        f['requirement_comparison']=dict(operator='>',threshold=24,exceeded=hours>24,
                            requirement_excerpt='术后 24 小时',applicability='需核对Ⅰ类切口及特殊手术例外，不能把总疗程当术后时长')
                        if re.search(r'心脏手术[^。；\n]{0,20}48\s*小时',requirements):
                            f['requirement_comparison']['written_exception'] = dict(threshold=48,exceeded=hours>48,requirement_excerpt='心脏手术等特殊情况可到 48 小时',applicability='需核对是否满足需求中的特殊情况')
    # General dose limits only when the requirement explicitly names the metric.
    for f in out:
        if f['kind'] not in ('single_dose_per_kg','daily_dose_per_kg') or f['status']!='computed':continue
        label='单次' if f['kind']=='single_dose_per_kg' else '(?:每日|日剂量)'
        matches=list(re.finditer(label+r'[^。；\n]{0,30}?(?:超过|大于|上限为)\s*([0-9]+(?:\.[0-9]+)?)\s*mg/kg',requirements,re.I))
        if len({m[1] for m in matches})==1:
            m=matches[0];limit=float(m[1])
            f['requirement_comparison']=dict(operator='>',threshold=limit,exceeded=f['value']>limit,requirement_excerpt=m[0])
    for m in materials:
        if m['block_id']!='record.procedures':continue
        for i in m['items']:
            raw=originals(i,m)
            for label,pattern,unit,req in [
                ('surgery_duration',r'手术(?:时间|时长)\s*[：:]\s*([0-9]+(?:\.[0-9]+)?)\s*小时','小时',r'手术时间超过\s*([0-9]+(?:\.[0-9]+)?)\s*小时'),
                ('blood_loss',r'失血量\s*[：:]\s*([0-9]+(?:\.[0-9]+)?)\s*ml','ml',r'失血量大于\s*([0-9]+(?:\.[0-9]+)?)\s*ml')]:
                rule=re.search(req,requirements,re.I)
                if not rule:continue
                values=set(re.findall(pattern,raw,re.I))
                f=emit(label,[i],float(next(iter(values))) if len(values)==1 else None,unit,
                       [] if len(values)==1 else ['唯一且有出处的'+label])
                if f['status']=='computed':
                    f['requirement_comparison']=dict(operator='>',threshold=float(rule[1]),exceeded=f['value']>float(rule[1]),requirement_excerpt=rule[0])
    meds['computed_facts']=out
    meds['computed_note']='computed.same_drug_span 是分批前按整次住院清单计算的首尾跨度导航，不是连续用药时长或可引用证据。computed_facts 只对有原文引用的明确输入计算；fact_ids 是输入出处；missing 是缺失输入。只解释，不自行计算或以医嘱开始冒充实际首剂执行时间。'
    return out
