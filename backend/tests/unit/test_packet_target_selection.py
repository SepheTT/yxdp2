"""Author-approved target classes reuse one semantic ledger across deliveries."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.services import packet_classification_preparation as classes
from app.services.packet_fact_preparation import Classification
from app.services.check_items_contract import digest
from tests.support import packet_v2 as sample


def declared(domain='MEDICATION', *, target=True):
    class_name, definition = {
        'MEDICATION': ('PPI', '检查所有PPI医嘱'),
        'CHARGE': ('合成收费类别', '检查所有合成收费类别明细'),
        'LABORATORY': ('合成检验类别', '检查所有合成检验类别记录'),
        'SYNTHETIC': ('PPI', '检查所有PPI医嘱'),
    }[domain]
    value = dict(id='target-class', class_name=class_name, definition=definition,
        source_set_refs=['target-source'], identity_fields=['name'], check_ids=['c1'], confirmed=True,
        source_locator=sample.LOC, guideline_locators=[dict(doc_id='guide')],
        source_lookup=dict(tool_name='read_drug_label', field_bindings=dict(name='name'), sections=['成份']))
    if target:
        value.update(purpose='target', target_binding=dict(author_quote=definition,
            source_rows_hash=digest(dict(selections=[dict(data_types=[domain],name_field='name',source_locator=sample.LOC)])),
            source_ids=[domain],source_data_types={domain:[domain]}))
    return value


def fixture(domain='MEDICATION', *, states=('member','non_member','unknown')):
    rows = [sample.row(n, name='对象'+str(n)) for n in range(1,len(states)+1)]
    for row in rows:
        row['data_type'] = domain
    snapshot = sample.snapshot(rows, sample.version(1))
    snapshot['target_source_rows'] = dict(selections=[dict(data_types=[domain],name_field='name',source_locator=sample.LOC)])
    declaration = declared(domain)
    if domain != 'MEDICATION':
        declaration['source_lookup'] = dict(tool_name='synthetic_reference',
            field_bindings=dict(name='name'), sections=['分类'])
    snapshot['packet_v2']['fact_preparation']['classifications'] = [declaration]
    snapshot['snapshot_hash'] = digest({k:v for k,v in snapshot.items() if k!='snapshot_hash'})
    identities = []
    for n,row in enumerate(rows,1):
        window = dict(source_id='window'+str(n),text='原始资料明确说明对象类别归属。',material_kind='reference',complete=True,
            source=dict(document_id='label'+str(n),chunk_id='chunk'+str(n),parse_run_id='parse',
                projection_id='projection',source_ref='preview-ref'+str(n),start=0,end=18))
        identities.append(dict(identity_id='identity'+str(n), identity=dict(name=row['raw_fields']['name']),
            rows=[dict(row_id=row['row_id'],raw_fields=deepcopy(row['raw_fields']),context_fields=['name'])], sources=[window]))
    plan = classes.plan(sample.frozen(sample.version(1)),identities,[declaration],run_id='authoring-scope')
    results = []
    for segment in plan['segments']:
        import json
        items = []
        for iid,cid in segment['expected_cells']:
            index = int(iid.replace('identity',''))-1
            items.append(dict(identity_id=iid,class_id=cid,state=states[index],reason='合成类别出处',
                basis=[] if states[index]=='unknown' else [dict(source_id='window'+str(index+1),quote='明确说明对象类别归属')]))
        results.append(classes.process(segment,dict(finish_reason='stop',content=json.dumps(dict(items=items)),tool_calls=[])))
    result = classes.finalize(plan, results)
    return snapshot, declaration, result


def replay_runtime_scope(snapshot, result, version, *, sample_receipt=None):
    """Replay the live scope owner with a frozen classifier response and a local run receipt."""
    from app.core import database
    from app.services import authoring_target_scope_receipts as authoring
    from app.services import packet_classification_sources as sources, packet_narrative_runtime as narrative
    from app.services import packet_target_runtime as runtime
    options = {}
    conn = Mock()
    host = SimpleNamespace(run_id='fresh-run', item_input=SimpleNamespace(context={'version_id': 'record'},
        source_enumeration={'complete': True}))
    preparation = dict(host_pairs={}, coverage={})

    def persist(_, __, params):
        options[params[0]] = database.loads_json(params[1], {})
        options['_packet_run_input_hash'] = params[2]

    def replay(*args, **kwargs):
        if sample_receipt is not None:
            raise AssertionError('A saved sample must not call classification again')
        return dict(classification_result=result, classification_ref={})

    with patch.object(database, 'fetch_one', side_effect=lambda *a: dict(inputs_json={}, options_json=deepcopy(options))), \
            patch.object(database, 'execute', side_effect=persist), \
            patch.object(authoring, 'load_generation_receipt', return_value=sample_receipt), \
            patch.object(sources, 'inventory', return_value=result['identities']), \
            patch.object(sources, 'read', side_effect=lambda _, identity, *a: identity), \
            patch.object(sources, 'revalidate'), \
            patch.object(narrative, 'prepare_classifications', side_effect=replay) as classify:
        prepared = runtime.prepare(conn, host, version, snapshot['packet_v2'], snapshot, preparation, None,
            Mock(side_effect=AssertionError('No model transport')), {}, Mock())
    assert classify.call_count == int(sample_receipt is None)
    assert prepared['target_selection'] == options[runtime.RUN_SCOPE_KEY]['receipt']
    return prepared['target_selection']


class TargetSelection(unittest.TestCase):
    def test_fresh_material_uses_selected_skill_version_policy_and_saved_receipts_keep_theirs(self):
        from app.services import packet_classification_sources as sources
        from app.services import packet_v2_contract as contract
        from app.services.general_task_service import freeze_packet_run_options
        from app.services.patient_record_publish_service import version_fingerprint
        from app.services.per_check_packet_contract import INTERNAL_KEY

        version = sample.version(1)
        declaration = declared('SYNTHETIC')
        declaration.update(source_set_refs=['target:SYNTHETIC'], guideline_locators=[], definition_basis='drug_label')
        version['skill_config']['material_plan']['fact_preparation']['classifications'] = [declaration]
        version['tool_runtime_tools'] = dict(schema_version='tool_runtime_tools_v1', enabled_tools=['read_drug_label'])
        version['authoring_meta_json'] = version['authoring_meta']
        route = dict(**sample.ROUTE, capacity_contract=sample.frozen()['capacity_contract'])
        identity = dict(identity_id='new-material-drug', purpose='target')
        for enabled in (False, True, False):
            with self.subTest(enabled=enabled), patch.object(contract, 'freeze_route', return_value=route), \
                    patch('app.services.per_check_packet_retrieval.freeze_references', return_value=[]):
                selected = deepcopy(version)
                selected['skill_version_id'] = 'new' if enabled else 'old'
                if enabled:
                    selected['authoring_meta'][sources.TARGET_LABEL_MATCHING_KEY] = sources.TARGET_LABEL_MATCHING_POLICY
                selected['authoring_meta_json'] = selected['authoring_meta']
                options = {}
                freeze_packet_run_options(selected, 'new-record-run', options)
                frozen = options[INTERNAL_KEY]
                self.assertEqual(frozen['classification_request_contract'], classes.NAME_INFERENCE_CONTRACT)
                self.assertEqual(sources.TARGET_LABEL_MATCHING_KEY in contract.bound_content(frozen), enabled)
                with sources.matching_policy(frozen):
                    self.assertEqual(sources.target_variants(identity), enabled)
                    self.assertFalse(sources.target_variants(dict(identity, purpose='background')))
                if enabled:
                    self.assertNotEqual(frozen['content_hash'], version_fingerprint(version))
        for saved_variant in (False, True):
            receipt = dict(classification_request_contract=classes.NAME_INFERENCE_CONTRACT,
                identities=[dict(identity, **({'label_variant_lookup': True} if saved_variant else {}))])
            with sources.replay_target_matching(receipt):
                self.assertEqual(sources.target_variants(identity), saved_variant)

    def test_new_and_reused_runs_follow_the_selected_version_even_after_rollback(self):
        from app.services import packet_target_selection as target
        snapshot, declaration, classification = fixture()
        legacy = target.build_receipt(snapshot, declaration, classification, schema_version=target.LEGACY_SCHEMA)
        latest = target.build_receipt(snapshot, declaration, classification)
        for version_id, schema, sample_receipt in (('published-old', target.LEGACY_SCHEMA, latest),
                ('newly-published', target.SCHEMA, legacy), ('published-old', target.LEGACY_SCHEMA, latest)):
            version_snapshot = deepcopy(snapshot)
            if schema == target.SCHEMA:
                version_snapshot['packet_v2']['fact_preparation']['target_selection_schema'] = target.SCHEMA
            version_snapshot['snapshot_hash'] = digest({k: v for k, v in version_snapshot.items() if k != 'snapshot_hash'})
            for reused in (None, sample_receipt):
                with self.subTest(version_id=version_id, reuse=bool(reused)):
                    receipt = replay_runtime_scope(version_snapshot, classification, {'skill_version_id': version_id},
                                                   sample_receipt=reused)
                    self.assertEqual(receipt['schema_version'], schema)
                    self.assertEqual(receipt['classification_result'], classification)
                    expected = [('o1', 'c1')] if schema == target.SCHEMA else [('o1', 'c1'), ('o3', 'c1')]
                    self.assertEqual(target.active_pairs(version_snapshot, receipt), expected)

    def test_explicit_target_declaration_is_accepted_and_background_dump_is_unchanged(self):
        parsed = Classification.model_validate(declared()).model_dump()
        self.assertEqual(parsed['purpose'], 'target')
        self.assertEqual(parsed['target_binding']['author_quote'], '检查所有PPI医嘱')
        old = Classification.model_validate(declared(target=False)).model_dump()
        self.assertNotIn('purpose', old)
        self.assertNotIn('target_binding', old)

    def test_three_domains_check_members_and_keep_scope_unknown_separate(self):
        from app.services import packet_target_selection as target
        for domain in ('MEDICATION','CHARGE','LABORATORY'):
            snapshot, declaration, result = fixture(domain)
            receipt = target.build_receipt(snapshot, declaration, result)
            self.assertEqual(receipt['counts'], dict(candidate=3,included=1,excluded=1,unknown=1))
            self.assertEqual(target.active_pairs(snapshot, receipt), [('o1','c1')])
            self.assertEqual(snapshot['object_ids'], ['o1','o2','o3'])
            self.assertEqual([d['state'] for d in receipt['decisions']], ['included','excluded','unknown'])
            self.assertEqual(receipt['classification_result'], result)

    def test_background_class_has_no_target_authority(self):
        from app.services import packet_target_selection as target
        snapshot, declaration, result = fixture()
        declaration.pop('purpose');declaration.pop('target_binding')
        with self.assertRaises(ValueError):
            target.build_receipt(snapshot, declaration, result)

    def test_candidate_and_source_drift_is_rejected_and_run_identity_is_neutral(self):
        from app.services import packet_target_selection as target
        snapshot, declaration, result = fixture()
        receipt = target.build_receipt(snapshot,declaration,result)
        rerun = deepcopy(snapshot)
        rerun['run_id'] = 'different-run'
        self.assertEqual(target.candidate_manifest(snapshot),target.candidate_manifest(rerun))
        self.assertEqual(target.active_pairs(rerun,receipt), [('o1','c1')])
        rerun['objects'][0]['members'][0]['raw_fields']['name'] = 'changed'
        with self.assertRaises(ValueError):target.active_pairs(rerun,receipt)
        changed = deepcopy(receipt)
        changed['decisions'][1]['state'] = 'included'
        with self.assertRaises(ValueError):target.active_pairs(snapshot,changed)

    def test_target_source_mapping_cannot_duplicate_or_expand_selected_types(self):
        bad=declared();bad['target_binding']['source_ids'].append('other')
        bad['target_binding']['source_data_types']['other']=['MEDICATION']
        with self.assertRaises(ValueError):Classification.model_validate(bad)
        from app.services import packet_target_selection as target
        snapshot,declaration,result=fixture()
        changed=deepcopy(snapshot);changed['target_source_rows']['selections'][0]['data_types']=['UNSELECTED']
        with self.assertRaises(ValueError):target.build_receipt(changed,declaration,result)

    def test_new_record_pending_stop_retains_every_candidate_without_a_classifier(self):
        from app.services import packet_target_runtime as owner,packet_target_selection as target
        snapshot,declaration,result=fixture()
        f=sample.frozen();f['fact_preparation']['classifications']=[declaration]
        f['fact_preparation']['target_selection_schema'] = target.SCHEMA
        value=dict(state='pending',candidate_snapshot_hash=snapshot['snapshot_hash']);value['hash']=digest(value)
        prepared=owner.terminal_preparation(snapshot,f,value,run_id='stopped-run',reason='cancelled')
        self.assertEqual(prepared['target_selection']['counts'],dict(candidate=3,included=0,excluded=0,unknown=3))
        self.assertEqual(target.active_pairs(snapshot,prepared['target_selection']),[])
        self.assertEqual(value['state'],'pending');self.assertNotIn('receipt',value)
        legacy = target.unknown_receipt(f, snapshot, owner.rows(snapshot), run_id='stopped-run', reason='cancelled',
            schema_version=target.LEGACY_SCHEMA)
        prepared['target_selection'] = prepared['coverage']['target_selection'] = legacy
        owner.validate_pending_preparation(snapshot, f, value, prepared, run_id='stopped-run')
        self.assertEqual(len(target.active_pairs(snapshot, legacy)), 3)

    def test_pending_stop_of_older_run_retains_frozen_inhalation_identity(self):
        from app.services import packet_classification_sources as sources, packet_target_selection as target
        from app.services.material_blocks import label_catalog
        snapshot,declaration,_=fixture()
        member=snapshot['objects'][0]['members'][0]
        member['raw_fields'].update(name='吸入用合成甲溶液',route='雾化吸入')
        f=sample.frozen()
        f['fact_preparation']['classifications']=[declaration]
        f['classification_request_contract']=classes.REQUEST_CONTRACT
        with label_catalog.replay_legacy_matching():
            identity=sources.normalize(member['raw_fields'],declaration['source_lookup'])
        expected=digest(dict(tool_name='read_drug_label',identity=identity,unresolved_row=None))
        saved=target.unknown_receipt(f,snapshot,[member],run_id='old-in-flight',reason='cancelled')
        self.assertEqual(saved['classification_result']['identities'][0]['identity_id'],expected)

    def test_saved_v2_receipt_replays_original_glyph_identity_under_a_new_version(self):
        from app.services import packet_classification_sources as sources, packet_target_selection as target

        snapshot, declaration, _ = fixture()
        member = snapshot['objects'][0]['members'][0]
        member['raw_fields'].update(name='合成奧名')
        frozen = sample.frozen()
        frozen['fact_preparation']['classifications'] = [declaration]
        frozen['classification_request_contract'] = classes.NAME_INFERENCE_CONTRACT
        frozen[sources.TARGET_LABEL_MATCHING_KEY] = sources.TARGET_LABEL_MATCHING_V1
        latest = dict(frozen, **{sources.TARGET_LABEL_MATCHING_KEY: sources.TARGET_LABEL_MATCHING_POLICY})

        def inventory(spec):
            return sources.inventory(spec, [member], {member['row_id']}, complete=True, purpose='target')[0]

        def receipt(spec):
            identity = dict(inventory(spec), sources=[], gap_codes=['cancelled'], source_authority_hash='frozen-source')
            plan = classes.plan(spec, [identity], [declaration], run_id='original')
            return target.build_receipt(snapshot, declaration, classes.finalize(plan, []))

        saved = receipt(frozen)
        original = saved['classification_result']['identities'][0]
        self.assertEqual(original['identity']['generic_name'], '合成奧名')
        new = receipt(latest)
        folded = new['classification_result']['identities'][0]
        self.assertEqual(folded['identity']['generic_name'], '合成奥名')
        self.assertEqual(new['classification_result'][sources.TARGET_LABEL_MATCHING_KEY], sources.TARGET_LABEL_MATCHING_POLICY)
        with target.matching_policy(saved):
            replayed = inventory(latest)
        self.assertEqual(replayed['identity_id'], original['identity_id'])
        target.bind_delivery(snapshot, saved, [dict(replayed, sources=[], source_authority_hash='frozen-source')])
        with target.matching_policy(new):
            self.assertEqual(inventory(frozen)['identity_id'], folded['identity_id'])

    def test_packet_pages_report_and_saved_validation_share_active_pairs(self):
        from app.services import packet_target_selection as target
        from app.services import packet_v2_input as inputs, packet_layered_evidence as layered
        snapshot,declaration,result = fixture()
        receipt = target.build_receipt(snapshot,declaration,result)
        prep = sample.preparation([sample.row(n) for n in range(1,4)])
        prep['target_selection'] = receipt
        prep['coverage']['target_selection'] = receipt
        f = sample.frozen(sample.version(1))
        page_plan = inputs.pages(f,snapshot,prep,input_cap=100000)
        self.assertEqual([tuple(pair) for page in page_plan['pages'] for pair in page['target_pairs']],
            [('o1','c1')])
        report,_ = layered.report(snapshot,{}, {},metadata=dict(preparation_coverage=prep['coverage']))
        self.assertEqual(report['completion']['expected_pairs'],1)
        self.assertEqual(report['coverage_snapshot']['object_ids'],['o1','o2','o3'])
        self.assertEqual(report['completion']['automatic_pairs'],0)
        layered.validate_saved(report)
        rendered = layered.render(report)
        self.assertIn('范围未能确认 1 条，请人工核对。', rendered)
        self.assertIn('对象3', rendered)
        self.assertNotIn('对象2', rendered)
        for states, verdict in [(('unknown',), '范围未能确认'), (('non_member',), '无对象')]:
            empty, declared, saved = fixture(states=states)
            report, _ = layered.report(empty, {}, {}, metadata=dict(preparation_coverage={
                'target_selection': target.build_receipt(empty, declared, saved)}))
            self.assertEqual(report['completion']['expected_pairs'], 0)
            self.assertEqual(report['overall_verdict'], verdict)
            layered.validate_saved(report)


if __name__ == '__main__':unittest.main()
