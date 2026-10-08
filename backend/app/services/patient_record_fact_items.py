"""Source-bound inventories for explicit lists, never inferred clinical events.

The inventory is a completeness check, not a second fact producer. Only facts
accepted by the existing evidence/countability gates can account for an item.
"""
import re
from functools import lru_cache
from pathlib import Path
from app.services.patient_record_fact_text_rules import (
    FORM_LABELS, SIGNATURE, form_fields, procedure_fields,
)

ADMIN_LABELS = {'病区名称', '病区', '床号', '住院号', '姓名', '科室', '科别',
                '讨论地点', '治疗结果', '与患者关系', '与患儿关系'}
VITAL_LABELS = {'体温', '脉搏', '呼吸', '血压', '心率', '血氧饱和度', '入量', '出量', '意识'}
LABELS = set(FORM_LABELS) | ADMIN_LABELS | VITAL_LABELS
NUMBER = r'[<>≤≥]?[+-]?\d+(?:\.\d+)?'
LAB_NAME = r'[★*A-Za-z\u4e00-\u9fff][A-Za-z\u4e00-\u9fff0-9★*αβγ\-/]{0,35}'
LAB_UNIT = r'(?:[×x]10\^?\d+/[Ll]|%|[munpfμµ]?mol/[Ll]|[munpμµ]?g/[Ll]|[IUiu]+/[Ll]|fL|pg|秒)'
PLAN = re.compile(r'拟|建议|计划|拒绝|未|不予|不能|无需|无须|否认|不$|取消|入院后需|预防措施')


def compact(value):
    return re.sub(r'\s+', '', value)


