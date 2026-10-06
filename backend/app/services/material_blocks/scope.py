"""Requirement-bound drug scope, using existing partial terminology assets.

Names without a class are not negative evidence. These decisions concern
scope only; they never authorize a clinical conclusion or a citation.
"""
import json
import hashlib
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLINICAL = ROOT / 'skills_runtime/prescription_review_engine/data/clinical_dictionaries'
RESOURCES = ROOT / 'retrieval/linearrag/resources'
# Class vocabulary translations/parent relations, not drug-name heuristics.
LABELS = {
    'antibiotics': ('抗菌药物', '抗菌药', '抗生素', 'antibiotics'),
    'PPI': ('PPI', '质子泵抑制剂', 'Proton pump inhibitor'),
    'P-CAB': ('P-CAB', '钾离子竞争性酸阻滞剂'),
    'H2RA': ('H2RA', 'H2受体拮抗剂'),
    'NSAID': ('NSAID', 'NSAIDs', '非甾体抗炎药', '非甾体类抗炎药'),
    'anticoagulant': ('抗凝药', '抗凝血药', 'anticoagulant'),
    'antiplatelet': ('抗血小板药', '抗血小板', 'antiplatelet'),
    'glucocorticoid': ('糖皮质激素', '激素', 'glucocorticoid'),
    'immunosuppressant': ('免疫抑制剂', '免疫抑制药'),
    'traditional': ('中成药', '中药制剂'),
    'probiotic': ('益生菌', '微生态制剂'),
    'vitamin': ('维生素', 'vitamin'),
    'mineral': ('钙剂', '补钙药', '补钙', '钙补充', '电解质'),
    'antihypertensive': ('降压药', '抗高血压药'),
    'antidiabetic': ('降糖药', '抗糖尿病药', '胰岛素'),
    'antifungal': ('抗真菌药', 'antifungals'),
    'expectorant': ('祛痰药', '祛痰剂'),
    'hemostatic': ('止血药', '止血剂'),
    'antineoplastic': ('抗肿瘤药', '抗肿瘤药物'),
    'solvent': ('溶媒', '载体'),
    'contrast': ('造影剂', '造影药'),
    'disinfectant': ('消毒剂', '消毒药'),
    'bismuth': ('铋剂', 'bismuth'),
}
# Explicit host scope vocabulary. Keep navigation catalogues and compiled Skill
# dictionaries unchanged: their hashes participate in medication/package IDs.
SCOPE_CLASS_NAMES = {'vitamin': ('维生素D',)}
HEADINGS = {
    'Antibiotics': 'antibiotics', 'Antifungals': 'antifungal',
    'Antiplatelet / Anticoagulant': 'antithrombotic',
    'Statins / Lipid-lowering': 'lipid_lowering',
    'Antihypertensives: ACEi': 'antihypertensive',
    'Antihypertensives: ARB': 'antihypertensive',
    'Antihypertensives: CCB': 'antihypertensive',
    'Beta-blockers': 'antihypertensive', 'Diuretics': 'diuretic',
    'Cardiac': 'cardiac', 'Antidiabetics': 'antidiabetic',
    'PPI / GI': 'GI', 'NSAIDs / Analgesics': 'analgesic',
    'Corticosteroids / Immunosuppressants': 'immune',
    'CNS': 'CNS', 'Respiratory': 'respiratory',
    # "Other" is not a pharmacological class; never use it to exclude a drug.
}
PARENTS = {'antibiotic_hp': 'antibiotics', 'PPI': 'GI', 'P-CAB': 'GI', 'H2RA': 'GI',
           'bismuth': 'GI', 'NSAID': 'analgesic', 'glucocorticoid': 'immune',
           'immunosuppressant': 'immune', 'anticoagulant': 'antithrombotic',
           'antiplatelet': 'antithrombotic'}


