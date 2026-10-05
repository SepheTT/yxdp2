"""PPI v3 input/output control. Host facts and current item deliveries only."""
from app.services.ppi_review_content import content_at_least
from copy import deepcopy
from difflib import SequenceMatcher
import json
import unicodedata

# A shared 24-character clinical clause, covering >=80% of the quote, tolerates
# small OCR/format variations without accepting a generic drug/disease name.
COMMON_QUOTE_MIN_CHARS = 24
COMMON_QUOTE_MIN_RATIO = .8
# Abbreviated table/list quotes may omit source words, but must not add any:
# require full quote coverage by substantial, ordered exact fragments.
ORDERED_QUOTE_MIN_FRAGMENT_CHARS = 12


def normalized_quote(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text)
                   if not c.isspace() and not unicodedata.category(c).startswith('P'))


def match_delivered_quote(quote, text):
    """Return actual delivered text, never an undelivered model suffix."""
    q, t = normalized_quote(quote), normalized_quote(text)
    if not q:
        return None
    start = t.find(q)
    size = len(q)
    mode = 'normalized'
    if start < 0:
        matcher = SequenceMatcher(None, q, t, autojunk=False)
        blocks = [m for m in matcher.get_matching_blocks() if m.size]
        if (len(q) >= COMMON_QUOTE_MIN_CHARS and len(blocks) > 1
                and sum(m.size for m in blocks) == len(q)
                and all(m.size >= ORDERED_QUOTE_MIN_FRAGMENT_CHARS for m in blocks)):
            # Return the entire delivered span, restoring omitted qualifiers
            # and list entries instead of publishing the model's abbreviation.
            start = blocks[0].b
            size = blocks[-1].b + blocks[-1].size - start
            mode = 'ordered_fragments'
        else:
            match = matcher.find_longest_match()
            if match.size < COMMON_QUOTE_MIN_CHARS or match.size / len(q) < COMMON_QUOTE_MIN_RATIO:
                return None
            start, size, mode = match.b, match.size, 'common_fragment'
    # Map normalized offsets back to the original delivery, keeping punctuation.
    offsets = []
    for i, c in enumerate(text):
        offsets.extend([i] * len(normalized_quote(c)))
    if start + size > len(offsets):
        return None
    return text[offsets[start]:offsets[start + size - 1] + 1], mode


class _RepairedResult(dict):
    """In-process host audit markers; model JSON cannot mint these markers."""
    def __init__(self, value, flags):
        super().__init__(value)
        self.io_repairs = flags


def repair_result_structure(result, prescription=None):
    """Safe syntactic repairs only; missing clinical decisions remain unassessed."""
    if not isinstance(result, dict):
        return result
    flags = list(result.io_repairs) if isinstance(result, _RepairedResult) else []
    value = deepcopy(result)
    if 'checks' not in value and isinstance(value.get('checks_json'), str):
        try:
            value['checks'] = json.loads(value['checks_json'])
            flags.append('checks_json_decoded')
        except (ValueError, RecursionError):
            flags.append('unusable_checks_json_ignored')
    if not isinstance(value.get('checks'), list):
        value['checks'] = []
        flags.append('checks_container_unavailable')
    from app.services.ppi_review_content import load_content
    from app.services.table_review_result_contract import CHECK_FIELDS, VERDICTS, ASSESSABILITIES
    keys = {c['check_key'] for c in load_content()['checks']}
    aliases = {'reasonable': '合理', 'appropriate': '合理', 'unreasonable': '不合理',
               'inappropriate': '不合理', 'manual': '需人工', 'needs_manual': '需人工',
               '需人工审核': '需人工', '需人工复核': '需人工', '需要人工': '需人工'}
    assessments = {'assessed': 'checked', '已检查': 'checked', '缺失': 'missing',
                   '不适用': 'not_applicable', '未检查': 'not_checked'}
    checks, seen = [], set()
    for raw in value['checks']:
        if not isinstance(raw, dict):
            flags.append('non_object_check_ignored')
            continue
        key = str(raw.get('check_key', '')).strip().casefold()
        if key not in keys:
            flags.append('unknown_check_ignored')
            continue
        c = {k: deepcopy(v) for k,v in raw.items() if k in CHECK_FIELDS}
        local = []
        if set(raw) - CHECK_FIELDS: local.append('extra_fields_removed')
        if c.get('check_key') != key: local.append('check_key_normalized')
        c['check_key'] = key
        if c.get('issue_type', key) != key: local.append('issue_type_repaired')
        c['issue_type'] = key
        original = c.get('verdict')
        verdict = original.strip().casefold() if isinstance(original, str) else ''
        verdict = aliases.get(verdict, verdict)
        if verdict not in VERDICTS:
            verdict = '需人工'  # no usable clinical decision, not a format gate
            local.append('decision_unavailable')
        if verdict != original: local.append('verdict_normalized')
        c['verdict'] = verdict
        assessment = c.get('assessability')
        assessment = assessment.strip().casefold() if isinstance(assessment, str) else ''
        assessment = assessments.get(assessment, assessment)
        if assessment not in ASSESSABILITIES:
            assessment = 'missing' if verdict == '需人工' else 'checked'
            local.append('assessability_defaulted')
        c['assessability'] = assessment
        for field in ('reason', 'recommendation', 'gap_reason'):
            if not isinstance(c.get(field), str):
                c[field] = ''
                local.append(field + '_ignored')
        # Fact references are optional model annotations, never verdict inputs.
        if not isinstance(c.get('fact_refs'), list): c['fact_refs'] = []
        if not isinstance(c.get('basis'), list):
            c['basis'] = [c['basis']] if isinstance(c.get('basis'), dict) else []
            local.append('basis_container_repaired')
        original = c.get('conflict', False)
        c['conflict'] = original is True or (isinstance(original, str) and original.casefold() == 'true')
        if not isinstance(original, bool): local.append('conflict_normalized')
        if prescription is not None:
            from app.services.table_review_result_contract import required_medication_ids
            required = sorted(required_medication_ids(prescription, key))
            if c.get('medication_ids') != required: local.append('medication_ids_repaired')
            c['medication_ids'] = required
        else:
            c.pop('medication_ids', None)
        if key in seen:
            previous = next(x for x in checks if x['check_key'] == key)
            if previous['verdict'] == c['verdict']:
                flags.append(key + ':identical_duplicate_removed')
                for claim in c['basis']:
                    if claim not in previous['basis']: previous['basis'].append(claim)
                continue
            # Conflicting duplicate decisions cannot be picked by list order.
            checks = [x for x in checks if x['check_key'] != key]
            c.update(verdict='需人工', assessability='not_checked', gap_reason='duplicate_check_ambiguous')
            local.append('duplicate_check_isolated')
        seen.add(key)
        checks.append(c)
        flags.extend(f'{key}:{f}' for f in local)
    if set(value) - {'item_key', 'checks', 'checks_json', '_io_repairs'}:
        flags.append('envelope_extra_fields_removed')
    return _RepairedResult({'checks': checks},
                           sorted(set(flags)))