def enumerate_items(atom, dimensions=None):
    """Enumerate only complete items inside the current atom, with exact offsets.

    Do not recover broken columns, propagate plans/actions to other atoms, or
    treat arbitrary numbered paragraphs as diagnoses.
    """
    from app.services.patient_record_facts import digest, is_placeholder
    if atom.get('header_no_fact'):
        return []
    text = atom['text']; items = []; seen = set()

    def add(dimension, fields, start=0, end=None):
        if dimensions and dimension not in dimensions:
            return
        if any(is_placeholder(v, dimension) for v in fields.values()):
            return
        end = len(text) if end is None else end
        spans = {}; positions = []
        for key, value in fields.items():
            match = re.search(re.escape(value), text[start:end])
            if not match:
                return
            lo, hi = start + match.start(), start + match.end()
            spans[key] = {'start': lo, 'end': hi}; positions += [lo, hi]
        lo, hi = min(positions), max(positions)
        key = (dimension, lo, hi, tuple(fields.items()))
        if key in seen:
            return
        seen.add(key)
        items.append({'item_id': digest([atom['atom_id'], dimension, spans]),
                      'dimension': dimension, 'fields': fields, 'field_spans': spans,
                      'source': {k: atom[k] for k in ('atom_id', 'unit_id', 'page_no', 'row_no')},
                      'start': lo, 'end': hi, 'excerpt': text[lo:hi]})

    if atom.get('row_no') is not None:
        # Already aligned lab listings have literal column identities. This
        # does not repair layouts or invent a mapping for unknown headers.
        headers=[compact(h) for h in atom.get('header_columns', [])]
        cells=atom.get('cells', [])
        names=[i for i,h in enumerate(headers) if h in {'项目','项目名称','检测项目','检验项目','中文名称'}]
        results=[i for i,h in enumerate(headers) if h in {'结果','检验结果','检测结果'}]
        if atom.get('rule_aligned') and len(cells)==len(headers) and len(names)==len(results)==1:
            add('lab_result', {'name':cells[names[0]].strip(), 'result':cells[results[0]].strip()})
        return items

    # Existing literal homepage conventions, including coded selections.
    if '病案首页' in atom.get('document_type', ''):
        for fields in form_fields(text):
            add('basic_info', fields)
    # Administrative and measurement labels are independent of scale questions.
    labels = re.compile(r'(?<![\w\u4e00-\u9fff])(' + '|'.join(
        map(re.escape, sorted(LABELS, key=len, reverse=True))) + r')\s*[:：]\s*')
    matches = list(labels.finditer(text))
    for i, match in enumerate(matches):
        name = match[1]
        if SIGNATURE.fullmatch(name):
            continue
        if '病案首页' in atom.get('document_type', '') and name in FORM_LABELS:
            continue
        end = matches[i+1].start() if i+1 < len(matches) else len(text)
        value = re.split(r'[\n，,；;。]|(?:签名|签字时间|签署时间)[:：]', text[match.end():end])[0].strip()
        if value and len(value) <= 60:
            add('vital_sign' if name in VITAL_LABELS else 'basic_info',
                {'name': name, 'value': value}, match.start(), end)

    # Only an explicit diagnostic section owns a numbered diagnosis list.
    if atom.get('diagnosis_category'):
        start = atom.get('diagnosis_section_start', 0)
        stop = re.search(r'入院诊断|出院诊断|初步诊断|门诊诊断|术前诊断|术后诊断|诊疗计划|治疗计划|体格检查|现病史|医师签名', text[start:])
        section_end = start + stop.start() if stop else len(text)
        numbered = list(re.finditer(r'(?:(?:^|[\s；;])\d+[.．、]|[（(]\d+[）)])\s*', text[start:section_end]))
        for i, match in enumerate(numbered):
            lo = start + match.end()
            hi = start + numbered[i+1].start() if i+1 < len(numbered) else section_end
            name = re.split(r'[:：，,；;。\n]', text[lo:hi])[0].strip()
            if name and len(name) <= 60:
                add('diagnosis', {'name': name}, lo, hi)

    # A colon binds a named lab to its numeric/qualitative result. Without a
    # colon a numeric result needs a literal lab unit and lab context.
    lab_context = bool(re.search(r'检验|血常规|血生化|肝功|肾功|免疫组化|血沉|抗体|抗原',
                                 atom.get('document_type', '') + text) or atom.get('narrative_window'))
    excluded_lab_document = bool(re.search(r'病案首页|费用|医嘱', atom.get('document_type', '')))
    pattern = re.compile(r'(?<![A-Za-z\u4e00-\u9fff0-9])(?P<name>' + LAB_NAME +
        r')(?P<sep>\s*[:：]\s*|\s+)(?P<result>' + NUMBER +
        r'(?:\s*[（(](?:非)?反应(?:性)?[）)]?)?|阳性(?:\([+]\))?|阴性(?:\([-]\))?|正常|偏高|偏低|稍高)'
        r'(?P<unit>\s*' + LAB_UNIT + r')?')
    for match in pattern.finditer(text):
        if (excluded_lab_document or match['name'] in LABELS or SIGNATURE.fullmatch(match['name'])
                or re.search(r'费|金额|时间|日期|编号|代码|病案号|护理级别', match['name'])
                or match['name'].endswith('诊断')):
            continue
        if not (lab_context or match['unit'] or re.search(r'反应', match['result'])):
            continue
        if not (':' in match['sep'] or '：' in match['sep'] or match['unit']
                or (lab_context and re.fullmatch(r'阳性|阴性|正常|偏高|偏低|稍高',match['result']))):
            continue
        add('lab_result', {'name': match['name'], 'result': match['result'].strip()}, match.start(), match.end())
    # Explicit immunohistochemical pairs: the name is outside the parentheses.
    for match in re.finditer(r'(?<![A-Za-z0-9])(' + LAB_NAME + r')[（(]([^()（）\n，,；;]+)[）)]', text):
        if (not excluded_lab_document and (lab_context or re.search(r'[A-Za-z].*\d',match[1]))
                and re.search(r'[+\-]|阳性|阴性|反应|滤泡', match[2])):
            add('lab_result', {'name': match[1], 'result': match[2]}, match.start(), match.end())
    if lab_context and not excluded_lab_document:
        # Each member of an explicit shared predicate is inventoried, but no
        # new fact is inferred or generated here (accepted aggregate expansion
        # keeps its existing independent gate).
        shared=re.compile(r'(?<![A-Za-z\u4e00-\u9fff0-9])(' + LAB_NAME +
                          r'(?:、' + LAB_NAME + r')+)均(正常|阴性|阳性|未见异常)')
        for match in shared.finditer(text):
            left=max(text.rfind(mark,0,match.start()) for mark in ('。','；',';','，',','))+1
            if PLAN.search(text[left:match.start()]):continue
            for name in match[1].split('、'):
                add('lab_result', {'name':name, 'result':match[2]}, match.start(), match.end())

    for fields in procedure_fields(text, atom.get('document_type', '')):
        add('procedure', {'name': fields['name']})
    if not re.search(r'费用|医嘱|同意|计划', atom.get('document_type', '')):
        for match in re.finditer(r'(?:已行|已实施|治疗上给予|行[“"])([^。；;\n]+)', text):
            left = max(text.rfind(mark, 0, match.start()) for mark in ('。', '；', ';', '\n')) + 1
            if PLAN.search(text[left:match.start()]):
                continue
            body = re.split(r'[”"]|等(?:综合)?(?:康复)?治疗|，|,', match[1])[0]
            offset = match.start(1)
            for part in re.finditer(r'[^、+]+', body):
                name = part.group().strip()
                if name and len(name) <= 40 and not PLAN.search(name):
                    add('procedure', {'name': name}, offset+part.start(), offset+part.end())
    return items