def requirements(meta):
    text = meta.get('record_check_requirements') or meta.get('logic_notes') or meta.get('clinical_intent') or ''
    confirmed = re.search(r'【用户已确认的专业要求[^】]*】(.*?)【用户要求结束】', text, re.S)
    return confirmed[1].strip() if confirmed else text.strip()


def _has(text, word):
    pattern = re.escape(word)
    if word.isascii():
        pattern = r'(?<![a-zA-Z0-9])' + pattern + r'(?![a-zA-Z0-9])'
    return bool(re.search(pattern, text, re.I))


def class_labels(cls):
    return (cls[8:],) if cls.startswith('literal:') else LABELS.get(cls, ())


def scope_classes(text):
    """Extract the explicit review subject, not drugs mentioned as context.

    Broad/all-medication reviews, exclusions and unclear prose stay undetermined.
    The leading subject or an explicit scope clause is required; no model call.
    """
    if re.search(r'全部用药|所有药|所有用药|全药|所有类别|各类药|通用用药', text):
        return []
    explicit = re.search(r'(?:检查范围|检查对象|仅检查|只检查|仅针对|只针对)\s*[：:]?\s*([^。；\n]+)', text)
    subject = explicit[1] if explicit else re.split(r'[。；\n]', text, maxsplit=1)[0]
    # A secondary interaction/example clause is not the review subject.
    subject = re.split(r'相互作用|合并|联用|例如|注意|关注|包括以下检查', subject, maxsplit=1)[0]
    found = []
    for cls, labels in LABELS.items():
        if any(_has(subject, w) and not re.search(r'(?:不检查|不包括|不包含|排除|除外)\s*' + re.escape(w), subject, re.I) for w in labels):
            found.append(cls)
    if found:
        return sorted(set(found))
    # An explicitly named, unclassified category still has a requirement.
    # It permits a reasoned model scope decision; it cannot prove host out.
    match = re.search(r'(?:仅检查|只检查|检查(?:范围|对象)?|针对)\s*[：:]?\s*([\u4e00-\u9fff]{2,16}?(?:类药物|药物|抑制剂|拮抗剂|阻滞剂|药))', subject)
    if not match:
        match = re.match(r'([\u4e00-\u9fff]{2,12}?(?:类药物|药物|抑制剂|拮抗剂|阻滞剂|药))', subject)
    if match and not re.search(r'不检查|不包括|不包含|排除|除外|未知|通用|合理用药|专业要求', subject):
        return ['literal:' + match[1]]
    return []


def _key(value):
    value = unicodedata.normalize('NFKC', str(value or ''))
    # Administrative labels can be removed. Parenthetical ingredients cannot:
    # dropping them could turn an unclassified compound into a false exclusion.
    value = re.sub(r'[（(](?:国采|集采|基药|非基药|自备|自备药)[）)]', '', value)
    return re.sub(r'\s+', '', value).lower()


@lru_cache(maxsize=1)
def assets():
    names = {}
    def add(name, cls, source):
        names.setdefault(_key(name), set()).add((cls, source))
    classes = json.loads((CLINICAL / 'drug_classes.json').read_text())['classes']
    for cls, value in classes.items():
        if cls == 'interaction_watchlist':
            continue  # Clinical purpose is not a drug class.
        for name in [*value.get('aliases', []), *value.get('canonical_aliases', {})]:
            if name not in LABELS.get(cls, ()):
                add(name, PARENTS.get(cls, cls) if cls == 'antibiotic_hp' else cls, 'clinical_dictionaries/drug_classes.json:' + cls)
    for entry in json.loads((CLINICAL / 'drug_master.json').read_text())['entries']:
        if entry['class_id'] == 'interaction_watchlist':
            continue
        for name in [entry['canonical_name'], *entry.get('aliases', []), *entry.get('brand_names', [])]:
            add(name, entry['class_id'], 'clinical_dictionaries/drug_master.json:' + entry['entry_id'])
    for cls, entries in SCOPE_CLASS_NAMES.items():
        for name in entries:
            add(name, cls, 'material_blocks.scope:SCOPE_CLASS_NAMES.' + cls)
    heading = None
    for line in (RESOURCES / 'drug_names.txt').read_text().splitlines():
        match = re.fullmatch(r'# --- (.+) ---', line)
        if match:
            heading = HEADINGS.get(match[1])
        elif line.startswith('# auto-merged'):
            heading = None
        elif line.strip() and not line.startswith('#') and heading:
            add(line, heading, 'drug_names.txt:' + heading)
    # Alias-only entries inherit a class only from a classified canonical name.
    for line in (RESOURCES / 'drug_aliases.txt').read_text().splitlines():
        if '|' in line and not line.startswith('#'):
            alias, canonical = line.split('|', 1)
            if _key(canonical) in names:
                names.setdefault(_key(alias), set()).update(names[_key(canonical)])
    return names