def host_fact_display(prescription):
    """All relevant prescription fields, never a model-selected subset."""
    from app.services.table_review_result_contract import build_judgement_material
    material = build_judgement_material(prescription)
    return {'diagnoses': material['fields'].get('diagnoses', ''),
            'age': material['fields'].get('age', ''),
            'medications': [{'fields': deepcopy(d['fields']),
                             'supply_days': {k: deepcopy(v) for k, v in d['supply_days'].items()
                                             if k != 'input_refs'}} for d in material['medications']]}


def host_display_refs(prescription):
    # Compatibility for existing page/workbook fact rendering; no validation.
    from app.services.table_review_result_contract import build_judgement_material
    return list(build_judgement_material(prescription)['cell_refs'].values())


def host_conclusion_drafts(prescription, content, policy_facts, served):
    """Draft only rules whose required verdict is already host-determined."""
    import re
    drafts = {}
    policy = content['institution_policy']
    duration = policy_facts['duration_policy']
    risk = policy_facts.get('gastroprotection_risk')
    dose = policy_facts.get('dose_policy')
    if dose and dose['required_verdict'] and not policy_facts.get('lprd', {}).get('matched_diagnoses'):
        reasons = []
        for drug in dose['ppi_daily_doses']:
            source = drug['policy_basis']
            reasons.append(f"{drug['canonical_name']}每日总剂量{drug['daily_mg']} mg/d，"
                f"在低维持剂量{drug['low_maintenance_mg_per_day']}至标准剂量{drug['standard_mg_per_day']} mg/d范围内。"
                + (drug['initial_treatment_note'] + '。' if drug['initial_treatment_note'] else '') +
                f"依据：《{source['document_name'].removesuffix('.pdf')}》第{source['page_no']}页{source['table']}。")
        drafts['dose'] = dict(check_key='dose', issue_type='dose', assessability='checked',
            verdict='合理', reason='；'.join(reasons), recommendation='',
            medication_ids=[], fact_refs=[], basis=[], conflict=False,
            policy_basis=[deepcopy(d['policy_basis']) for d in dose['ppi_daily_doses']],
            determination_source='host_institution_reflux_dose_policy')
    def policy_basis(ids):
        entries = [e for e in policy.get('deterministic_evidence_queries', []) if e['id'] in ids]
        basis = []
        for entry in entries:
            found = [{'source_ref': ref, 'quote': text} for ref, texts in served.items()
                     for text, doc in texts if doc == entry['document_id'] and re.search(entry['passage_pattern'], text, re.I)]
            if not found:
                return []
            basis.extend(found)
        return basis
    risk_ids = []
    if risk:
        if risk['nsaid_present']:
            risk_ids += ['nsaid_risks'] if risk['nsaid_verdict'] == '合理' else ['nsaid_low_risk', 'nsaid_risks']
        if risk['oral_anticoagulant_present']:
            risk_ids += ['antithrombotic_risks', 'antithrombotic_ppi']
        if risk['required_verdict']:
            verdict = risk['required_verdict']
            drafts['gastroprotection'] = dict(check_key='gastroprotection', issue_type='gastroprotection',
                assessability='checked', verdict=verdict,
                reason='按机构口径与本处方记录内的宿主风险因素判断胃黏膜保护：' +
                    ('存在风险因素。' if verdict == '合理' else '无记录内风险因素；普通NSAIDs须为门诊短期用量，口服抗凝药按共识高风险条件排除。') +
                    '未记录不代表患者终生无病史；年龄边界按机构≥65岁，指南原文>65岁。',
                recommendation='由药师核实并调整处方。' if verdict == '不合理' else '',
                medication_ids=[], fact_refs=[], basis=policy_basis(risk_ids), conflict=False,
                determination_source='host_deterministic_rule')
    rules = []
    if policy_facts['required_verdict']:
        rules.append(('indication', policy['indication_list_pattern'], None,
            '按本次交付的治疗/预防指征清单核对：'
            + ('不确定诊断不能作为适应证；' if not content_at_least(content.get('content_version'), 7) and policy_facts['excluded_diagnoses'] else '')
            + ('明确否定诊断不成立；' if content_at_least(content.get('content_version'), 7) and policy_facts['excluded_diagnoses'] else '')
            + ('仅症状不能提升为疾病或功能性消化不良诊断；' if 'symptom_without_disease_indication' in policy_facts['triggered_rules'] else '')
            + ('PCI术后本处方无抗血小板药，PCI本身不构成适应证；' if 'pci_without_antiplatelet' in policy_facts['triggered_rules'] else '')
            + ('慢性肾功能不全/慢性肾脏病不等同于急性肾衰竭或肾脏替代治疗，不能单独成立预防指征；' if 'chronic_renal_not_sup' in policy_facts['triggered_rules'] else '')
            + ('本处方联用药物的记录内胃黏膜保护风险因素不满足机构预防口径；' if risk and risk['required_verdict'] == '不合理' else '')
            + '宿主未发现其他确定或未分类的可能适应证；已知无关共病不满足清单条件。'))
    if duration['required_verdict']:
        acute = duration['effective_classification'] == 'acute'
        rules.append(('duration', r'(?:第十九条|处方一般不得超过)[\s\S]*(?:7|七)日[\s\S]*(?:3|三)日' if acute
            else r'(?:溃疡|GERD|食管炎|反流)[\s\S]*(?:疗程|治疗)[\s\S]*周',
            content['prescription_quantity_basis']['navigation']['document_id'] if acute else None,
            f"宿主按确定诊断分类及供药计算输入核对：{'急性供药超过' + str(duration['outpatient_limit_days']) + '日' if acute else '供药超过适用疾病疗程上限'}。供药天数不等于既往累计疗程。"))
    for key, pattern, document, reason in rules:
        basis = [{'source_ref': ref, 'quote': text} for ref, texts in served.items()
                 for text, doc_id in texts if (document is None or doc_id == document) and re.search(pattern, text, re.I)]
        if key == 'indication' and risk:
            required_ids = (['renal_sup'] if 'chronic_renal_not_sup' in policy_facts['triggered_rules'] else []) + (risk_ids if risk['required_verdict'] == '不合理' else [])
            extra = policy_basis(required_ids)
            basis = basis + extra if not required_ids or extra else []
        drafts[key] = dict(check_key=key, issue_type=key, assessability='checked', verdict='不合理',
            reason=reason, recommendation='由药师核实并调整处方。', medication_ids=[],
            fact_refs=[], basis=basis, conflict=False,
            determination_source='host_deterministic_rule')
    gastritis = policy_facts.get('gastritis')
    if gastritis and gastritis['required_verdict']:
        verdict = gastritis['required_verdict']
        basis = policy_basis(['gastritis_indication'])
        if verdict == '合理':
            reason = policy['gastritis_policy']['condition_note'] + '。'
            if gastritis['unspecified_diagnoses']:
                reason += '胃炎未注明急慢性，按机构慢性胃炎口径。'
            if not basis:
                verdict = '需人工'
                reason += '缺本次交付的表16序号1原文，依据未核实。'
        elif gastritis['atrophic_diagnoses'] and not gastritis['chronic_diagnoses']:
            reason = '仅慢性萎缩性胃炎，无其他确定适应证；萎缩性胃炎常胃酸偏低，PPI需谨慎，交药师判断（机构口径）。'
        else:
            reason = ('儿童慢性胃炎需胃镜证实胃黏膜糜烂，处方表无胃镜信息，交药师核实。' if gastritis['pediatric']
                      else '年龄未知，不能确认适用成人症状推定口径或儿童胃镜要求，交药师核实。')
            basis = policy_basis(['gastritis_indication', 'gastritis_child_table16', 'gastritis_child_endoscopy']) if gastritis['pediatric'] else basis
        if basis:
            reason += '共识原文：' + basis[0]['quote']
        drafts['indication'] = dict(check_key='indication', issue_type='indication',
            assessability='checked', verdict=verdict, reason=reason,
            recommendation='由药师核实适应证。' if verdict == '需人工' else '',
            medication_ids=[], fact_refs=[], basis=basis, conflict=False,
            determination_source='host_institution_gastritis_policy')
    lprd = policy_facts.get('lprd')
    if content_at_least(content.get('content_version'), 10) and lprd and lprd['required_verdict']:
        basis = policy_basis(['lprd_treatment'])
        reasons = {
            'indication': '按机构口径，咽喉反流性疾病视为PPI治疗适应证，可疑/疑似按确诊；不因表1-1未列排除。',
            'dose': '按机构口径不抓用少；宿主计算口服PPI单次未超过表3-1标准剂量，同品种每日总量未超过其2倍。',
            'frequency': '按机构口径不抓频次不足；宿主计算同品种固定每日次数为1~2次且不超过共识推荐每日2次。餐前30~60 min服用仍须遵循共识。'}
        for key, verdict in [('indication', lprd['required_verdict']),
                             ('dose', lprd['dose_verdict']), ('frequency', lprd['frequency_verdict'])]:
            if not verdict:
                continue
            reason = reasons[key]
            reason += '共识原文：' + basis[0]['quote'] if basis else '缺本处方本次交付的共识6.3.1原文，依据未核实。'
            drafts[key] = dict(check_key=key, issue_type=key, assessability='checked',
                verdict=verdict if basis else '需人工', reason=reason,
                recommendation='' if basis else '由药师核实共识依据。',
                medication_ids=[], fact_refs=[], basis=basis, conflict=False,
                determination_source='host_institution_lprd_policy')
            if key == 'dose':
                drafts[key]['policy_basis'] = [deepcopy(d['policy_basis']) for d in lprd['ppi_daily_doses']]
    if content_at_least(content['checklist_version'].rsplit('/', 1)[-1], 5):
        if 'gastroprotection' in drafts:
            drafts['conditional_indication'] = deepcopy(drafts['gastroprotection'])
            drafts['conditional_indication'].update(check_key='conditional_indication', issue_type='conditional_indication')
        # Supply is only this prescription's quantity, never the total course.
        # Known PPI context plus computed supplies closes the quantity dimension;
        # the existing excess draft takes precedence, including its evidence gate.
        supplies = duration['ppi_supplies']
        if ('duration' not in drafts and duration['supply_upper_assessable']
                and supplies and all(s['supply_status'] == 'computed' for s in supplies)):
            drafts['duration'] = dict(check_key='duration', issue_type='duration',
                assessability='checked', verdict='合理',
                reason='宿主计算的本处方PPI供药未超过适用的用量/疗程上限。单张处方供药天数不等于实际服药或总疗程，短于推荐总疗程不构成疗程不足；需按疗程续方。',
                recommendation='需按疗程续方。', medication_ids=[], fact_refs=[], basis=[], conflict=False,
                determination_source='host_supply_upper_bound')
    return drafts