def check_items(work, result, dimensions=None):
    """Persist per-item review receipts; leave accepted sibling facts untouched."""
    outcomes = {o['atom_id']: o for o in result['outcomes']}; receipts = []
    for atom in work['atoms']:
        used = set()
        for item in enumerate_items(atom, dimensions):
            match = None
            for i, fact in enumerate(result['facts']):
                if i in used or fact['dimension'] != item['dimension']:
                    continue
                if not any(s['atom_id'] == atom['atom_id'] for s in fact['sources']):
                    continue
                if all(compact(fact['fields'].get(k, '')) == compact(v) for k, v in item['fields'].items()):
                    match = (i, fact); break
            if match:
                used.add(match[0])
                receipts.append({**item, 'status': 'extracted', 'reason_code': None, 'fact_id': match[1]['fact_id']})
            else:
                receipts.append({**item, 'status': 'needs_review', 'reason_code': 'ITEM_OMITTED'})
                outcome = outcomes[atom['atom_id']]
                # This is only a summary of item gaps, not a downgrade of every
                # valid fact, and never a replacement for a failure/gate reason.
                if outcome['status'] != 'failed':
                    outcome['status'] = 'needs_review'
                    outcome['reason_code'] = outcome['reason_code'] or 'ITEM_OMITTED'
    result['item_outcomes'] = receipts
    return result


def review_failures(results):
    """Expose item gaps through the existing published review list, not only checkpoints."""
    from app.services.patient_record_facts import REASONS
    failures = []
    for result in results:
        supported={s['atom_id'] for fact in result['facts'] for s in fact['sources']}
        missing = [i for i in result.get('item_outcomes', []) if i['status']=='needs_review']
        item_atoms = {i['source']['atom_id'] for i in missing}
        for outcome in result['outcomes']:
            if not outcome['reason_code'] or outcome['status']=='no_fact':
                continue
            if outcome['reason_code']=='ITEM_OMITTED' and outcome['atom_id'] in item_atoms:
                continue
            message=REASONS.get(outcome['reason_code'], '需要核对原页')
            if outcome['status']=='failed' or outcome['atom_id'] not in supported:
                message='该单元未提取：'+message
            failures.append({**outcome, 'message':message})
        for item in missing:
            failures.append({**item['source'], 'item_id':item['item_id'],
                'dimension':item['dimension'], 'status':'needs_review',
                'reason_code':item['reason_code'], 'expected_fields':item['fields'],
                'start':item['start'], 'end':item['end'], 'excerpt':item['excerpt'],
                'message':item['fields']['name']+'：'+REASONS[item['reason_code']]})
    return failures


@lru_cache(maxsize=1)
def drug_names():
    from app.services.patient_record_medication_projection import catalog_from_text
    resources = Path(__file__).resolve().parents[1] / 'retrieval/linearrag/resources'
    return catalog_from_text((resources/'drug_names.txt').read_text(),
                             (resources/'drug_aliases.txt').read_text())['entries']


def discharge_drug(fact, atom):
    """Require a literal drug name or administration in this item's source clause."""
    fields = fact['fields']; name = fields.get('name', '')
    # Require administration or a written drug form in this item's own clause,
    # never a drug mentioned elsewhere in the same discharge paragraph.
    match = re.search(re.escape(name), atom['text']) if name else None
    if not match:
        return False
    left = max(atom['text'].rfind(mark, 0, match.start()) for mark in ('；', ';', '\n', '，', ',', '。')) + 1
    tail = re.search(r'[；;\n，,。]', atom['text'][match.end():])
    end = match.end() + tail.start() if tail else len(atom['text'])
    clause = atom['text'][left:end]
    from app.services.patient_record_medication_vocabulary import ROUTE_WORDS
    administration = bool(re.search('|'.join(map(re.escape, ROUTE_WORDS)), clause))
    # Lexical dosage forms must be attached to the returned name, not a vague
    # statement such as "继续服药". Arbitrary prose ending in a dosage-form word
    # is not accepted: the entire returned name must be one lexical drug token.
    from app.services.patient_record_medication_projection import compact as drug_key
    from app.services.patient_record_medication_vocabulary import strip_name_notes
    drug = (drug_key(strip_name_notes(name)[0]) in drug_names() or bool(re.fullmatch(
        r'[\u4e00-\u9fffA-Za-z0-9·-]+(?:注射液|注射剂|胶囊|颗粒|口服液|口服溶液|混悬液|乳膏|软膏|滴眼液|滴剂|栓剂|片)', name)))
    return administration or drug


def discharge_advice(fact, atom):
    """Actual non-drug order-sheet rows count; prose advice is not a drug order."""
    if fact['dimension'] != 'medication_order' or atom.get('row_no') is not None:
        return False
    if (fact['fields'].get('order_type') != '出院带药'
            and not atom.get('discharge_advice_section')
            and not re.search(r'出院医嘱|出院建议', atom.get('text', ''))):
        return False
    name=fact['fields'].get('name',''); start=atom['text'].find(name) if name else -1
    if atom.get('discharge_advice_start') is not None and start<atom['discharge_advice_start']:
        return False
    return not discharge_drug(fact, atom)
