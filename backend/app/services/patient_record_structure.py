"""Two-pass, bounded patient-document annotation; no transcription mutation.

Only strong structural signals become candidates. Model-judged types never
feed back into boundaries; a page letterhead title that TITLE_RULES maps to a
type different from (and not in the same family as) the previous typed
letterhead deterministically starts a new document. Persistent callers
checkpoint exactly one window per advance.
"""
from __future__ import annotations
import copy
import hashlib
import re
from typing import Literal
from collections import Counter
from difflib import SequenceMatcher
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator
from app.services.patient_record_models import (BOUNDARY_TASK, TYPE_TASK, call_model, validate_meta)
from app.services.patient_record_reading import page_reading_view

CANDIDATES_PER_WINDOW, OVERLAP, UNIT_CHARS = 8, 4, 1200
RULESET = 'patient_document_structure/5'
# Model judgements may be carried over only from the explicitly named previous
# ruleset. A future bump must add its own entry; otherwise it asks the model again.
INHERITS_FROM = {'patient_document_structure/5': 'patient_document_structure/4'}
TYPES = ('病案首页','入院记录','首次病程记录','日常病程记录','查房记录','手术记录','出院记录','死亡记录',
         '死亡讨论记录','术前讨论','术后首次病程记录','抢救记录','交接班记录','转科记录','阶段小结','医嘱单（长期）','医嘱单（临时）','医嘱单','检验报告','检查报告','护理记录',
         '体温单','知情同意书','告知书','费用清单','会诊记录','麻醉记录','麻醉小结',
         '评估量表','核查表','委托书','证明','其他文书','未识别')
# Traditional forms and ASCII parentheses of characters used in TYPES; the model sometimes answers 告知書 for 告知书.
TYPE_SPELLING = str.maketrans('書錄記醫囑單臨長時驗報檢護體溫費會診結評託證識別頁術討論後搶轉階()','书录记医嘱单临长时验报检护体温费会诊结评托证识别页术讨论后抢转阶（）')
# Only short, standalone template titles qualify. Narrative mentions never do.
TITLE_RULES = (
    ('病案首页',r'.{0,6}(?:住院)?病案首页'), ('首次病程记录',r'首次病程记录'),
    ('术前讨论',r'术前(?:小结及术前)?讨论(?:结论记录)?'),
    ('入院记录',r'(?:第\d+次)?入院记录'), ('出院记录',r'出院(?:记录|小结)'), ('死亡记录',r'死亡记录'),
    ('死亡讨论记录',r'死亡(?:病例)?讨论(?:结论)?(?:记录)?'), ('查房记录',r'.{0,16}查房记录(?:[（(].{0,8}[）)])?'),
    *((t,re.escape(t)) for t in ('术前讨论','术后首次病程记录','抢救记录','交接班记录','转科记录','阶段小结')),
    ('手术记录',r'手术记录'), ('会诊记录',r'.{0,8}会诊记录'),
    ('医嘱单（长期）',r'长期医嘱(?:单|记录单)?'), ('医嘱单（临时）',r'临时医嘱(?:单|记录单)?'),
    ('医嘱单',r'医嘱单'), ('护理记录',r'.{0,12}护理记录(?:单)?'), ('体温单',r'(?:住院病人)?体温(?:单|记录单)'),
    ('知情同意书',r'.{0,20}知情同意书'), ('告知书',r'.{0,20}(?:告知|通知)书'),
    ('费用清单',r'.{0,12}费用(?:汇总明细清单|明细汇总清单|汇总明细|明细汇总|明细清单|汇总清单|汇总单|汇总|明细|清单)(?:-明细)?'),
    ('检验报告',r'.{0,15}检验报告(?:单)?'), ('检查报告',r'.{0,15}(?:检查|超声)报告(?:单)?'),
    ('麻醉记录',r'麻醉记录(?:单)?'), ('麻醉小结',r'.{0,15}麻醉小结'),
    ('评估量表',r'.{0,20}(?:评估量表|评分量表|筛查量表|风险筛查表|评估表|评分表|筛查表|营养风险筛查|疼痛评分|跌倒风险评估)(?:单)?'),
    ('核查表',r'.{0,20}核查(?:表|单)'), ('委托书',r'.{0,20}委托书'),
    ('证明',r'.{0,20}(?:证明(?:书)?|入院证)'),
    ('日常病程记录',r'(?:日常)?病程记录'))