def _ancestors(cls):
    result = {cls}
    while cls in PARENTS:
        cls = PARENTS[cls]
        result.add(cls)
    return result


def relation(classes, target):
    if any(t in _ancestors(c) for c in classes for t in target):
        return 'in_scope'
    if any(c in _ancestors(t) and c != t for c in classes for t in target):
        return 'undetermined'  # A broad GI label cannot exclude or prove PPI.
    return 'outside_scope'


def screen(name, text):
    target = scope_classes(text)
    excerpt = '、'.join(next(w for w in class_labels(c) if _has(text, w)) for c in target)
    base = dict(requirement=excerpt, requirement_hash=hashlib.sha256(text.encode()).hexdigest(),
                scope_classes=target, rule_source='material_blocks.scope:v1 existing class assets')
    if not target:
        return dict(status='undetermined', reason='需求范围未明确或类别未收录', **base)
    if any(c.startswith('literal:') for c in target):
        return dict(status='undetermined', reason='已抽取需求药类，但现有类别资产无法映射，需模型或药师复核', **base)
    key = _key(name)
    matches = assets().get(key)
    if not matches:
        # Dosage form/salt wrappers are lexical; unmatched compound ingredients
        # remain unknown. No prefix (e.g. head-ceph-) implies a clinical class.
        core = re.sub(r'^(?:注射用|复方)', '', key)
        core = re.sub(r'(?:肠溶|缓释|分散|口崩)?(?:片|胶囊|颗粒|散剂|散|滴剂|注射液|溶液|乳膏)$', '', core)
        core = re.sub(r'(?:琥珀酸钠|磷酸钠|钠|镁)$', '', core)
        matches = assets().get(core)
        if key.startswith('复方'):
            matches = None
    if not matches:
        return dict(status='undetermined', reason='药名未取得明确类别；药名收录不证明类别', **base)
    classes = sorted({c for c, _ in matches})
    status = relation(classes, target)
    return dict(status=status, category_code='outside_requirement', drug_classes=classes,
                class_sources=sorted({s for _, s in matches}),
                reason='需求范围：' + '、'.join(target) + '；资产药类：' + '、'.join(classes), **base)


def declared_classes(reason):
    """Current-drug assertions only, excluding questions/other-drug clauses."""
    def declared(word):
        for match in re.finditer(r'(?:为|属于|系|是|属)\s*(?:一种|一类|常用|口服|外用|局部|辅助|治疗性|活性|补充)?' + re.escape(word), reason, re.I):
            prefix = reason[max(0, match.start()-12):match.start()]
            if not re.search(r'是否|能否|可能|疑似|如果|假如|不能排除|合用|联用|其他药|另一药|患者|不是|不属于|(?:不|非)$', prefix):
                return True
        return False
    return {c for c, words in LABELS.items() if any(declared(w) for w in words)}