def required_policy_evidence(policy_facts, content):
    """Only retrieve the clauses needed by this prescription's policy branch."""
    risk = policy_facts['gastroprotection_risk']
    ids = set()
    if 'chronic_renal_not_sup' in policy_facts['triggered_rules']:
        ids.add('renal_sup')
    if risk['nsaid_present']:
        ids.update({'nsaid_low_risk', 'nsaid_risks'})
    if (risk.get('antithrombotic_present') if content_at_least(content.get('content_version'), 10)
            else risk['oral_anticoagulant_present']):
        ids.update({'antithrombotic_risks', 'antithrombotic_ppi'})
    gastritis = policy_facts.get('gastritis')
    if gastritis and gastritis['delivery_required']:
        ids.update({'gastritis_indication', 'gastritis_course'})
        ids.update('gastritis_dose_' + name for name in gastritis['ppi_names'])
        if gastritis['pediatric']:
            ids.update({'gastritis_child_table16', 'gastritis_child_endoscopy'})
    if content_at_least(content.get('content_version'), 10) and policy_facts.get('lprd', {}).get('matched_diagnoses'):
        ids.update({'lprd_treatment', 'lprd_trial', 'lprd_course'})
    return [e for e in content['institution_policy']['deterministic_evidence_queries'] if e['id'] in ids]


