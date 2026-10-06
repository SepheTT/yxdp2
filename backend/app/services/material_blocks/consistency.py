"""Source-bound arithmetic and conservative screening of the written requirement.

No guideline limits are built in. A threshold is activated only by the exact
written condition below; uncertain inputs/classifications stay undetermined.
"""
import re
import math
from collections import defaultdict
from app.services.material_blocks.compute import _time, _core, MASS_TO_MG, FREQ_PER_DAY, _hours
from app.services.terminology_vocabulary import project_per_day

# Local literal drug-name categories, not a clinical judgement or a complete formulary.
# Unknown names MUST remain undetermined. In particular an injectable is not an infusion.
NON_ANTIBACTERIAL = frozenset(('注射用甲泼尼龙琥珀酸钠', '地塞米松磷酸钠注射液',
    '注射用奥美拉唑钠', '奥美拉唑', '维生素C注射液', '维生素B6', '蒙脱石散',
    '酪酸梭菌活菌散剂', '聚多卡醇注射液', '聚桂醇注射液', '注射用盐酸平阳霉素',
    '开喉剑喷雾剂', '肠胃散'))
ANTIBACTERIAL = ('头孢', '青霉素', '阿莫西林', '氨苄西林', '哌拉西林', '万古霉素',
                '左氧氟沙星', '环丙沙星', '莫西沙星', '美罗培南', '亚胺培南', '克林霉素', '甲硝唑')
EXEMPT_NAMES = {'5%葡萄糖注射液': 'solvent_or_carrier', '0.9%氯化钠注射液': 'solvent_or_carrier',
                '氯化钠注射液': 'solvent_or_carrier', '碘克沙醇注射液': 'contrast_agent',
                '苯扎氯铵溶液': 'topical_disinfectant'}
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


def screen(name, requirements):
    name = _core(name)
    if '抗菌药物' not in requirements or re.search(r'(?:不检查|不包括|不包含|排除)\s*抗菌药物', requirements):
        return dict(status='undetermined', reason='需求未明确为抗菌药物范围')
    rule = dict(requirement='抗菌药物', rule_source='material_blocks.consistency:v1 literal drug-name map')
    if any(word in name for word in ANTIBACTERIAL):
        return dict(status='in_scope', **rule, reason='药名命中抗菌药类别关键词')
    if name in EXEMPT_NAMES:
        return dict(status='outside_scope', category_code=EXEMPT_NAMES[name], **rule,
                    reason='需求限定抗菌药物；药名命中溶媒/造影/消毒剂字面表')
    if name in NON_ANTIBACTERIAL:
        return dict(status='outside_scope', category_code='outside_requirement', **rule,
                    reason='需求限定抗菌药物；药名命中其他药类别字面表')
    return dict(status='undetermined', **rule, reason='药名未命中本地类别表，需人工核对；不得按注射剂猜基础输液')


def prepare_checks(materials, plan, version_meta, *, encounter_medications=None):
    """Run once after originals/supplements are ready, including rebuilt batches."""
    requirements = version_meta.get('record_check_requirements') or version_meta.get('logic_notes') or version_meta.get('clinical_intent') or ''
    confirmed = re.search(r'【用户已确认的专业要求[^】]*】(.*?)【用户要求结束】', requirements, re.S)
    if confirmed:
        requirements = confirmed[1]
    if plan and any(d['block'] == 'compute.medication_math' for d in plan['blocks']):
        prepare_consistency(materials, requirements, encounter_medications=encounter_medications)
    elif '抗菌药物' in requirements and not re.search(r'(?:不检查|不包括|不包含|排除)\s*抗菌药物', requirements):
        for material in materials:
            if material['block_id'] == 'record.medications':
                for item in material['items']:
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
        if '抗菌药物' in requirements and not re.search(r'(?:不检查|不包括|不包含|排除)\s*抗菌药物', requirements):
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