def model_outside(row, host):
    """Specific scope explanations are reviewable model judgements, not facts."""
    scope = host.get('scope_screen') or {}
    target = scope.get('scope_classes') or scope_classes(scope.get('requirement', ''))
    if scope.get('status') != 'undetermined' or not target:
        return False
    reason = row.get('reason', '').strip()
    if len(reason) < 8 or re.search(r'不确定.{0,8}(?:类别|范围)|无法确认.{0,8}(?:类别|范围)|可能.{0,8}(?:属于|抗菌)|不能排除|类别不明|不是非|不属于非', reason):
        return False
    explicit = any(re.search(r'(?:非|不是|不属于)[^。；，\n]{0,10}' + re.escape(label), reason, re.I)
                   for c in target for label in class_labels(c))
    explicit |= bool(re.search(r'(?:不在|不属于|超出|不属).{0,16}(?:需求|检查|专业|本次|本技能).{0,8}范围', reason))
    # A named alternative class is a specific explanation even if the model
    # put "not_checked" in every irrelevant dimension for missing class guidance.
    declared = declared_classes(reason)
    alternative = declared - set(target)
    target_assertion = bool(declared & set(target)) or any(re.search(r'(?:本药|该药)\s*(?:为|属于|是)\s*' + re.escape(w), reason)
                           for c in target for w in class_labels(c))
    classified = (bool(alternative) and not target_assertion and not any(c.startswith('literal:') for c in target)
                  and relation(alternative, target) == 'outside_scope')
    return (explicit and not target_assertion) or classified


def exemption(row, host):
    scope = host.get('scope_screen') or {}
    if scope.get('status') == 'outside_scope':
        return dict(verdict='not_applicable', category_code=scope['category_code'], reason=scope['reason'],
                    scope_decision=dict(source='host_assets', **scope))
    dimensions = row.get('dimensions') if isinstance(row.get('dimensions'), dict) else {}
    if (row.get('verdict') in ('not_applicable', 'not_checked') and model_outside(row, host)
            and not any(isinstance(v, dict) and (str(v.get('verdict', '')).startswith('issue:') or v.get('verdict') == 'checked')
                        for v in dimensions.values())):
        return dict(verdict='not_applicable', category_code='outside_requirement', reason=row['reason'],
                    scope_decision=dict(source='model_reason', requirement=scope['requirement'],
                                        requirement_hash=scope.get('requirement_hash'),
                                        reason=row['reason'], pharmacist_review_required=True))
    return None


def classification_vocabulary():
    """Model-facing names from the same class assets used by relation()."""
    return {c: words[0] for c, words in LABELS.items()}