class Decision(BaseModel):
    model_config=ConfigDict(extra='forbid')
    unit_id: str
    decision: Literal['new','continue','uncertain']


class Boundaries(BaseModel):
    model_config=ConfigDict(extra='forbid')
    decisions: list[Decision]


class DocumentType(BaseModel):
    model_config=ConfigDict(extra='forbid')
    document_type: Literal.__getitem__(TYPES)

    @field_validator('document_type',mode='before')
    @classmethod
    def normalize_spelling(cls,value):
        return value.strip().translate(TYPE_SPELLING) if isinstance(value,str) else value


DATE = r'\d{4}[-年/.]\d{1,2}[-月/.]\d{1,2}日?\s*\d{1,2}[:：时]\d{2}(?:分)?'
RECORD = r'(?:[^：:。；，,]{1,26}(?:记录|讨论|小结)(?:[（(][^）)]{1,8}[）)])?)'
IDENTITY = r'^(?:患者姓?名|姓名|性别|年龄|科室|科别|病房|病区|床号|病案号|住院号|病历号|住院日期|入院日期|机构代码|医疗付费方式|健康卡号)'


def compact(text):
    return re.sub(r'\s+', '', text)


def title_text(u):
    if u['unit_type']=='table': return ''
    text=compact(u['full_text'])
    # A merged hospital/title line remains a title, not narrative.
    text=re.sub(r'^.*医院', '', text)
    text=text.lstrip('()（）')
    # OCR often merges the template title with ward/department and an ID.
    # Strip the identity suffix before title punctuation/length validation.
    text=re.split(r'(?:床号|患者姓名|姓名|性别|年龄|编号)[:：]?|(?:病区|病房|科室|科别|病案号|住院号|病历号)[:：]',text)[0]
    if re.match(r'患者需|请|建议|需签署|已签署|本人|本报告',text): return ''
    if len(text)>60 or re.search(r'[:：。；，,]',text): return ''
    return text if re.search(r'(?:记录(?:单)?|报告(?:单)?|表单|清单|单|书|首页|表|证|讨论|小结|计划|评分|筛查|评估|费用汇总)(?:[（(].{0,12}[）)])?(?:-明细)?$',text) else ''


def title_category(title):
    return next((category for category,pattern in TITLE_RULES if re.fullmatch(pattern,title)),None) if title else None


def _family(category):
    # Derived from TYPES naming only: a qualified variant (医嘱单（长期）) belongs to its
    # base name, and types sharing a >=4-character tail (首次/日常病程记录) are one family.
    return re.sub(r'（[^）]*）$','',category)


def same_family(a,b):
    a,b=_family(a),_family(b)
    if a==b: return True
    tail=0
    while tail<min(len(a),len(b)) and a[-1-tail]==b[-1-tail]: tail+=1
    return tail>=4


# header_title sources allowed to force a cut (see forced_starts).
FORCING_TITLE_SOURCES = ('letterhead','top_lines','embedded_table')


def forced_starts(units):
    """Indices where a page's own letterhead type changes family: always a new document."""
    forced=[]; previous=None
    for i,u in enumerate(units):
        if 'header_title' not in u: continue
        category=title_category(u.get('header_title'))
        if not category: continue
        if i and previous and not same_family(category,previous) and u.get('header_title_source') in FORCING_TITLE_SOURCES:
            forced.append(i)
        previous=category
    return forced


