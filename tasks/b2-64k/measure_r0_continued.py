"""Nine-unit, zero-model R0 continuation. Persist counts and hashes only.

All PostgreSQL access uses readonly.database(). Source bytes stay in memory.
The adapter below exposes verified snapshot units to the existing pure prepare
and request owners; it creates no runtime, publication or delivery receipts.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import socket
from types import SimpleNamespace
from unittest.mock import patch

from readonly import configure, database
from measure_saved import counter, measure, SHA256

HERE = Path(__file__).resolve().parent
W = 64000
OUTPUTS = (16384, 32768)
RUNS = dict(PPI='e658002b-6c4e-4fc8-ae4e-04876607f54e',
            LAB='5e6f201b-708b-4b59-82b4-3f779970484c')
LAB_DRAFT = '0bc770ff-63a6-45fb-8664-741f598e3172'


def obj(value):
    return json.loads(value) if isinstance(value, str) else value


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def sha(value):
    return hashlib.sha256(dumps(value).encode()).hexdigest()


def deny_network(*args, **kwargs):
    raise AssertionError('R0 forbids Python socket/network/model transport')


def counts(messages, count):
    result = measure(messages, count)
    for o in OUTPUTS:
        result[f'fits_O{o}'] = result['U'] + o <= W
        result[f'shortfall_O{o}'] = max(0, result['U'] + o - W)
        result[f'headroom_O{o}'] = W - o - result['U']
    assert sum(result[k] for k in ('reference', 'author_rules', 'background',
                                   'narrative', 'target_and_contract')) == result['L']
    return result


def saved(conn, kind):
    run = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (RUNS[kind],)).fetchone()
    snapshot = obj(run['agent_trace_json'])['check_items_snapshot']
    rows = conn.execute('SELECT item_index,frozen_input_json FROM workflow_v2_iteration_items '
                        'WHERE parent_run_id=%s ORDER BY item_index', (run['run_id'],)).fetchall()
    pages = [(r['item_index'], obj(r['frozen_input_json'])) for r in rows]
    pages = [(i, p) for i, p in pages if p.get('request', {}).get('messages')]
    assert pages
    return snapshot, pages


class SnapshotHost:
    """Read only already verified snapshot bytes. No production tool execution."""
    source_rows = True

    def __init__(self, conn, snapshot, directory, enumeration):
        self.conn = conn
        self.source_enumeration = enumeration
        self.context = dict(directory=directory)
        self.registry = SimpleNamespace(delivery_windows={})
        self.units = {u['unit_id']: u for u in snapshot['units']}
        self.docs = {d['document_id']: d for d in directory['items']}
        self.owner = {uid: d['document_id'] for d in directory['items'] for uid in d['unit_ids']}
        self.read_units = set()
        self.continuations = {}

    def dispatch(self, name, args):
        assert name == 'read_skill_kb_section' and args['source_kind'] == 'record'
        if args.get('continuation'):
            unit_ids = self.continuations[args['continuation']]
        elif args.get('unit_id'):
            unit_ids = [args['unit_id']]
        else:
            unit_ids = list(self.docs[args['record_document_id']]['unit_ids'])
        items, size = [], 0
        while unit_ids:
            unit_id = unit_ids[0]
            unit = self.units[unit_id]
            text = unit['full_text']
            # Snapshot builder already segments long originals at <=4000 chars.
            assert len(text) <= 12000
            if items and size + len(text) > args['max_chars']:
                break
            unit_ids = unit_ids[1:]
            size += len(text)
            self.read_units.add(unit_id)
            ref = 'measurement:' + unit_id
            source = dict(source_ref=ref, unit_id=unit_id, record_document_id=self.owner[unit_id],
                          start=0, end=len(text), citation_eligible=True)
            self.registry.delivery_windows[ref] = dict(source=source)
            items.append(dict(text=text, source=source))
        continuation = None
        if unit_ids:
            continuation = 'measurement-page-' + str(len(self.continuations))
            self.continuations[continuation] = unit_ids
        return SimpleNamespace(payload=dict(ok=True, items=items, complete=not unit_ids,
                                            continuation=continuation))

    def returned(self, *args):
        pass


def make_snapshot(frozen, source, directory):
    from app.services.patient_record_snapshots import enumerate_source_rows
    from app.services.check_items_contract import freeze, digest
    enumeration = enumerate_source_rows(source, directory, frozen['source_rows'])
    contract = dict(object_collection='record_source_rows', checks=frozen['checks'],
                    local_rules=frozen['local_rules'])
    context = dict(encounter_id='measurement-only', version_id=source['version_id'],
                   general_run_id='measurement-only')
    snap = freeze(contract, enumeration['objects'], complete=True, generation=enumeration['identity'],
                  context=context, version_id=frozen['skill_version_id'])
    snap['source_enumeration'] = {k: deepcopy(v) for k, v in enumeration.items()
                                if k not in ('objects', 'all_rows')}
    snap['snapshot_hash'] = digest({k: v for k, v in snap.items() if k != 'snapshot_hash'})
    return snap, enumeration


def candidate_frozen(candidate, template, label):
    from app.services.per_check_packet_contract import validate_packet_declaration
    from app.services.packet_v2_contract import validate
    from app.services.general_authoring_service import _draft_skill_config
    spec = candidate['skill_spec']
    # All data are authorable declarations; no registry/route approval is minted.
    cfg = _draft_skill_config(candidate)
    version = dict(runtime_mode=spec['runtime_mode'], execution_protocol=spec['execution_protocol'],
                   input_schema=spec['input_schema'], output_schema=spec['output_schema'],
                   logic_notes=spec['system_prompt'], bundle_files=spec['bundle_files'],
                   skill_config=cfg, evidence_required=True)
    contract = validate_packet_declaration(version)
    validated = validate(version, contract)
    frozen = deepcopy(template)
    frozen.update(validated, checks=deepcopy(contract['checks']), source_rows=deepcopy(contract['source_rows']),
                  local_rules=deepcopy(cfg['local_rules']), shared_instructions=cfg['shared_instructions'],
                  content_hash=sha(candidate), skill_version_id=label, run_id='measurement-only')
    return frozen


def compile_candidates(conn, lab_template):
    from app.services import authoring_runtime_bridge as bridge, authoring_light as light
    from app.services.patient_record_snapshots import authoring_bridge_sources
    row = conn.execute('SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',
                       (LAB_DRAFT,)).fetchone()
    gen = obj(row['generation_json'])
    cp = deepcopy(gen['authoring_checkpoints'][-1])
    caps = authoring_bridge_sources(conn, user_id='measurement', is_admin=True)
    caps['packet_runtime'] = deepcopy(lab_template['runtime_config'])
    confirmation = deepcopy(gen['runtime_bridge']['confirmation'])
    confirmation.update(capabilities_hash=bridge.capabilities_hash(caps), background_source_ids=['item_name'])
    lab = bridge.compile_bridge(cp, confirmation, caps, name='R0-only: LAB other-results background')['candidate']
    all_confirmation = deepcopy(confirmation)
    all_confirmation['target'].update(mode='all', exact_names=[], sample_version_ids=[])
    lab_all = bridge.compile_bridge(cp, all_confirmation, caps, name='R0-only: LAB all-results fixture')['candidate']

    # Explicit measurement fixture: no extant treatment skill/clinical criteria exist.
    answers = bridge.core_answers(cp)
    labels = ['治疗记录完整性', '与摘要及诊断的相关性']
    methods = ['核对治疗原始记录是否提供足以识别本条治疗及记录时间的信息；不足时说明缺项。',
               '只根据治疗原行、病案摘要及诊断相关原文核对关系；不能从计划推定已经实施，不能推造诊断或临床阈值。']
    for i, aspect in enumerate(answers['C1']['aspects']):
        aspect['label'] = labels[i]
    answers['C2'].update(range='同一病历全部治疗原始记录。', unit='每条治疗原始记录独立检查两个方面。')
    for i, standard in enumerate(answers['C3']['standards']):
        standard.update(mode='own', parts=[], file_ids=[], method=methods[i], note='')
    answers['C4'].update(facts='治疗原行证明本条治疗；病案摘要和诊断相关文字只作背景。病程中的肯定、否定、时间和更正均保留。',
                         overview='limited', limit='概括性记载不能证明已实施治疗。')
    answers['C5'].update(mode='other', note='每条治疗记录均核对两个方面。', aspect_ids=[])
    answers['C7'].update(mode='yes', evidence='治疗原行及背景中的明确日期。', enough='不能将记录日期等同于执行日期。')
    answers['C8'].update(mode='combined', rule='参考同病历摘要和诊断，每条治疗仍分别给结果。')
    state = dict(core_answers=answers)
    rendered = {key: light.render(state, key, {}) for key in light.ORDER}
    tcp = dict(checkpoint_id='00000000-0000-4000-8000-000000000064',
               body=dict(purpose='仅测量治疗记录、摘要及诊断背景的输入容量。'),
               body_text='\n\n'.join(rendered.values()), metadata_hash=sha('R0 treatment fixture'),
               core_rules=[dict(key=k, core_answer=answers[k], effective_answer=answers[k], adopted_text=rendered[k])
                           for k in light.ORDER], advanced_rules=[], supplements=[], reference_bindings=[],
               general_policy_binding=cp['general_policy_binding'], platform_policy_binding=cp['platform_policy_binding'])
    tc = bridge.propose(tcp, caps, source_id='treatment_name')['confirmation']
    tc.update(target=dict(source_id='treatment_name', mode='all', exact_names=[], sample_version_ids=[]),
              background_source_ids=['CASE_INFO'], object_unit='source_row',
              label_categories=deepcopy(confirmation['label_categories']))
    treatment = bridge.compile_bridge(tcp, tc, caps, name='R0-only: treatment capacity fixture')['candidate']
    # SourceRows/FactPreparation already support free-text detail rows; bridge UI
    # does not list them as extra structured categories. Bind the existing exact
    # PRELIMINARY_DIAGNOSIS originals explicitly in this in-memory fixture.
    ts = treatment['skill_spec']
    text = '同一病历的初步诊断原文只作参考背景，不增加检查对象。'
    body = ts['bundle_files'][0]['content'] + '\n' + text + '\n'
    start = body.index(text)
    loc = dict(path=bridge.RULES_PATH, start=start, end=start+len(text),
               text_hash=hashlib.sha256(text.encode()).hexdigest())
    ts['bundle_files'][0]['content'] = body
    ts['shared_instructions'] = ts['system_prompt'] = body
    ts['material_plan']['fact_preparation']['source_sets'].append(dict(id='measurement_diagnosis',
        record_source='source_rows', data_types=['PRELIMINARY_DIAGNOSIS'], unresolved_policy='retain_as_unknown',
        member_identity_fields=['detail_id'], association_fields=['detail_id'], source_locator=loc))
    metadata = dict(lab_candidate_hash=sha(lab), lab_all_candidate_hash=sha(lab_all), treatment_candidate_hash=sha(treatment),
                    compiler=bridge.VERSION, lab_authoring_checkpoint_id=cp['checkpoint_id'],
                    treatment_fixture_aspects=labels, treatment_fixture_methods=methods,
                    treatment_is_clinically_approved=False, treatment_background=['CASE_INFO','PRELIMINARY_DIAGNOSIS'],
                    production_versions_written=0)
    return candidate_frozen(lab, lab_template, 'R0-LAB-CANDIDATE'), candidate_frozen(
        lab_all, lab_template, 'R0-LAB-ALL-CANDIDATE'), candidate_frozen(
        treatment, lab_template, 'R0-TREATMENT-CANDIDATE'), metadata


def prepare_original(conn, frozen, source, directory, refs, exact_narrative=None):
    from app.services import packet_v2_input as owner
    snap, enumeration = make_snapshot(frozen, source, directory)
    host = SnapshotHost(conn, source, directory, enumeration)

    def references(_conn, _host, _frozen, check, _authority):
        return [deepcopy(r) for r in refs if check['check_id'] in r['check_ids']], []

    with patch('app.services.per_check_packet_retrieval.prepare_v2_references', side_effect=references):
        prep = owner.prepare(SimpleNamespace(item_input=host), frozen, snap, lambda: None)
    if exact_narrative is not None:
        assert frozen['fact_preparation']['columns'] == exact_narrative['columns']
        prep['materials'].extend(deepcopy(exact_narrative['materials']))
        prep['coverage']['columns'] = deepcopy(exact_narrative['coverage'])
        narrative_kind = 'exact_saved_narrative'
    else:
        prep['materials'].extend(prep['narrative_sources'])
        narrative_kind = 'full_original_upper_bound'
        for c in prep['coverage']['columns']:
            c['preparation_kind'] = 'full_original_upper_bound'
    raw_units = len(prep.pop('narrative_sources'))
    prep.pop('narrative_columns')
    prep['materials'] = owner.deduplicate_materials(prep['materials'])
    assert not prep['pair_input_gaps'], 'source read/preparation gap'
    assert prep['coverage']['originals']['complete']
    assert all(c['coverage']['complete'] for c in prep['coverage']['columns'])
    return snap, prep, enumeration, dict(narrative_kind=narrative_kind, raw_narrative_units=raw_units,
                                        source_units_read=len(host.read_units))


def reference_policies(conn, references, checks, count):
    from app.services.tool_runtime.read_skill_kb_section_tool import ordered_children, _list
    doc_id = references[0]['source']['document_id']
    document = conn.execute('SELECT * FROM kb_documents WHERE doc_id=%s', (doc_id,)).fetchone()
    exact = SimpleNamespace(doc_id=doc_id, active_parse_run_id=document['active_parse_run_id'],
                            active_projection_id=document['active_retrieval_projection_id'])
    assert all(r['source']['parse_run_id'] == exact.active_parse_run_id and
               r['source']['projection_id'] == exact.active_projection_id for r in references)
    units = ordered_children(conn, exact)
    rows = conn.execute('SELECT kb_chunk_id,COALESCE(evidence_text,chunk_text) AS text FROM kb_chunks '
        'WHERE doc_id=%s AND parse_run_id=%s AND projection_id=%s',
        (doc_id, exact.active_parse_run_id, exact.active_projection_id)).fetchall()
    texts = {r['kb_chunk_id']: r['text'] for r in rows}
    assert len(checks) == 4
    policy = dict(lower=[], upper=[])
    inherited_path, fine_code = [], ''
    manifest = []
    for index, unit in enumerate(units):
        # Exactly the reader's inheritance rule: empty-path table/figure rows
        # inherit the preceding section; they must never silently disappear.
        inherited_path = _list(unit['section_path_json']) or inherited_path
        text = texts[unit['kb_chunk_id']]
        codes = [m.group(1) for part in inherited_path
                 if (m := re.match(r'^(\d+(?:\.\d+)*)\b', part))]
        coarse = codes[-1] if codes else ''
        heading = re.match(r'^\s*([1-4](?:\.\d+)*)\s+', text)
        if heading:
            fine_code = heading.group(1)
        upper = bool(coarse and (coarse.split('.')[0] in ('1','3','4') or coarse.startswith('2.3')))
        # Fine headings are an optimistic TOC estimate only. The active
        # section_path metadata remains coarser, so this is not an executable
        # selector or permission to drop special-population guidance.
        bound_checks = []
        if fine_code == '1.1.1' or re.match(r'^3\.\d+\.1(?:\.|$)', fine_code):
            bound_checks = [checks[0]]
        elif fine_code == '1.1.2.2':
            bound_checks = [checks[1],checks[2]]
        elif fine_code == '1.1.2.3':
            bound_checks = [checks[3]]
        elif fine_code == '1.1.3':
            bound_checks = checks[:3]
        elif fine_code.startswith('2.3'):
            bound_checks = [checks[2]]
        elif re.match(r'^3\.\d+\.2(?:\.|$)', fine_code):
            bound_checks = checks[1:]
        elif fine_code == '3':
            bound_checks = [checks[1],checks[3]]
        elif re.match(r'^3\.\d+$', fine_code):
            bound_checks = [checks[1]]
        elif fine_code in ('4.1.2','4.2.2','4.3.2','4.6.2'):
            bound_checks = [checks[1],checks[3]]
        elif fine_code == '4.4.2':
            bound_checks = checks[1:]
        elif fine_code == '4.5.1':
            bound_checks = [checks[0],checks[3]]
        elif fine_code == '4.6.1':
            bound_checks = [checks[0]]
        lower = upper and bool(bound_checks)
        public = dict(ref=f'E{1000+index:04d}', kind='reference', basis_roles=['reference_original'], text=text)
        if lower:
            policy['lower'].append(dict(public, check_ids=bound_checks))
        if upper:
            policy['upper'].append(dict(public, check_ids=checks))
        manifest.append(dict(chunk_id=unit['kb_chunk_id'], section_path=inherited_path,
                             inferred_toc_code=fine_code, lower=lower, upper=upper,
                             text_sha256=hashlib.sha256(text.encode()).hexdigest()))
    metadata = dict(doc_id=doc_id, parse_run_id=exact.active_parse_run_id,
        projection_id=exact.active_projection_id, active_children=len(units), baseline_units=len(references),
        lower_units=len(policy['lower']), upper_units=len(policy['upper']),
        selector_estimate_sha256=sha(manifest),
        lower_material_tokens=sum(count(dumps(m)) for m in policy['lower']),
        upper_material_tokens=sum(count(dumps(m)) for m in policy['upper']),
        interpretation='Lower: optimistic inferred TOC/aspect binding. Upper: complete current clinical sections, all four aspect bindings.',
        directory_metadata_is_coarse=True)
    return policy, metadata


# A name-only estimate. This list is a measurement rule, never clinical logic.
STRICT_DRUG = re.compile('阿司匹林|氯吡格雷|替格瑞洛|普拉格雷|西洛他唑|双嘧达莫|替罗非班|依替巴肽|阿昔单抗|'
    '肝素|依诺肝素|那屈肝素|达肝素|华法林|利伐沙班|阿哌沙班|达比加群|艾多沙班|磺达肝癸|阿加曲班|比伐芦定|'
    '布洛芬|双氯芬酸|吲哚美辛|萘普生|塞来昔布|依托考昔|美洛昔康|洛索洛芬|酮洛芬|酮咯酸|帕瑞昔布|氟比洛芬|'
    '泼尼松|泼尼松龙|甲泼尼龙|地塞米松|氢化可的松|倍他米松|曲安奈德|布地奈德|氟氢可的松')
BROAD_DRUG = re.compile('阿司匹林|阿斯匹林|水杨酸|氯吡|替格|普拉格|西洛|双嘧达莫|替罗非|依替巴|阿昔单|'
    '肝素|法林|沙班|加群|肝癸|曲班|卢定|洛芬|昔布|芬酸|美辛|普生|美洛昔|松|可的松|奈德|'
    '抗凝|抗血小板|解热|镇痛|止痛|非甾体|NSAID|糖皮质|激素|林格|复方', re.I)


def background_bounds(kind, enumeration, frozen, target_ids=None):
    rows = enumeration['all_rows']
    if kind == 'PPI':
        strict = {r['row_id'] for r in rows if r['data_type'] == 'CASE_INFO' or
                  r['data_type'] in ('MEDICATION','V_MEDICATION') and STRICT_DRUG.search(str(r['raw_fields'].get('drug_name') or ''))}
        # Include PPI peers and any ambiguous/unknown name in the conservative
        # upper selection; they can affect temporal/route/duration interpretation.
        selected_names = set(frozen['source_rows']['selections'][0]['exact_names']['values'])
        broad = {r['row_id'] for r in rows if r['data_type'] == 'CASE_INFO' or
                 r['data_type'] in ('MEDICATION','V_MEDICATION') and
                 (not r['verified'] or not r['raw_fields'].get('drug_name') or
                  BROAD_DRUG.search(str(r['raw_fields'].get('drug_name') or '')) or
                  r['raw_fields'].get('drug_name') in selected_names)}
        return strict, strict | broad
    if kind == 'LAB':
        names = set(frozen['source_rows']['selections'][0].get('exact_names', {}).get('values', []))
        if not names:
            names = {r['raw_fields'].get('item_name') for r in rows
                     if r['data_type'] == 'LAB_ITEM' and (target_ids is None or r['row_id'] in target_ids)}
        # Author explicitly says to use this row's standard, not another row's.
        # Lower: no other results; upper: all repetitions of the five selected
        # names plus unknown/undecodable rows. Not a proposed deletion policy.
        upper = {r['row_id'] for r in rows if r['data_type'] == 'LAB_ITEM' and
                 (not r['verified'] or not r['raw_fields'].get('item_name') or
                  r['raw_fields'].get('item_name') in names)}
        return set(), upper
    keep = {r['row_id'] for r in rows if r['data_type'] in ('CASE_INFO','PRELIMINARY_DIAGNOSIS')}
    return keep, keep


def counterfactual(messages, count, refs_policy, keep_background, ref_bound=None):
    body = json.loads(messages[1]['content'])
    if ref_bound:
        # Replace with complete selected canonical originals, rather than just
        # deleting a subset of the previously retrieved 146 windows. Includes
        # empty-path tables/figures, inherited exactly as by the current reader.
        selected = []
        inserted = False
        for m in body['materials']:
            if m['kind'] == 'reference':
                if not inserted:
                    selected.extend(deepcopy(refs_policy[ref_bound]))
                    inserted = True
                continue
            selected.append(m)
        body['materials'] = selected
    assert isinstance(body['background_do_not_answer'], list), 'unexpected compact encoding'
    if keep_background is not None:
        body['background_do_not_answer'] = [m for m in body['background_do_not_answer']
                                            if set(m['object_ids']) & keep_background]
    result = counts([messages[0], dict(role='user', content=dumps(body))], count)
    result['background_rows'] = len({oid for m in body['background_do_not_answer'] for oid in m['object_ids']})
    return result


def summarize(pages, field):
    values = [p[field] for p in pages]
    maximum = max(enumerate(values), key=lambda iv: iv[1]['L'])
    return dict(page=pages[maximum[0]]['page'], **maximum[1])


def main():
    configure()
    from app.services import packet_v2_input as owner
    from app.services.patient_record_snapshots import load_snapshot, snapshot_directory
    count = counter()
    locks = json.loads((HERE/'R0-input-lock.json').read_text())
    result = dict(W=W, outputs=list(OUTPUTS), input_budgets={str(o): W-o for o in OUTPUTS},
                  tokenizer_sha256=SHA256, U_formula='ceil(1.02*L)+2048',
                  default_transaction_read_only='on', model_calls=0,
                  notes='All counterfactuals are capacity estimates, not author approval or execution.', units=[])
    with patch.object(socket.socket, 'connect', deny_network), patch.object(socket.socket, 'connect_ex', deny_network), database() as conn:
        ppi_snap, ppi_pages = saved(conn, 'PPI')
        lab_snap, lab_pages = saved(conn, 'LAB')
        result['saved_controls'] = []
        for saved_snapshot, saved_pages in ((ppi_snap,ppi_pages),(lab_snap,lab_pages)):
            for index, p in saved_pages:
                replay = owner.request(p['frozen'], saved_snapshot, p['preparation'], p['target_pairs'],
                    page_key=p['request']['request_identity'].get('page_key'))
                assert replay['messages'] == p['request']['messages']
                cm = counts(replay['messages'],count)
                assert cm['U'] == replay['capacity_receipt']['input_upper_tokens']
                result['saved_controls'].append(dict(run_id=p['frozen']['run_id'], page=index,
                    replay_equal=True, L=cm['L'], U=cm['U']))
        ppi_template = ppi_pages[0][1]['frozen']
        lab_template = lab_pages[0][1]['frozen']
        lab_candidate, lab_all_candidate, treatment_candidate, result['candidates'] = compile_candidates(conn, lab_template)
        references = [deepcopy(m) for m in ppi_pages[0][1]['preparation']['materials'] if m['kind'] == 'reference']
        ref_policy, result['reference_estimate'] = reference_policies(conn, references,
            [c['check_id'] for c in ppi_template['checks']], count)
        for slot in locks['proposed_slots']:
            kind, mc = slot['kind'], slot['mc']
            version = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',
                                   (slot['record_version_id'],)).fetchone()
            assert version['file_sha256'] == locks['records'][mc]['file_sha256']
            source = load_snapshot(conn, version)
            directory = snapshot_directory(conn, version, source)
            assert directory['document_structure']['status'] == 'complete'
            frozen = deepcopy(dict(PPI=ppi_template, LAB=lab_candidate, TREATMENT=treatment_candidate)[kind])
            if kind == 'LAB' and mc != 'MC03463':
                frozen = deepcopy(lab_all_candidate)
            unit = dict(kind=kind, mc=mc, record_version_id=version['version_id'],
                        source_sha256=version['file_sha256'], candidate_hash=frozen['content_hash'], pages=[])
            unit['target_selection'] = ('all_LAB_ITEM' if frozen is not None and kind == 'LAB' and mc != 'MC03463'
                                        else 'all_TREATMENT_and_V_TREATMENT' if kind == 'TREATMENT' else 'original_exact_names')
            if kind == 'PPI' and mc == 'MC00761':
                snapshot, enumeration = make_snapshot(frozen, source, directory)
                assert snapshot['object_ids'] == ppi_snap['object_ids']
                unit.update(measurement_kind='exact_saved_request_replay', source_run_id=RUNS['PPI'],
                            narrative_kind='exact_saved_narrative')
                requests = []
                for index, page in ppi_pages:
                    rebuilt = owner.request(page['frozen'], ppi_snap, page['preparation'], page['target_pairs'],
                                            page_key=page['request']['request_identity'].get('page_key'))
                    assert rebuilt['messages'] == page['request']['messages']
                    requests.append((index, rebuilt, page['target_pairs']))
                prep = ppi_pages[0][1]['preparation']
            else:
                narrative = None
                # A new background declaration changes the compiled column
                # locators/preparation identity too. Do not call the old LAB
                # summary an exact preparation of the candidate version.
                snapshot, prep, enumeration, meta = prepare_original(conn, frozen, source, directory,
                    references if kind == 'PPI' else [], narrative)
                unit.update(meta, measurement_kind='in_memory_candidate' if kind != 'PPI' else 'full_original_upper_bound')
                # Fixed whole-object/MAX_PAIRS pages on the original frozen
                # capacity. W=64000 is assessed after counting, never used to
                # silently omit blocked objects or shrink the measured page.
                groups = []
                n = owner.MAX_PAIRS // len(snapshot['check_ids'])
                for start in range(0, len(snapshot['object_ids']), n):
                    groups.append([[oid,cid] for oid in snapshot['object_ids'][start:start+n]
                                   for cid in snapshot['check_ids']])
                requests = [(i, owner.request(frozen, snapshot, prep, pairs), pairs) for i,pairs in enumerate(groups)]
            lower_bg, upper_bg = background_bounds(kind, enumeration, frozen)
            unit.update(objects=len(snapshot['object_ids']), checks=len(snapshot['check_ids']), page_count=len(requests),
                        background_bounds_selected_rows=dict(lower=len(lower_bg), upper=len(upper_bg)),
                        preparation_gaps=deepcopy(prep['coverage'].get('gaps', [])))
            assert requests, 'no target rows selected'
            delivered_pairs = [tuple(p) for _,_,pairs in requests for p in pairs]
            assert len(delivered_pairs) == len(set(delivered_pairs)) == unit['objects']*unit['checks']
            assert set(delivered_pairs) == {(o,c) for o in snapshot['object_ids'] for c in snapshot['check_ids']}
            for index, req, pairs in requests:
                assert owner.validate_manifest(req['manifest']) == req['messages']
                baseline = counts(req['messages'], count)
                assert baseline['U'] == req['capacity_receipt']['input_upper_tokens']
                policies = ref_policy if kind == 'PPI' else {}
                row = dict(page=index, pairs=len(pairs), request_messages_sha256=sha(req['messages']), baseline=baseline)
                page_lower_bg, page_upper_bg = background_bounds(kind, enumeration, frozen,
                                                               {o for o,_ in pairs})
                for bound in ('lower','upper'):
                    row['R1_'+bound] = counterfactual(req['messages'], count, policies, None,
                                                     bound if kind == 'PPI' else None)
                    row['R1_R2_'+bound] = counterfactual(req['messages'], count, policies,
                        page_lower_bg if bound == 'lower' else page_upper_bg, bound if kind == 'PPI' else None)
                    row['R2_only_'+bound] = counterfactual(req['messages'], count, policies,
                        page_lower_bg if bound == 'lower' else page_upper_bg)
                # Hold reference selection fixed while varying name-based
                # background selection; do not conflate the two uncertainty axes.
                row['R1_selective_R2_background_upper'] = counterfactual(req['messages'],count,policies,
                    page_upper_bg, 'lower' if kind == 'PPI' else None)
                row['R1_whole_sections_R2_background_lower'] = counterfactual(req['messages'],count,policies,
                    page_lower_bg, 'upper' if kind == 'PPI' else None)
                # Strongest impossible-to-approve relief bound: zero references
                # and zero background. Useful only to prove a residual R3 need.
                empty_policy = dict(lower=[], upper=[])
                row['zero_reference_zero_background'] = counterfactual(req['messages'], count, empty_policy,
                    set(), 'lower' if kind == 'PPI' else None)
                unit['pages'].append(row)
            unit['maximum'] = {field: summarize(unit['pages'], field) for field in
                ('baseline','R1_lower','R1_upper','R1_R2_lower','R1_R2_upper','R2_only_lower','R2_only_upper',
                 'R1_selective_R2_background_upper','R1_whole_sections_R2_background_lower',
                 'zero_reference_zero_background')}
            unit['zero_reference_only_maximum_U'] = max(p['baseline']['zero_reference_counterfactual_U']
                                                        for p in unit['pages'])
            # A fixed five-object page can fail just because fewer objects
            # would fit. Count the single-object floor on the worst residual
            # page before attributing a residual to R3/narrative capacity.
            worst_page = unit['maximum']['zero_reference_zero_background']['page']
            worst_pairs = next(pairs for i,_,pairs in requests if i == worst_page)
            floors = []
            for oid in dict.fromkeys(o for o,_ in worst_pairs):
                pairs = [p for p in worst_pairs if p[0] == oid]
                single = owner.request(frozen, snapshot, prep, pairs)
                floors.append(counterfactual(single['messages'],count,dict(lower=[],upper=[]),set(),
                                              'lower' if kind == 'PPI' else None))
            unit['single_object_zero_reference_zero_background_floor'] = max(floors,key=lambda p:p['U'])
            unit['single_object_floor_page'] = worst_page
            unit['coverage_pairs_counted'] = len(delivered_pairs)
            result['units'].append(unit)
            # Incremental safe checkpoint; no original text/messages/credentials.
            (HERE/'R0-continued-counts.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
            m = unit['maximum']['baseline']
            print(f'{kind} {mc}: {unit["page_count"]} pages; L={m["L"]}, U={m["U"]}; '
                  f'R1 U={unit["maximum"]["R1_lower"]["U"]}..{unit["maximum"]["R1_upper"]["U"]}; '
                  f'R1+R2 U={unit["maximum"]["R1_R2_lower"]["U"]}..{unit["maximum"]["R1_R2_upper"]["U"]}', flush=True)
    assert len(result['units']) == 9
    result['verification'] = dict(total_pages=sum(u['page_count'] for u in result['units']),
        total_pairs=sum(u['coverage_pairs_counted'] for u in result['units']),
        saved_request_replays_equal=len(result['saved_controls']),
        all_snapshot_units_complete=True, all_baseline_count_receipts_equal=True,
        all_baseline_manifests_valid=True, source_content_persisted=False,
        python_socket_connect_denied=True,
        measurement_script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        completed_at_utc=datetime.now(timezone.utc).isoformat())
    (HERE/'R0-continued-counts.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print('R0 nine-unit count completed; no model or business writes.', flush=True)


if __name__ == '__main__':
    main()