def _structured_decision(row, scope):
    classification = row['drug_classification']
    # Invalid new data must not fall back to interpreting a legacy reason.
    if not isinstance(classification, dict):
        classification = {}
    target = scope.get('scope_classes') or []
    names = classification.get('classes') or []
    classes = set()
    vocabulary = set(LABELS) | set(PARENTS) | set(PARENTS.values()) | set(HEADINGS.values())
    mapped = classification.get('status') == 'known' and isinstance(names, list) and bool(names)
    for name in names if isinstance(names, list) else []:
        if not isinstance(name, str) or not name.strip():
            mapped = False
            continue
        # No drug-name dictionary or inference from free-text reason. The
        # existing assertion parser accepts class labels with suffixes, e.g.
        # 钙补充剂, while canonical IDs also cover the existing parent classes.
        resolved = {name} if name in vocabulary else declared_classes('本药为' + name)
        if name not in vocabulary:
            # A compound label must retain every recognised class, including
            # a target named after an alternative (中成药及抗菌药物).
            resolved |= {c for c, words in LABELS.items() if any(_has(name, w) for w in words)}
        if not resolved:
            mapped = False
        classes.update(resolved)
    status = scope.get('status')
    # Any positive match protects the target even if another class is absent
    # from our partial vocabulary. Literal requirements use their own name.
    target_match = bool(target) and (relation(classes, target) == 'in_scope' or any(
        _has(name, label) for name in names if isinstance(name, str)
        for c in target for label in class_labels(c)))
    answer = classification.get('in_requirement')
    if status == 'in_scope' or target_match:
        resolved_relation = 'in_scope'
    elif target and classification.get('status') == 'known' and answer in ('yes', 'no'):
        resolved_relation = 'in_scope' if answer == 'yes' else 'outside_scope'
    elif mapped and target and not any(c.startswith('literal:') for c in target):
        # Compatibility for classifications produced before in_requirement.
        resolved_relation = relation(classes, target)
    else:
        resolved_relation = 'undetermined'
    metadata = dict(source='model_classification', requirement=scope.get('requirement'),
        requirement_hash=scope.get('requirement_hash'), drug_classes=sorted(classes),
        relation=resolved_relation, pharmacist_review_required=True)
    if answer is not None:
        metadata['in_requirement'] = answer
    dimensions = row.get('dimensions') if isinstance(row.get('dimensions'), dict) else {}
    clinically_judged = str(row.get('verdict', '')).startswith('issue:') or any(
        isinstance(d, dict) and (d.get('verdict') == 'checked' or str(d.get('verdict', '')).startswith('issue:'))
        for d in dimensions.values())
    reason = row.get('reason') or '模型未说明检查原因'
    metadata['reason'] = reason
    if status == 'outside_scope' and resolved_relation != 'in_scope' and not clinically_judged:
        return exemption({}, dict(scope_screen=scope))
    if resolved_relation == 'outside_scope' and not clinically_judged:
        return dict(verdict='not_applicable', category_code='outside_requirement',
            reason='模型判断类别：' + '、'.join(names) + '；不属于本次需求范围。' + reason, scope_decision=metadata)
    if (classification.get('status') == 'unknown' and names == [] and status == 'undetermined'
            and target and not clinically_judged):
        return dict(verdict='class_confirmation_required', reason=reason, scope_decision=metadata)
    # Known in-scope / unmappable classes proceed through the normal clinical
    # gate. A missing class mapping is not a declaration of an unknown drug.
    verdict = row.get('verdict', 'not_checked')
    if verdict in ('not_applicable', 'class_confirmation_required') or (
            resolved_relation != 'in_scope' and not clinically_judged):
        verdict = 'not_checked'
        reason = ('类别属于需求范围，仍须完成正常检查；' if resolved_relation == 'in_scope'
                  else '类别与需求范围的关系未确认，仍须检查；') + reason
    return dict(verdict=verdict, reason=reason, scope_decision=metadata)


def decision(row, host):
    """Scope judgement precedes clinical checking; unknown class is separate."""
    scope = host.get('scope_screen') or {}
    if 'drug_classification' in row:
        return _structured_decision(row, scope)
    classification = classify_unchecked_reason(row)
    if (scope.get('status') == 'undetermined' and row.get('verdict') == 'not_checked'
            and (classification['category'] == 'material_missing'
                 or classification.get('rule') == 'record_evidence_gap')):
        return None  # An alternative-class assertion cannot erase missing delivery.
    exempt = exemption(row, host)
    if exempt:
        return exempt
    reason = row.get('reason', '').strip()
    dimensions = row.get('dimensions') if isinstance(row.get('dimensions'), dict) else {}
    if (scope.get('status') != 'undetermined' or not scope.get('scope_classes') or not reason
            or row.get('verdict') not in ('not_checked', 'class_confirmation_required')
            or classification['category'] != 'scope_uncertain'
            or relation(declared_classes(reason), scope['scope_classes']) == 'in_scope'
            or any(isinstance(d, dict) and (d.get('verdict') == 'checked' or str(d.get('verdict', '')).startswith('issue:')) for d in dimensions.values())):
        return None
    return dict(verdict='class_confirmation_required', reason=reason,
        scope_decision=dict(source='model_unresolved', requirement=scope.get('requirement'),
            requirement_hash=scope.get('requirement_hash'), reason=reason,
            reason_classification=classification,
            pharmacist_review_required=True))