def record_start(units,i):
    text=units[i]['full_text'].strip()
    match=re.match(DATE,text)
    if not match: return False
    tail=text[match.end():].strip()
    if tail: return bool(re.fullmatch(RECORD,compact(tail)))
    return (i+1<len(units) and units[i+1]['page_no']==units[i]['page_no']
            and bool(re.fullmatch(RECORD,compact(units[i+1]['full_text']))))


def _top(u,position):
    coords=u.get('coordinates') or {}; box=coords.get('visual_bbox')
    height=(coords.get('geometry') or {}).get('display_height')
    return box[1]<height*.19 if box and height else position<8


def _header(us):
    selected=[]; titles=[]; identity_labels=set()
    for pos,u in enumerate(us):
        if re.match(DATE,u['full_text'].strip()): break
        if u['unit_type']=='table':
            # With no geometry, a body table ends the leading header cluster.
            # With geometry, OCR may order a table before a physically higher title.
            if not (u.get('coordinates') or {}).get('visual_bbox'): break
            continue
        if not _top(u,pos): continue
        text=compact(u['full_text']); title=title_text(u)
        if not text or len(text)>140 or re.match(DATE,u['full_text'].strip()): continue
        if title and titles: break
        if title or ('医院' in text and len(text)<65) or re.match(IDENTITY,text):
            label=re.match(IDENTITY,text)
            if label and label.group() in identity_labels: break
            if label: identity_labels.add(label.group())
            selected.append(u)
            if title: titles.append(title)
            if titles and label and label.group() in {'病案号','住院号','病历号'}: break
        elif titles:
            break
    # Compare the template title separately so similar admission/discharge names
    # can never be fused merely because the patient demographics match.
    return selected, titles[0] if titles else ''


def _same_header(left,right):
    a,ta=left; b,tb=right
    if not ta or not tb: return False
    if ta!=tb and (min(len(ta),len(tb))<8 or SequenceMatcher(None,ta,tb).ratio()<.94): return False
    def signature(us):
        # Joined sequence tolerates OCR merging/splitting adjacent identity lines.
        return re.sub(r'[^\w]', '', ''.join(compact(u['full_text']) for u in us))
    return SequenceMatcher(None,signature(a),signature(b)).ratio()>=.78


def _table_signature(u):
    if u['unit_type']!='table': return ''
    # Use column labels, never dates/row values. No table body is removed.
    text=compact(u['full_text'])
    labels=('日期','时间','意识','体温','心率','呼吸','血压','血氧','入量','出量','护理措施','护士签名',
            '医嘱内容','医师签名','执行时间','项目名称','单价','数量','金额',
            '心室率','心率','PR','QT','QRS','Rv','SV','电轴')
    found=[label for label in labels if label in text[:300]]
    return '|'.join(found) if len(found)>=5 else ''


def _ecg_form(us):
    # OCR can collapse an ECG's labeled measurements into one paragraph.
    text=compact(' '.join(u['full_text'][:600] for u in us[:4] if u['unit_type']!='image_region'))
    return ('心室率' in text and ('QRS' in text or 'P/QRS/T' in text)
            and ('电轴' in text or re.search(r'RV\d?/SV\d?',text)))


def _watermark_only_page(transcript):
    return transcript.get('selected_source')=='ocr' and any(
               signal.get('code')=='watermark_only' and signal.get('triggered')
               for signal in transcript.get('quality_signals') or [])


def _same_columns(a,b):
    left=set(a.split('|')); right=set(b.split('|'))
    return bool(a and b) and len(left & right)/len(left | right)>=.8


def _embedded_title(us):
    for u in us[:3]:
        if u['unit_type']!='table': continue
        for line in u['full_text'].splitlines()[:3]:
            title=title_text({**u,'unit_type':'paragraph','full_text':line})
            if title: return title
    return ''