def policy_evidence_delivered(passages, entry):
    import re
    return any(p.get('document_id') == entry['document_id'] and
               re.search(entry['passage_pattern'], p.get('excerpt', ''), re.I) for p in passages)


def retrieve_policy_evidence(ctx, entry):
    """Existing canonical literal gateway, ACL and active version, like article 19."""
    from app.services.document_retrieval_gateway import (AuthorizationContext, RequestedScope,
        resolve_retrieval_scope, find_canonical_children_literal)
    from app.services.tool_runtime.kb_delivery import render_chunk, delivered_text
    document = entry['document_id']
    with ctx.conn_factory() as conn:
        scope = resolve_retrieval_scope(conn,
            AuthorizationContext(kind='skill_run', actor_user_id=ctx.user_id, persisted_run_id=ctx.parent_run_id),
            RequestedScope(requested_doc_ids=(document,)))
        exact = next((s for s in scope.canonical_scopes if s.doc_id == document), None)
        if exact is None:
            return []
        rows = find_canonical_children_literal(conn, resolved_scope=scope, exact_scope=exact,
            literal_keyword=entry['literal_keyword'], limit=8, ranking_query=entry['literal_keyword'])
        for row in rows:
            excerpt = delivered_text(render_chunk(row.get('evidence_text', '')))
            if not policy_evidence_delivered([dict(document_id=document, excerpt=excerpt, page_no=row['page_no'])], entry):
                continue
            receipt = ctx.registry.mint(document_id=document,
                document_name=scope.authoritative_doc_title(document), usage='formal_evidence',
                runtime_owner='workflow', chunk_id=row['kb_chunk_id'], page_no=row['page_no'],
                parse_run_id=exact.active_parse_run_id, projection_id=exact.active_projection_id,
                excerpt=excerpt, evidence_text_hash=row.get('evidence_text_hash'), origin_run_id=ctx.parent_run_id)
            return [dict(source_ref=receipt.source_ref, excerpt=excerpt,
                         doc_title=receipt.document_name, page_no=receipt.page_no)]
    return []


def article19_delivered(passages, document_id):
    import re
    return any(p.get('document_id', document_id) == document_id and re.search(
        r'(?:第十九条|处方一般不得超过)[\s\S]*(?:7|七)日[\s\S]*(?:3|三)日', p.get('excerpt', ''))
        for p in passages)