def classify_unchecked_reason(row):
    """Classify explicit propositions; uncertainty/mixed causes fail closed.

    The host scope state is checked separately by decision(). A copied screen
    code or a KB miss alone is not a category judgement. A clinical dimension's
    structured basis gap is never treated as an incidental search miss.
    """
    reason = row.get('reason', '')
    if not isinstance(reason, str):
        return dict(category='unknown', rule='reason_ambiguous')
    dimensions = row.get('dimensions') or {}
    if not isinstance(dimensions, dict) or any(not isinstance(d, dict) for d in dimensions.values()):
        return dict(category='unknown', rule='dimensions_ambiguous')
    if any(not isinstance(d.get(k, ''), str) for d in dimensions.values() for k in ('reason', 'basis_not_found')):
        return dict(category='unknown', rule='dimension_reason_ambiguous')
    if any(isinstance(d, dict) and d.get('basis_not_found', '').strip() for d in dimensions.values()):
        return dict(category='evidence_missing', rule='dimension_basis_gap')
    texts = [reason, *(d.get('reason', '') for d in dimensions.values() if isinstance(d, dict))]
    combined = '；'.join(texts)
    missing = r'缺少|缺失|缺乏|未(?:交付|提供|记录|返回|取得)|不完整'
    # Subject/cause relationships, not a bag of words: actual patient material,
    # original evidence, or a specific clinical-check basis is an independent gap.
    patient = r'材料|原文|病历|医嘱|执行记录|患者(?:体重|年龄)|体重|肝肾功能|切皮时间|给药时间'
    if re.search(r'(?:' + patient + r').{0,12}(?:' + missing + r')|(?:' + missing + r').{0,12}(?:' + patient + r')', combined):
        return dict(category='material_missing', rule='patient_material_gap')
    if re.search(r'(?:证据).{0,8}(?:' + missing + r')|(?:' + missing + r').{0,8}证据', combined):
        return dict(category='evidence_missing', rule='record_evidence_gap')
    clinical = r'剂量|频次|疗程|时机|适应证|禁忌|相互作用|单次用量'
    if re.search(r'(?:' + clinical + r').{0,12}(?:依据|标准|资料).{0,8}(?:' + missing + r')'
                 r'|(?:' + missing + r').{0,16}(?:' + clinical + r').{0,8}(?:依据|标准|资料)', combined):
        return dict(category='evidence_missing', rule='clinical_basis_gap')
    if re.search(r'(?:无法|不能).{0,8}(?:核对|检查|判断).{0,8}(?:' + clinical + r')', combined) and re.search(r'依据.{0,6}(?:缺失|不足|缺少)|缺(?:少|乏)?依据', combined):
        return dict(category='evidence_missing', rule='clinical_check_without_basis')
    if any(d.get('verdict') == 'not_checked' and classify_unchecked_reason(
            dict(reason=d.get('reason', '')))['category'] != 'scope_uncertain' for d in dimensions.values()):
        return dict(category='unknown', rule='independent_unchecked_dimension')
    if re.search(r'原因.{0,8}(?:不清楚|不明|不确定)|无法.{0,6}说明|结论冲突|校验未通过', combined):
        return dict(category='unknown', rule='cause_ambiguous')
    if re.search(r'(?:并非|不是|非因|不因).{0,6}类别|类别.{0,4}(?:并非|不是)', reason):
        return dict(category='unknown', rule='negated_scope_cause')
    uncertain = bool(re.search(
        r'类别.{0,6}(?:未确认|未确定|不明|未知|不确定|无法|不能)'
        r'|(?:检查|需求|用药)?范围.{0,4}(?:不确定|未确认|未确定|不明)'
        r'|(?:无法|不能|未能).{0,8}(?:判断|确定|识别|确认).{0,4}(?:药物|药名)?类别'
        r'|(?:无法|不能|需药师|需人工).{0,8}(?:判定|判断|确认).{0,6}是否.{0,12}(?:范围|药物|药)', reason))
    for clause in re.split(r'[；;。，,\n]', combined):
        if re.search(missing, clause) and not re.search(r'类别|范围|知识库|条款', clause):
            return dict(category='unknown', rule='unclassified_missing_cause')
    if uncertain or row.get('verdict') == 'class_confirmation_required':
        return dict(category='scope_uncertain', rule='explicit_scope_question',
                    incidental_kb_miss=bool(re.search(r'知识库|条款', reason)))
    return dict(category='unknown', rule='no_explicit_scope_cause')