def _report_ids(us):
    return [compact(u['full_text']) for u in us[:18]
            if re.match(r'^(?:单据号|报告编号|标本号|样本号|申请单号)',compact(u['full_text']))]


def _page_one(us):
    return any(re.fullmatch(r'(?:第)?1(?:页)?(?:共1页)?',compact(u['full_text'])) and
               ((u.get('content') or {}).get('type')=='page_number' or '页' in u['full_text']) for u in us[-3:])


def reading_input(pages):
    units,roles=[],{}
    views=[page_reading_view(t,r)['units'] for t,r in pages]
    ecg_forms=[_ecg_form(us) for us in views]
    headers=[_header(us) for us in views]
    embedded=[_embedded_title(us) for us in views]
    previous_title=''; previous_table=''
    table_signatures=[next((_table_signature(u) for u in us if _table_signature(u)), '') for us in views]
    table_titles=Counter((sig,title_text(u)) for sig,us in zip(table_signatures,views) if sig
                         for u in us if title_text(u))
    for page_index,((transcript,raw),us) in enumerate(zip(pages,views)):
        if _watermark_only_page(transcript):
            for u in raw:
                roles[u['unit_id']]={'role':'blank_page','page_no':u['page_no']}
            continue
        header,title=headers[page_index]
        title_source=''
        if title:
            owner=next(u for u in header if title_text(u)==title)
            coords=owner.get('coordinates') or {}
            title_source='letterhead' if coords.get('visual_bbox') and (coords.get('geometry') or {}).get('display_height') else 'top_lines'
        elif embedded[page_index]:
            title_source='embedded_table'
        title=title or embedded[page_index]
        same_before=page_index>0 and _same_header(headers[page_index-1],headers[page_index])
        repeated=same_before or (page_index+1<len(headers) and _same_header(headers[page_index],headers[page_index+1]))
        header_ids={u['unit_id'] for u in header} if repeated else set()
        table=table_signatures[page_index]
        same_table=bool(table and previous_table and _same_columns(table,previous_table))
        repeated_table=same_table or (page_index+1<len(views) and bool(table) and _same_columns(table,table_signatures[page_index+1]))
        represented=set(); body=[]
        for position,u in enumerate(us):
            ids=set(u.get('related_unit_ids',[]))|{u['unit_id']}; represented.update(ids)
            content=u.get('content') or {}; kind=(content.get('raw') or {}).get('type') or content.get('type')
            text=compact(u['full_text'])
            role=kind if kind in {'header','footer','page_header','page_footer','watermark','page_number'} else None
            if u['unit_id'] in header_ids: role='page_header'
            if u['unit_type']!='table' and re.fullmatch(r'(?:[\u4e00-\u9fff]{2,25}医院)+',text): role='page_header'
            if repeated_table and position<8 and u['unit_type']!='table' and len(text)<140 and (
                    (title_text(u) and any(count>1 and candidate==title_text(u) and _same_columns(table,sig)
                                          for (sig,candidate),count in table_titles.items())) or
                    re.match(IDENTITY,text)):
                role='page_header'
            if re.fullmatch(r'(?:共\d+页[，,]?)?第?\d+页(?:[，,]?共\d+页)?|[-—]\d+[-—]',text): role='page_number'
            if role:
                for uid in ids: roles[uid]={'role':role,'page_no':u['page_no']}
            else:
                body.append(u)
                for uid in ids-{u['unit_id']}: roles[uid]={'role':'represented_by','unit_id':u['unit_id'],'page_no':u['page_no']}
        # Keep title-only independent blank forms instead of silently losing them.
        if not body and header_ids:
            for u in header:
                if title_text(u):
                    body.append(u)
                    roles.pop(u['unit_id'],None)
                    for uid in set(u.get('related_unit_ids',[]))-{u['unit_id']}:
                        roles[uid]={'role':'represented_by','unit_id':u['unit_id'],'page_no':u['page_no']}
        if body:
            table=next((_table_signature(u) for u in body if _table_signature(u)), '')
            first=body[0]
            first['header_title']=title
            first['header_title_source']=title_source
            first['header_continuation']=same_before
            # Form changes are anchored at the body's first unit, not a removed header.
            if title and not same_before and title!=previous_title and not same_table:
                first['structure_signal']='new_letterhead'
            if table and not same_table and not title:
                first['structure_signal']='form_change'
            if ecg_forms[page_index] and (page_index==0 or not ecg_forms[page_index-1]):
                first['structure_signal']='form_change'
            # A report's own identifier changes even when its template repeats.
            identifiers=_report_ids(us)
            if identifiers and page_index:
                old=_report_ids(views[page_index-1])
                if identifiers!=old: first['structure_signal']='new_letterhead'
            if not title and not same_table and any(u['unit_type']=='table' and
                    re.search(r'医院.{0,80}(?:姓名|病案号)|^(?:患者)?姓名',compact(u['full_text'][:150])) for u in body[:2]):
                first['structure_signal']='new_letterhead'
            # A freshly signed one-page form is independent even with an identical template.
            if page_index and _page_one(us) and _page_one(views[page_index-1]) and not same_table:
                first['structure_signal']='form_restart'
            for u in body:
                u['page_template']=title
                if same_table and u is first: u['same_table_continuation']=True
                # Suppress the second cut in a title/patient-info/body cluster.
                if u in header: u['heading_cluster']=True
            if title: previous_title=title
            if table: previous_table=table
            elif title and not same_before: previous_table=''
            units.extend(body)
        for u in raw:
            if u['unit_id'] not in represented:
                roles[u['unit_id']]={'role':'other_text' if u['source'].get('method')!=transcript.get('selected_source')
                                    else 'image_region' if u['unit_type']=='image_region' else 'unrecognized_region',
                                    'page_no':u['page_no']}
    units.sort(key=lambda u:(u['page_no'],u['order_index'],u['unit_id']))
    if len({u['unit_id'] for u in units})!=len(units): raise ValueError('DUPLICATE_INPUT_UNIT')
    return units,roles