def retrieve_article19(ctx, document_id):
    """One deterministic literal find through the existing ACL/version gateway."""
    from app.services.document_retrieval_gateway import (AuthorizationContext, RequestedScope,
        resolve_retrieval_scope, find_canonical_children_literal)
    from app.services.tool_runtime.kb_delivery import render_chunk, delivered_text
    with ctx.conn_factory() as conn:
        scope = resolve_retrieval_scope(conn,
            AuthorizationContext(kind='skill_run', actor_user_id=ctx.user_id, persisted_run_id=ctx.parent_run_id),
            RequestedScope(requested_doc_ids=(document_id,)))
        exact = next((s for s in scope.canonical_scopes if s.doc_id == document_id), None)
        if exact is None:
            return []
        rows = find_canonical_children_literal(conn, resolved_scope=scope, exact_scope=exact,
            literal_keyword='第十九条', limit=8, ranking_query='七日 三日 用量')
        for row in rows:
            excerpt = delivered_text(render_chunk(row.get('evidence_text', '')))
            if not article19_delivered([{'excerpt': excerpt}], document_id):
                continue
            receipt = ctx.registry.mint(document_id=document_id,
                document_name=scope.authoritative_doc_title(document_id),
                usage='formal_evidence', runtime_owner='workflow', chunk_id=row['kb_chunk_id'],
                page_no=row['page_no'], parse_run_id=exact.active_parse_run_id,
                projection_id=exact.active_projection_id, excerpt=excerpt,
                evidence_text_hash=row.get('evidence_text_hash'), origin_run_id=ctx.parent_run_id)
            return [{'source_ref': receipt.source_ref, 'excerpt': excerpt,
                     'doc_title': receipt.document_name, 'page_no': receipt.page_no}]
    return []


def explicit_fact_conflicts(prescription, candidate, content):
    return sorted({d['code'] for d in explicit_fact_conflict_details(prescription, candidate, content)})


def explicit_fact_conflict_details(prescription, candidate, content, *, policy_facts=None):
    """Lexical assertion grammar + curated aliases; no semantic inference.

    Only affirmative current-prescription assertions in the reason are inspected.
    Guideline quotes, suggestions, conditions, negations and generic mentions
    are not assertions that a drug/diagnosis exists in this prescription.
    Unknown names are outside this detector's vocabulary, never guessed.
    """
    import re
    from app.services.ppi_review_content import CONTENT_ROOT, prescription_drug_classes, clinical_policy_facts
    root = CONTENT_ROOT.parents[1] / 'skills_runtime/prescription_review_engine/data/clinical_dictionaries'
    classes = json.loads((root / 'drug_classes.json').read_text())['classes']
    master = json.loads((root / 'drug_master.json').read_text())['entries']
    drug_groups = {}
    for category, payload in classes.items():
        drug_groups.setdefault('class:' + category, []).extend(
            [category, payload.get('display_name', '')] + payload.get('aliases', []) + list(payload.get('canonical_aliases', {})))
    for category, aliases in content['vocabulary']['classes'].items():
        for alias, canonical in aliases.items():
            drug_groups.setdefault('drug:' + canonical, []).extend([alias, canonical])
    for entry in master:
        name = entry['canonical_name']
        drug_groups.setdefault('drug:' + name, []).extend([name] + entry.get('aliases', []) + entry.get('brand_names', []))
    # Drug master identity supersedes a broad category for specific drug names.
    aliases = {a.casefold(): group for group, names in drug_groups.items() for a in names if a}
    def tokens(text):
        hits = []
        for alias, group in aliases.items():
            # One coordinate system for longest-match precedence; preserve
            # English word boundaries in dosage-form names like drug tablets.
            pattern = (r'(?<![a-z0-9])' + r'\s+'.join(re.escape(a) for a in alias.split()) + r'(?![a-z0-9])'
                       if alias.isascii() else r'\s*'.join(re.escape(c) for c in re.sub(r'\s+', '', alias)))
            hits.extend((m.start(), m.end(), group) for m in re.finditer(pattern, text.casefold()))
        return {g for start, end, g in hits if not any(s <= start and e >= end and e-s > end-start for s,e,_ in hits)}
    present_drugs = set().union(*(tokens(str(d['fields'].get('raw_name', ''))) for d in prescription['medications']))
    present_drugs.update('class:' + c for c in prescription_drug_classes(prescription))
    terms = content['institution_policy']['duration_classification']
    diagnosis_terms = set(terms['acute_terms'] + terms['chronic_terms'] + terms['non_indication_comorbidities'])
    concepts = json.loads((root / 'indication_concepts.json').read_text())['concepts']
    diagnosis_terms.update(t for c in concepts.values() for t in c.get('keywords', []))
    # Use the same certainty/negation interpretation as the selected host policy.
    # Raw cells with modifiers must not shadow shorter catalog disease identities.
    policy = policy_facts if policy_facts is not None else clinical_policy_facts(
        prescription, content.get('content_version', 'v3'))
    present_diagnosis_texts = (policy.get('certain_diagnoses', policy.get('eligible_diagnoses', []))
                              + policy.get('symptom_diagnoses', []))
    # Only disease concepts serve as diagnosis aliases; prophylaxis/risk
    # contexts are not diagnoses. This is the existing explicit vocabulary,
    # not an embedding match or model-generated equivalence.
    # Specific ulcer types precede the umbrella 'peptic ulcer': two distinct
    # diagnoses must not become aliases just because both are ulcers.
    disease_concepts = ['anastomotic_ulcer', 'duodenal_ulcer', 'gastric_ulcer', 'GERD',
        'erosive_esophagitis', 'gi_bleeding_or_ulcer_history', 'hp_eradication', 'maintenance_reflux',
        'pathologic_hypersecretion', 'reflux_esophagitis', 'symptomatic_gerd', 'upper_gi_bleeding', 'peptic_ulcer']
    diagnosis_aliases = {}
    for name in disease_concepts:
        for term in concepts[name].get('keywords', []):
            diagnosis_aliases.setdefault(term.casefold(), {name})
    def diagnosis_tokens(text):
        found = []
        for term in diagnosis_terms:
            token = term.casefold()
            pattern = r'(?<![a-z0-9])' + re.escape(token) + r'(?![a-z0-9])' if token.isascii() else re.escape(token)
            found.extend((m.start(), m.end(), token) for m in re.finditer(pattern, text.casefold()))
        longest = {t for start,end,t in found if not any(a <= start and b >= end and b-a > end-start for a,b,_ in found)}
        return set().union(*(diagnosis_aliases.get(t, {'literal:' + t}) for t in longest))
    present_diagnoses = set().union(*(diagnosis_tokens(d) for d in present_diagnosis_texts))
    details = []
    # Only the governed clause is compared. A risk-factor list or recommendation
    # is not an assertion of current use. A later negative clause cannot cancel
    # an earlier affirmative assertion (or make it consume the negative's names).
    clauses = re.split(r'[。；;\n，,]|(?:但是|然而|虽然|但)|(?:并且|且)(?=未|无|否认|不|建议|若|如果)',
                       candidate['reason'])
    for clause_index, clause in enumerate(clauses):
        if re.search(r'若|如果|建议|考虑|避免|核实|是否|可(?:以)?(?:使用|给予|联用)|指南|原文|不(?:存在|含|包含|合用|联用|使用|服用)|无|未|否认|排除|待排|可能|疑似|可疑', clause):
            continue
        drug = re.search(r'(?:(?:本处方|本方|处方中|本例|患者).{0,12}?(?:含有|包含|存在|开具|使用|服用|合用|联用|联合)|^\s*(?:合用|联用|联合使用|同时服用))(.+)', clause)
        if drug:
            for token in sorted(tokens(drug[1]) - present_drugs):
                details.append(dict(code='asserted_drug_absent_from_prescription',
                                    token=token, name=token.split(':', 1)[-1], clause_index=clause_index))
        diagnosis = re.search(r'(?:本处方|本例|患者|处方|诊断).{0,10}?(?:诊断为|诊断含|诊断包含|确诊|患有|伴有|合并|诊断[:：为])(.+)', clause)
        if diagnosis:
            # Keep each listed disease independent and use the same catalog
            # identities in assertions and host-normalized facts.
            for token in sorted(diagnosis_tokens(diagnosis[1]) - present_diagnoses):
                details.append(dict(code='asserted_diagnosis_absent_from_prescription',
                                    token=token, name=concepts[token]['keywords'][0] if token in concepts else token.split(':', 1)[-1],
                                    clause_index=clause_index))
    return details