def _no_object_issue(issue, targets):
    """Positive no-object/dependent-check propositions, not a blacklist."""
    problem = issue.get('problem', '')
    text = ' '.join(issue.get(k, '') for k in ('problem', 'trigger', 'reasoning'))
    if re.search(r'应(?:当)?(?:使用|给予)|漏用|有.{0,6}指征|未予预防|遗漏.{0,6}预防', text):
        return None  # Actual treatment obligations/compound clinical allegations.
    for clause in re.findall(r'(?:但|然而)([^。；\n]+)', problem):
        if not re.search(r'已交付.{0,12}(?:清单|材料).{0,8}(?:仅含|仅有|未包含)', clause):
            return None  # Only an explicit delivered-list explanation is harmless.
    # Negation and target class in one clause; the words between them (e.g.
    # 任何/围手术期/预防用) are free phrasing, not a fixed filler list.
    absence = any(re.search(r'(?:未(?:能)?(?:识别|使用|记录|标明|找到|发现|见|提供|检出|包含|应用)|没有|无(?!法))'
                            r'[^，,。；;：:\n]{0,16}?' + re.escape(w), clause, re.I)
                  for clause in re.split(r'[，,。；;\n]', problem)
                  for c in targets for w in class_labels(c))
    if absence:
        return dict(category='no_object', rule='explicit_target_absence')
    # A missing dependency is explanatory only when there is no medication to
    # which this check can apply. Other patient-data/diagnosis problems stay put.
    dependencies = (
        (r'体重|年龄', r'剂量|单次用量'),
        (r'切皮时间|手术(?:关键)?时间(?:信息)?|给药时间', r'(?:给药|用药)时机|术中追加|疗程'),
        (r'切口类型|切口类别', r'预防用药|适应证|疗程'),
    )
    for field, check in dependencies:
        gap = re.search(r'(?:' + field + r').{0,16}(?:未.{0,8}(?:记录|提供|明确)|缺失)'
                        r'|(?:未提供|未记录|缺少|缺失).{0,8}(?:' + field + r')', problem)
        if gap and re.search(check, text) and re.search(r'无法|不能|缺少|缺乏', text):
            return dict(category='no_object_dependency', rule='medication_check_dependency',
                check_types=sorted(set(re.findall(check, text))))
    return None


def _issue_drug_entries(issue, report, universe):
    """Resolve drug facts exactly; None means a binding remains ambiguous."""
    ids = set(issue.get('fact_ids', []))
    from app.services.patient_record_result_contract import TOKEN, ISSUE_FIELDS
    ids.update(m[2] for field in ISSUE_FIELDS for m in TOKEN.finditer(issue.get(field, '')) if m[1] == 'fact')
    def entries(fid):
        return {key for key in universe if fid in (key, 'm_' + key)
                or re.fullmatch(r'b[1-9][0-9]*_m_' + re.escape(key), fid)}
    linked = {key for fid in ids for key in entries(fid)}
    facts = {f['fact_id']: f for f in report.get('facts', [])}
    # An unknown fact binding cannot establish that no drug was referenced.
    if any(fid not in facts and not entries(fid) for fid in ids):
        return None
    for fid in ids & set(facts):
        fact = facts[fid]
        associated = entries(fid)
        values = fact.get('raw_fields', {})
        fields = ('name', 'drug', 'drug_name', 'medication', 'medication_name')
        for key, entry in universe.items():
            if any(values.get(field) in (entry.get('name'), entry.get('name_raw'))
                   for field in fields if values.get(field)):
                associated.add(key)
        if any(values.get(field) and not any(values[field] in (e.get('name'), e.get('name_raw'))
               for e in universe.values()) for field in fields[1:]):
            return None
        if fact.get('dimension') in ('medication', 'medication_order', 'discharge_medication') and not associated:
            return None
        linked.update(associated)
    return linked