def signals(units,i):
    u=units[i]; text=compact(u['full_text']); result=[]
    if record_start(units,i): return ['record_start','heading']
    if i and record_start(units,i-1): return ['title_attachment']
    if u.get('structure_signal'): result.append(u['structure_signal'])
    if (u.get('header_continuation') or u.get('same_table_continuation')) and not result: return ['continuation']
    if u.get('heading_cluster'): return result or ['title_attachment']
    if re.search(r'^(?:[（(]?续[页表篇]?|第(?:[2-9]|[1-9]\d+)页|(?:[2-9]|[1-9]\d+)[.、])',text): return result or ['continuation']
    title=title_text(u)
    if title:
        # In a progress record, a bare generic page title is never a new entry.
        if u.get('page_template')!='病程记录':
            result.append('heading')
    if i and re.fullmatch(r'(?:[\u4e00-\u9fff]{2,25}医院)+',text) and not u.get('heading_cluster'):
        if any(title_text(v) for v in units[i+1:i+4] if v['page_no']==u['page_no']): result.append('new_letterhead')
    return result or ['weak_gap']


def _preamble(u):
    return bool(u.get('heading_cluster') or title_text(u) or
                re.fullmatch(DATE,u['full_text'].strip()) or
                re.match(IDENTITY,compact(u['full_text']))) and u['unit_type']!='table'


def _ids_digest(unit_ids):
    return hashlib.sha256('\n'.join(unit_ids).encode()).hexdigest()