def validate_io_result(prescription, model_result, *, output, run_id, registry,
                       deliveries, allowed_document_ids, content_version="v3"):
    """v3 has no cell binding gates. Only current delivery and host truth gate."""
    from app.services.ppi_review_content import load_content, clinical_policy_facts, host_not_applicable_checks
    from app.services.table_review_result_contract import (GuidelineDelivery, bind_guideline_delivery,
        TableReviewProtocolError, required_medication_ids, aggregate_prescription_verdict)
    content = load_content(content_version)
    model_result = repair_result_structure(model_result, prescription)
    if not isinstance(model_result, dict) or not isinstance(model_result.get('checks'), list):
        raise TableReviewProtocolError('result_envelope_invalid')
    repairs = getattr(model_result, 'io_repairs', [])
    output.update(io_control_version='ppi-io-control/' + content_version if content_at_least(content_version, 4) else 'ppi-io-control/v3-r2', io_repairs=repairs,
                  host_facts=host_fact_display(prescription))
    policy = clinical_policy_facts(prescription, content_version)
    output['institution_policy_facts'] = policy
    served, citation_refs = {}, {}
    for delivery in deliveries:
        if not isinstance(delivery, GuidelineDelivery):
            raise TableReviewProtocolError('delivery_must_be_host_bound')
        try:
            checked = bind_guideline_delivery(registry=registry, run_id=run_id,
                item_key=prescription['item_key'], source_ref=delivery.source_ref,
                delivered_text=delivery.text, allowed_document_ids=allowed_document_ids,
                citation_id=delivery.citation_id)
        except TableReviewProtocolError:
            continue
        if checked == delivery:
            served.setdefault(delivery.source_ref, []).append(delivery.text)
            if delivery.citation_id:
                citation_refs.setdefault(delivery.citation_id, set()).add(delivery.source_ref)
    drafts = host_conclusion_drafts(prescription, content, policy,
        {r: [(t, registry.get(r).document_id) for t in texts] for r, texts in served.items()})
    by_key = {c['check_key']: c for c in model_result['checks']}
    host_na = host_not_applicable_checks(prescription, content_version=content_version)
    display_refs = host_display_refs(prescription)
    for specification in content['checks']:
        key = specification['check_key']
        candidate = by_key.get(key)
        fact_details = explicit_fact_conflict_details(prescription, candidate, content,
            policy_facts=policy) if candidate else []
        conflicts = sorted({d['code'] for d in fact_details})
        policy_conflicts = host_policy_conflicts(candidate, policy) if candidate else []
        if key in drafts:
            draft = drafts[key]
            draft['model_host_conflict'] = bool(candidate and (candidate['verdict'] != draft['verdict'] or candidate.get('conflict') or conflicts or policy_conflicts))
            draft['model_verdict'] = candidate['verdict'] if candidate else None
            draft['model_fact_conflicts'] = conflicts
            draft['model_policy_conflicts'] = policy_conflicts
            # Model supplement cannot replace deterministic host facts/reasons.
            candidate = draft
            repairs.append(key + ':host_deterministic_draft_applied')
            conflicts = []
            fact_details = []
        elif key in host_na:
            na = host_na[key]
            output['checks'].append(dict(check_key=key, issue_type=key,
                assessability='not_applicable', verdict='合理', recommendation='',
                medication_ids=sorted(required_medication_ids(prescription, key)),
                reason=na['reason'], determination_source=na['determination_source'],
                model_host_conflict=bool(candidate and candidate['verdict'] != '合理'),
                model_fact_conflicts=conflicts, model_policy_conflicts=policy_conflicts, fact_refs=deepcopy(display_refs),
                host_facts=deepcopy(output['host_facts']), basis=[], basis_status='未引用指南',
                gap_reasons=[]))
            continue
        if candidate is None:
            candidate = dict(check_key=key, verdict='需人工', assessability='not_checked',
                reason='该维度未获得模型判断', recommendation='', basis=[], gap_reason='')
            repairs.append(key + ':missing_dimension_isolated')
        if policy_conflicts and key not in drafts:
            candidate = deepcopy(candidate)
            candidate['model_policy_conflicts'] = policy_conflicts
            candidate['model_host_conflict'] = True
            candidate['reason'] = '模型事实陈述与宿主不一致，以宿主附列的供药天数、分类和确定诊断为准。'
        # A lexical mention is not proof of a fabricated prescription fact.
        # Keep them reviewable as notes, never override a clinical decision.
        # Deterministic host policy and delivered-evidence gates remain separate.
        reasons = []
        basis, check_repairs = [], []
        for claim in candidate.get('basis', []):
            if not isinstance(claim, dict) or not isinstance(claim.get('quote'), str):
                check_repairs.append('invalid_basis_ignored')
                continue
            ref = claim.get('source_ref')
            ref = ref.strip() if isinstance(ref, str) else ''
            mapped = citation_refs.get(ref, set())
            if len(mapped) == 1: ref = next(iter(mapped))
            matched = next((m for t in served.get(ref, []) if (m := match_delivered_quote(claim['quote'], t))), None)
            if not matched:
                # Citation formatting may be repaired only by one unambiguous
                # quote match against this prescription's bound deliveries.
                matches = [(r, m) for r, texts in served.items() for t in texts
                           if (m := match_delivered_quote(claim['quote'], t))]
                refs = {r for r, _ in matches}
                if len(refs) == 1:
                    ref, matched = matches[0]
                    check_repairs.append('basis_source_ref_repaired')
                else:
                    check_repairs.append('invalid_basis_ignored')
                    continue
            receipt = registry.get(ref)
            if not receipt.document_name or receipt.page_no is None:
                check_repairs.append('basis_location_unavailable')
                continue
            quote, mode = matched
            if quote != claim['quote']: check_repairs.append('basis_quote_' + mode)
            entry = dict(source_ref=ref, quote=quote, document_id=receipt.document_id,
                document_name=receipt.document_name, page_no=receipt.page_no, chunk_id=receipt.chunk_id,
                parse_run_id=receipt.parse_run_id, projection_id=receipt.projection_id, origin_run_id=receipt.origin_run_id)
            if entry not in basis: basis.append(entry)
        if candidate['verdict'] == '不合理' and not basis:
            reasons.append('依据未核实')
        # A model's explicit manual verdict is retained, not induced by optional fields.
        if candidate['verdict'] == '需人工':
            reasons.append('model_manual_assessment' if by_key.get(key) else 'required_check_missing')
        checked = {k: deepcopy(v) for k,v in candidate.items() if k not in {'fact_refs', 'basis'}}
        checked.update(issue_type=key, medication_ids=sorted(required_medication_ids(prescription, key)),
            fact_refs=deepcopy(display_refs), host_facts=deepcopy(output['host_facts']), basis=basis,
            basis_status='依据未核实' if '依据未核实' in reasons else '已引用指南' if basis else '未引用指南',
            gap_reasons=sorted(set(reasons)), io_repairs=sorted(set(check_repairs)))
        if fact_details:
            checked['model_fact_conflicts'] = conflicts
            checked['fact_conflict_notes'] = fact_details
            names = sorted({d['name'] for d in fact_details})
            checked['reason'] += '；附注提示（理由中提及处方未见的' + '、'.join(names) + '）'
        # assessment/conflict fields are annotations, never additional downgrade gates.
        checked['model_reported_conflict'] = bool(checked.get('conflict'))
        checked['conflict'] = False
        checked['assessability'] = 'missing' if reasons else 'checked'
        if reasons: checked['verdict'] = '需人工'
        if '依据未核实' in reasons: checked['reason'] = '依据未核实；' + checked['reason']
        output['checks'].append(checked)
    if content_version == 'v4':
        inherit_duration_without_indication(output, policy)
    if content_at_least(content_version, 5):
        fill_missing_prevention_checks(output, by_key)
    output.update(execution_status='succeeded', verdict=aggregate_prescription_verdict(output['checks']),
        assessability='missing' if any(c['verdict'] == '需人工' for c in output['checks']) else 'checked')
    return output