def summarize(report, delivery):
    """Conclude N/A only after the entire frozen ledger has scope decisions.

    Absence is explanatory text, never a medication problem. Actual allegations
    of an omitted indicated treatment remain issues for pharmacist review.
    """
    universe = getattr(delivery, 'scope_universe', delivery.expected)
    rows = report['ledger']
    in_scope = {key for key, e in universe.items() if (e.get('scope_screen') or {}).get('status') == 'in_scope'}
    if (not universe or not delivery.expected_complete or in_scope or
            {r['entry_id'] for r in rows} != set(universe) or
            any(r['verdict'] not in ('not_applicable', 'class_confirmation_required')
                or any(d.get('verdict') in ('checked', 'not_checked') or str(d.get('verdict', '')).startswith('issue:')
                       for d in r.get('dimensions', {}).values()) for r in rows)):
        # Host assets can be partial: actual clinical ledger judgements/gaps
        # cannot be relabelled as an encounter with no check objects.
        return
    targets = {c for e in universe.values() for c in (e.get('scope_screen') or {}).get('scope_classes', [])}
    if not targets:
        return
    removed, kept = [], []
    for issue in report['issues']:
        classification = _no_object_issue(issue, targets)
        linked = _issue_drug_entries(issue, report, universe)
        if classification and linked is not None and not (linked & in_scope):
            removed.append(dict(issue=issue, reason_classification=classification,
                host_in_scope_count=0, referenced_drug_entry_ids=sorted(linked)))
        else:
            kept.append(issue)
    numbering = {i['issue_id']: f'I{n+1}' for n, i in enumerate(kept)}
    report['issues'] = [{**i, 'issue_id': f'I{n+1}'} for n, i in enumerate(kept)]
    for row in rows:
        for value in [row, *row.get('dimensions', {}).values()]:
            state = value.get('verdict', '')
            if state.startswith('issue:') and state[6:] in numbering:
                value['verdict'] = 'issue:' + numbering[state[6:]]
            if value.get('reason'):
                value['reason'] = re.sub(r'\bI[1-9][0-9]*\b',
                    lambda m: numbering.get(m[0], m[0]), value['reason'])
    notes = report.setdefault('summary_notes', []) if removed else report.get('summary_notes', [])
    notes.extend(n for n in removed if n not in notes)
    if all(r['verdict'] in ('not_applicable', 'class_confirmation_required') for r in rows):
        pending = sum(r['verdict'] == 'class_confirmation_required' for r in rows)
        report['scope_summary'] = dict(status='class_confirmation_required' if pending else 'not_applicable',
            text=('已确认范围内用药为0；药物类别待人工确认；'
                  '若下列待确认药物属于抗菌药物/需求范围，需重新检查') if pending else '无相关用药/不适用',
            scope_classes=sorted(targets), count=len(rows), in_scope_count=0,
            class_confirmation_entry_ids=[r['entry_id'] for r in rows if r['verdict'] == 'class_confirmation_required'],
            class_confirmation_count=pending, absence_issue_count=len(notes),
            pharmacist_review_required=bool(pending) or any(r.get('scope_decision', {}).get('pharmacist_review_required') for r in rows))
    else:
        report.pop('scope_summary', None)
    report['unreferenced_issue_count'] = sum(i.get('prose_check') == 'unreferenced_mentions' for i in kept)
    statuses = {i.get('basis_status', 'not_found') for i in kept}
    report['basis_status'] = 'unverified' if 'unverified' in statuses or len(statuses) > 1 else next(iter(statuses), 'not_found')