def initial_state(units,roles,prior=None):
    """prior: {'structure_id','state'} of a complete publication under INHERITS_FROM[RULESET]."""
    forced=set(forced_starts(units))
    candidates=[i for i in range(1,len(units)) if set(signals(units,i)) & {'record_start','heading','new_letterhead','form_change','form_restart'}]
    # Never cut a title/date/identity preamble away from its following body.
    # Rule cuts take part in the same chain, so a later same-page candidate cannot
    # split a forced document's title off on its own.
    retained=[]; rule=set(); start=0
    for i in sorted(set(candidates)|forced):
        prefix=units[start:i]
        if units[start]['page_no']==units[i]['page_no'] and all(_preamble(u) for u in prefix):
            if i in forced and start and start not in rule:
                # The title cluster already opened at start: the forced document begins there.
                retained.remove(start); rule.add(start)
            continue
        if i in forced: rule.add(i)
        else: retained.append(i)
        start=i
    candidates=retained
    decisions={}; inherited=None; inherited_types={}
    if prior:
        old=prior['state']
        degraded=bool(old.get('boundary_degraded_count'))
        for i in candidates:
            value=(old.get('decisions') or {}).get(units[i]['unit_id'])
            # A degraded window filled missing answers with 'uncertain'; re-ask those.
            if value and not (degraded and value=='uncertain'): decisions[units[i]['unit_id']]=value
        inherited_types={_ids_digest(n['unit_ids']):n['document_type'] for n in old.get('nodes') or []
                         if n.get('type_source')=='model'}
        inherited={'from_structure_id':prior['structure_id'],'from_ruleset':old.get('ruleset'),
                   'boundary_decisions':len(decisions),'type_documents':0}
        candidates=[i for i in candidates if units[i]['unit_id'] not in decisions]
    jobs=[]
    # Pack up to 8 candidates with separate balanced local contexts; sparse gaps
    # cost nothing. This preserves bounded prompts even across many physical pages.
    for start in range(0,len(candidates),CANDIDATES_PER_WINDOW):
        targets=candidates[start:start+CANDIDATES_PER_WINDOW]
        jobs.append({'kind':'window','targets':targets})
    state={'ruleset':RULESET,'jobs':jobs,'cursor':0,'decisions':decisions,'roles':roles,'nodes':None,'type_cursor':0,
           'audits':[],'boundary_degraded_count':0,'type_invalid_outputs':[],
           'forced':[units[i]['unit_id'] for i in sorted(rule)]}
    if inherited:
        state.update(inherited=inherited,inherited_types=inherited_types)
    return state


def excerpt(u,index):
    text=u['full_text']
    return {'unit_id':u['unit_id'],'index':index,'page_no':u['page_no'],'kind':u['unit_type'],
            'text':text if len(text)<=UNIT_CHARS else text[:900]+'\n[中部省略，边界位于块间]\n'+text[-300:],
            'text_abbreviated':len(text)>UNIT_CHARS,
            'header_title':u.get('header_title') or u.get('page_template'),
            'header_continuation':u.get('header_continuation',False),
            'bbox':(u.get('coordinates') or {}).get('visual_bbox')}


def sampling_hits(units, indices, *, kind, scope=None):
    from app.services.runtime_limit_visibility import safe_hit as hit
    entries = []
    if len(indices) < len(units):
        entries.append(hit('result_projection_cap', limit_key='structure.'+kind+'.units', phase='prepare',
            effective_value=len(indices), used=len(indices), attempted=len(units), unit='units',
            source='platform_default', measurement='actual', unfinished=[dict(kind='not_sampled', known=True,
                scope_ref=scope or {}, remaining=len(units)-len(indices))]))
    for index in indices:
        unit = units[index]
        length = len(unit['full_text'])
        if length > UNIT_CHARS:
            entries.append(hit('result_projection_cap', limit_key='structure.'+kind+'.unit_chars', phase='prepare',
                effective_value=1200, used=1200, attempted=length, unit='chars',
                source='platform_default', measurement='actual', unfinished=[dict(kind='not_sampled', known=True,
                    scope_ref=dict(unit_id=unit['unit_id']), range=dict(start=900, end=length-300), remaining=length-1200)]))
    return entries