def fill_missing_prevention_checks(output, model_checks):
    """Both checks consume the same recorded prevention assessment in v5.

    Reuse only a completed, host-validated assessment; never manufacture a risk
    verdict or turn an unresolved source into an approval. Explicit model manual
    decisions outside the deterministic policy remain independent decisions.
    """
    checks = {c['check_key']: c for c in output['checks']}
    for target, source in (('conditional_indication', 'gastroprotection'),
                           ('gastroprotection', 'conditional_indication')):
        prior, completed = checks[target], checks[source]
        if target in model_checks or prior.get('determination_source') or completed['gap_reasons']:
            continue
        if completed['verdict'] == '需人工' or completed['assessability'] == 'not_applicable':
            continue
        if completed['verdict'] == '不合理' and not completed['basis']:
            continue
        prior.update({k: deepcopy(v) for k, v in completed.items()
                      if k not in {'check_key', 'issue_type', 'medication_ids'}})
        prior.update(determination_source='host_reused_prevention_assessment',
                     assessment_source_check=source, model_verdict=None)
        output['io_repairs'].append(target + ':validated_prevention_assessment_reused')


def inherit_duration_without_indication(output, policy):
    """Reuse an evidence-validated all-indications exclusion, never a bare negative."""
    import re
    checks = {c['check_key']: c for c in output['checks']}
    indication = checks['indication']
    if indication['verdict'] != '不合理' or not indication['basis'] or indication['gap_reasons']:
        return
    risk = policy['gastroprotection_risk']
    positive_prevention = any(checks[k]['verdict'] == '合理' and checks[k].get('assessability') != 'not_applicable'
                              for k in ('gastroprotection',))
    if positive_prevention:
        return
    host_excluded_all = policy['required_verdict'] == '不合理'
    explicit_model_exclusion = bool(re.search(r'无任何PPI(?:治疗或预防|治疗及预防)适应证', indication['reason'], re.I))
    # Frozen model responses can be replayed only when no prevention partner
    # exists and conditional assessment is complete. A partial treatment
    # exclusion must never cancel unresolved prophylaxis.
    no_partner = not (policy['antiplatelet_present'] or policy['anticoagulant_present'] or risk['nsaid_present']) and checks['gastroprotection'].get('assessability') == 'not_applicable'
    conditional_complete = checks['conditional_indication']['verdict'] != '需人工' and not checks['conditional_indication']['gap_reasons']
    prevention_complete = checks['gastroprotection'].get('assessability') == 'not_applicable' or (
        checks['gastroprotection']['verdict'] == '不合理' and not checks['gastroprotection']['gap_reasons'])
    model_excluded = conditional_complete and prevention_complete and (explicit_model_exclusion or (
        no_partner and bool(re.search(r'(?:无|不构成|不满足|不属于)[^。；]*(?:适应证|指征)', indication['reason']))))
    if not (host_excluded_all or model_excluded):
        return
    duration = checks['duration']
    duration.update(model_verdict=duration.get('model_verdict', duration['verdict']),
        model_host_conflict=duration['verdict'] != '不合理', verdict='不合理', assessability='checked',
        determination_source='host_inherited_no_ppi_indication', gap_reasons=[],
        basis=deepcopy(indication['basis']), basis_status='已引用指南',
        reason='随适应证不合理：已按本次交付原文排除本处方全部PPI治疗及预防指征，疗程无依据；不再单独要求急慢性分类。' + indication['reason'],
        recommendation='由药师核实PPI必要性并调整处方。')
    policy['duration_policy']['indication_dependency'] = 'no_ppi_indication_evidence_verified'