def rule_type(units):
    # Body entry title wins over generic page furniture, including merged date/title.
    for i,u in enumerate(units[:6]):
        if record_start(units,i):
            text=re.sub('^'+DATE,'',u['full_text'].strip()).strip()
            return title_category(compact(text or units[i+1]['full_text']))
    titles=[]
    for u in units[:6]:
        if u['unit_type']=='table': continue
        text=re.sub('^'+DATE, '', u['full_text'].strip()).strip()
        title=title_text({**u,'full_text':text})
        if title: titles.append(title)
    titles.extend(u['header_title'] for u in units[:1] if u.get('header_title'))
    for title in titles:
        category=title_category(title)
        if category: return category
    # A title missing from a scanned nursing form is recoverable from column labels.
    for u in units[:3]:
        signature=_table_signature(u)
        if all(label in signature for label in ('体温','血压','护理措施','护士签名')): return '护理记录'
    return None


def validate_coverage(units,roles,nodes, *, source_kind="pdf"):
    if source_kind=="mda_medcase":
        if any(u["page_no"] is not None for u in units) or units!=sorted(units,key=lambda u:(u["order_index"],u["unit_id"])):
            raise ValueError("STRUCTURE_ORDER_INVALID")
    elif units!=sorted(units,key=lambda u:(u["page_no"],u["order_index"],u["unit_id"])):
        raise ValueError("STRUCTURE_ORDER_INVALID")
    expected=[u['unit_id'] for u in units]
    actual=[uid for node in nodes for uid in node['unit_ids']]
    if actual!=expected or len(set(expected))!=len(expected): raise ValueError('STRUCTURE_COVERAGE_INVALID')
    lookup={u['unit_id']:u for u in units}
    for node in nodes:
        ids=node['unit_ids']
        if source_kind=='mda_medcase' and not ids:
            if node['start_unit_id'] is not None or node['end_unit_id'] is not None or node['start_page'] is not None or node['end_page'] is not None:
                raise ValueError('STRUCTURE_RANGE_INVALID')
            continue
        if not ids or node['start_unit_id']!=ids[0] or node['end_unit_id']!=ids[-1]: raise ValueError('STRUCTURE_RANGE_INVALID')
        if node['start_page']!=lookup[ids[0]]['page_no'] or node['end_page']!=lookup[ids[-1]]['page_no']: raise ValueError('STRUCTURE_PAGE_INVALID')
    for uid,role in roles.items():
        if uid in lookup or (role['role']=='represented_by' and role['unit_id'] not in lookup): raise ValueError('STRUCTURE_ROLE_INVALID')
    return {'covered':len(expected),'uncovered':0,'overlaps':0,'monotonic':True,'role_units':len(roles),
            'raw_units_accounted':len(expected)+len(roles)}


def advance(state,units,version_id,policy,model=call_model):
    state=copy.deepcopy(state)
    if state.get('ruleset')!=RULESET: state=initial_state(units,state.get('roles',{}))
    if state.get('complete'): return state
    state.setdefault('boundary_degraded_count',0); state.setdefault('type_invalid_outputs',[])
    if state['cursor']<len(state['jobs']):
        job=state['jobs'][state['cursor']]
        candidates=[{'unit_id':units[i]['unit_id'],'signals':signals(units,i)} for i in job['targets']]
        indices=sorted({j for i in job['targets'] for j in range(max(0,i-OVERLAP),min(len(units),i+OVERLAP+1))})
        context={'window_kind':job['kind'],'units':[excerpt(units[i],i) for i in indices],
                 'candidates':candidates}
        # A boundary job asks about these local neighborhoods, not the whole
        # record. Only the actual middle omissions within its units are gaps.
        local = [units[i] for i in indices]
        state.setdefault('limit_hits', []).extend(sampling_hits(local, list(range(len(local))), kind='boundary'))
        expected=Counter(c['unit_id'] for c in candidates)
        for attempt in range(2):
            data,meta=model(BOUNDARY_TASK,context,Boundaries,version_id,policy)
            validate_meta(meta)
            decisions=Boundaries.model_validate(data).decisions
            state['audits'].append(meta)
            if Counter(d.unit_id for d in decisions)==expected: break
        else:
            first={}
            for d in decisions:
                if d.unit_id in expected and d.unit_id not in first: first[d.unit_id]=d.decision
            decisions=[Decision(unit_id=c['unit_id'],decision=first.get(c['unit_id'],'uncertain')) for c in candidates]
            state['boundary_degraded_count']+=1
        for d in decisions: state['decisions'][d.unit_id]=d.decision
        state['cursor']+=1
        return state
    if state['nodes'] is None:
        forced=set(state.get('forced') or [])
        starts=[0]+[i for i in range(1,len(units)) if
            units[i]['page_no']>units[i-1]['page_no']+1 or units[i]['unit_id'] in forced or
            state['decisions'].get(units[i]['unit_id'],'continue')!='continue'] if units else []
        state['nodes']=[]
        for start,end in zip(starts,starts[1:]+[len(units)]):
            selected=units[start:end]
            state['nodes'].append({'start_unit_id':selected[0]['unit_id'],'end_unit_id':selected[-1]['unit_id'],
                'start_page':selected[0]['page_no'],'end_page':selected[-1]['page_no'],
                'unit_ids':[u['unit_id'] for u in selected],
                'boundary_status':'待核对' if state['decisions'].get(selected[0]['unit_id'])=='uncertain' else '确定',
                'boundary_source':'rule' if selected[0]['unit_id'] in forced else 'model' if start else 'document_start'})
        state['coverage']=validate_coverage(units,state['roles'],state['nodes'])
        return state
    if state['type_cursor']<len(state['nodes']):
        node=state['nodes'][state['type_cursor']]
        wanted=set(node['unit_ids']); selected=[u for u in units if u['unit_id'] in wanted]
        category=rule_type(selected)
        source='rule'
        if category is None and (state.get('inherited_types') or {}).get(_ids_digest(node['unit_ids'])):
            # Same page span as the previous ruleset's model answer: carry it over.
            category=state['inherited_types'][_ids_digest(node['unit_ids'])]; source='model'
            state['inherited']['type_documents']+=1
        if category is None:
            # Classification sees bounded representative ends only; cannot change IDs/ranges.
            indices=sorted(set(range(min(12,len(selected))))|set(range(max(0,len(selected)-4),len(selected))))
            context={'types':TYPES,'units':[excerpt(selected[i],i) for i in indices],
                     'total_units':len(selected),'sampled':len(indices)<len(selected)}
            state.setdefault('limit_hits', []).extend(sampling_hits(selected, indices, kind='classification',
                scope=dict(document_index=state['type_cursor'])))
            category=None
            for attempt in range(2):
                data=None
                try:
                    data,meta=model(TYPE_TASK,context,DocumentType,version_id,policy)
                    validate_meta(meta)
                    category=DocumentType.model_validate(data).document_type
                except ValidationError as exc:
                    raw=data.get('document_type') if isinstance(data,dict) else next(
                        (error.get('input') for error in exc.errors() if error.get('loc')==('document_type',)),None)
                    if isinstance(raw,str): state['type_invalid_outputs'].append({
                        'document_index':state['type_cursor'],'raw_type':raw[:40]})
                else:
                    state['audits'].append(meta)
                    source='model'
                    break
            if category is None:
                category='未识别'; source='model_degraded'
        node.update(document_type=category,type_source=source,
                    type_status='待核对' if source=='model_degraded' else '确定')
        state['type_cursor']+=1
        return state
    state['coverage']=validate_coverage(units,state['roles'],state['nodes'])
    state['complete']=True
    return state