def host_policy_conflicts(candidate, policy):
    """Recognize only literal assertions of computed days/classification."""
    import re
    from decimal import Decimal
    codes = set()
    text = candidate['reason']
    duration = policy['duration_policy']
    supplies = duration['ppi_supplies']
    if len(supplies) == 1 and supplies[0]['supply_status'] == 'computed':
        for match in re.finditer(r'(?:本处方|本方|实际)?供药(?:天数)?(?:为|是|[:：])?\s*(\d+(?:\.\d+)?)\s*(?:日|天)', text):
            if Decimal(match[1]) != Decimal(supplies[0]['supply_days']):
                codes.add('model_supply_days_conflict')
    classification = duration['effective_classification']
    if classification in {'acute', 'chronic'}:
        asserted = re.findall(r'(?:本处方|本方|本例)(?:属于|属|为|是)(?:PPI)?(?:针对)?(急性|慢性)', text)
        if any(('acute' if a == '急性' else 'chronic') != classification for a in asserted):
            codes.add('model_duration_classification_conflict')
    for diagnosis in policy['excluded_diagnoses']:
        stripped = diagnosis['text']
        for marker in diagnosis['markers']: stripped = stripped.replace(marker, '')
        stripped = stripped.strip('（）() ')
        if stripped and re.search(r'确诊\s*' + re.escape(stripped), text) and not any(stripped in d for d in policy.get('certain_diagnoses', policy.get('eligible_diagnoses', []))):
            codes.add('model_uncertain_diagnosis_confirmed_conflict')
    return sorted(codes)
