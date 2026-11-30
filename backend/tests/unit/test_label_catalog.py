"""Exact-card adversarial fixtures: no live model or clinical content."""
from tests.support import test_env  # noqa: F401
from contextlib import contextmanager
from copy import deepcopy
import json
import unittest
from unittest.mock import Mock, patch
from app.services.material_blocks import label_catalog as cards, label_sections as labels, medication_lookup as lookup
from app.services.document_identity_extractor import extract, snapshot, digest
from app.services.document_retrieval_projection_service import chunk_text_hash
from app.services.document_version_scope_service import CanonicalDocumentScope
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.material_blocks.run_budget import RunBudget


def document(key='d', name='某药口服溶液', manufacturer='甲厂', specs=None, reason=None, text=None):
    text = text or '【用法用量】每日核对。\n【儿童用药】核对体重。'
    row = dict(doc_id=key,source_file_id='f',doc_title='任意文件名',doc_type='drug_label',file_sha256='f',
        active_parse_run_id='p',active_retrieval_projection_id='r',active_projection_hash='h',
        identity_card_state='confirmed',identity_card_revision=2,source_version_state='current')
    hit=dict(text=text,evidence_text=text,source_ref=dict(char_start=0,char_end=len(text)),
        source_unit_id='u',page_no=1,chunk_id='c',kb_chunk_id='c',chunk_order=0,evidence_text_hash=chunk_text_hash(text))
    with patch('app.retrieval.linearrag.medical_ner._optional_spacy_ner',return_value=[]):
        card=extract(row,[hit])
    card['product'].update(generic_name=name,dosage_form=cards.name_form(name)[1],manufacturer=manufacturer,
        specifications=specs or ['5mg'],approval_number='国药准字H20250001')
    row['identity_card_json']=card
    doc=dict(doc_id=key,card=card,card_revision=2,card_hash=digest(card),source_version='v1',source_snapshot=snapshot(row),reason=reason)
    return doc,row,hit


@contextmanager
def reader_fixture(docs, row):
    from app.services import document_retrieval_gateway as gateway
    reader=labels.LabelReader(Mock(),'run','actor',HostReceiptRegistry(request_id='test',run_id='run'))
    documents=[d[0] for d in docs]
    choice=cards.select(row,documents)
    choice.pop('selected')
    reader.documents=documents
    reader.scope=dict(selections={cards.group_key(row):choice},transition=dict(mode='confirmed_only',unconfirmed_preview=False),preferences_revision=0)
    def scope(*args,**kwargs):
        doc_id=kwargs.get('requested_scope',args[2] if len(args)>2 else None).requested_doc_ids[0]
        result=Mock(canonical_scopes=[CanonicalDocumentScope(doc_id,'p','r')])
        result.authoritative_doc_title.return_value='任意文件名'
        return result
    from contextlib import nullcontext
    with patch('app.services.material_blocks.transaction.bounded_lock_wait',return_value=nullcontext()), patch.object(cards,'inventory',return_value=documents), \
         patch('app.services.document_identity_extractor.load_document',side_effect=lambda conn,key,**kw: next(d[1] for d in docs if d[0]['doc_id']==key)), \
         patch.object(gateway,'resolve_retrieval_scope',side_effect=scope), \
         patch.object(gateway,'fetch_evidence',side_effect=lambda conn,**kw:[d[2] for d in docs if d[0]['doc_id']==kw['exact_evidence_scope'].doc_id]):
        yield reader


class VariantCharacters(unittest.TestCase):
    def test_traditional_or_variant_characters_match_the_same_name_and_form(self):
        from app.services.text_variant_fold import fold_variants
        # One character to one character: offsets in the original stay valid.
        self.assertEqual(len(fold_variants('甲乙奧丙註射液')), len('甲乙奧丙註射液'))
        self.assertEqual(cards.name_form('注射用甲奧乙鈉'), cards.name_form('注射用甲奥乙钠'))
        self.assertEqual(cards.name_form('甲乙膠囊')[1], '胶囊')
        self.assertEqual(cards.norm('甲奧'), cards.norm('甲奥'))
        # Frozen receipts replay with the matching policy they were made under.
        with cards.replay_legacy_matching():
            self.assertNotEqual(cards.name_form('注射用甲奧乙鈉')[0], cards.name_form('注射用甲奥乙钠')[0])


class Selection(unittest.TestCase):
    def test_request_completeness_only_counts_related_pending_products(self):
        request = dict(name='某药口服溶液', approval_number='A')
        for product, complete in [
                (dict(generic_name='另一药片', approval_number='B'), True),
                (dict(generic_name='某药片', approval_number='B'), False),
                (dict(generic_name='另一药片', approval_number='A'), False),
                (dict(approval_number='A'), False), (dict(approval_number='B'), True),
                ({}, True), (dict(generic_name='  '), True)]:
            with self.subTest(product=product):
                self.assertEqual(cards.identities_complete([dict(product=product)], request), complete)
        self.assertFalse(cards.identities_complete([dict(product={})]))

    def test_inhalation_route_matches_only_confirmed_inhalation_forms(self):
        for name, generic_name, form in (
                ('吸入用合成甲溶液', '合成甲', '吸入溶液'),
                ('吸入用合成乙混悬液', '合成乙', '吸入用混悬液'),
                ('合成丙吸入气雾剂', '合成丙', '吸入气雾剂')):
            doc = document(name=generic_name)
            doc[0]['card']['product']['dosage_form'] = form
            for route in ('雾化吸入', '吸入'):
                with self.subTest(name=name, route=route):
                    self.assertIsNotNone(self.choice(dict(name=name, route=route), [doc])['selected'])
            self.assertIsNone(self.choice(dict(name=name, route='口服'), [doc])['selected'])
        oral = document(name='合成甲口服溶液')
        self.assertIsNone(self.choice(dict(name='合成甲口服溶液', route='雾化吸入'), [oral])['selected'])
        self.assertFalse(cards.route_matches_form('混悬液', cards.route('雾化吸入')))

    def test_legacy_receipt_replay_keeps_matching_and_absence_semantics(self):
        pending = [dict(product={})]
        row = dict(name='吸入用合成甲溶液', route='雾化吸入')
        with cards.replay_legacy_matching():
            self.assertFalse(cards.identities_complete(pending, row))
            self.assertFalse(cards.route_matches_form('吸入用溶液', cards.route(row['route'])))
            legacy_key = digest([cards.product_input(row), row['name'], None])
        self.assertTrue(cards.identities_complete(pending, row))
        self.assertTrue(cards.route_matches_form('吸入用溶液', cards.route(row['route'])))
        self.assertEqual(cards.group_key(row),legacy_key)

    def test_unrelated_unconfirmed_documents_do_not_mask_absence(self):
        docs = [document(name='另一药片',reason='label_unconfirmed')[0]]
        choice = cards.catalog_choice(dict(name='某药片'), docs, {}, None, True)
        self.assertEqual(choice['reason_codes'], ['no_drug_label'])
        related_pending = [document(name='某药片',reason='label_unconfirmed')[0]]
        self.assertEqual(cards.catalog_choice(dict(name='某药片'), related_pending, {}, None, False)['reason_codes'],
                         ['label_unconfirmed'])
        superseded = [document(name='另一药片',reason='label_superseded')[0]]
        self.assertEqual(cards.catalog_choice(dict(name='某药片'), superseded, {}, None, True)['reason_codes'],
                         ['label_catalog_unavailable'])

    def choice(self,row,docs,**kwargs):
        return cards.select(row,[d[0] for d in docs],**kwargs)

    def test_shared_strength_rules_select_without_changing_printed_identity(self):
        from tests.unit.test_label_specification import EQUIVALENT, DIFFERENT
        for expected, cases in ((True, EQUIVALENT), (False, DIFFERENT)):
            for request, stored in cases:
                with self.subTest(request=request, stored=stored):
                    specs = stored if isinstance(stored, list) else [stored]
                    doc = document(specs=specs)
                    before = deepcopy(doc)
                    result = self.choice(dict(name='某药口服溶液', specifications=request), [doc])
                    self.assertEqual(result['selected'] is not None, expected)
                    self.assertEqual(doc, before)

    def test_procurement_modifier_keeps_salt_combination_and_exact_form(self):
        a=document(name='注射用头孢噻肟钠'); b=document('b',name='头孢噻肟片')
        r=self.choice(dict(name='注射用头孢噻肟钠（国采）',manufacturer='甲厂',specification='5mg'),[a,b])
        self.assertEqual(r['selected']['doc_id'],'d')
        self.assertEqual(self.choice(dict(name='头孢噻肟钠片'),[a,b])['reason_codes'],['no_exact_product_label'])
        self.assertEqual(self.choice(dict(name='复方头孢噻肟钠片'),[a,b])['reason_codes'],['no_drug_label'])

    def test_manufacturer_strength_approval_holder_and_ingredients_are_constraints(self):
        a=document(); b=document('b',manufacturer='乙厂',specs=['10mg'])
        for field,value in [('manufacturer','乙厂'),('specification','10mg')]:
            with self.subTest(field=field):
                self.assertEqual(self.choice(dict(name='某药口服溶液',**{'manufacturer':'乙厂','specification':'10mg',field:value}),[a,b])['selected']['doc_id'],'b')
        for field,value in [('manufacturer','丙厂'),('specification','20mg'),('approval_number','bad'),
                            ('marketing_authorization_holder','丙厂'),('ingredient_qualifier','复方')]:
            self.assertEqual(self.choice(dict(name='某药口服溶液',**{'manufacturer':'乙厂','specification':'10mg',field:value}),[a,b])['reason_codes'],['no_exact_product_label'])

    def test_unique_card_accepts_missing_order_strength_and_manufacturer(self):
        for row in [dict(name='某药口服溶液'), dict(name='某药口服溶液',manufacturer='甲厂'),
                    dict(name='某药口服溶液',specification='5mg')]:
            self.assertEqual(self.choice(row,[document()])['selected']['doc_id'],'d')
        row=dict(name='某药口服溶液',approval_number='国药准字H20250001')
        self.assertEqual(self.choice(row,[document()])['selected']['doc_id'],'d')

    def test_multi_manufacturer_and_multi_strength_are_not_averaged(self):
        self.assertEqual(self.choice(dict(name='某药口服溶液'),[document(),document('b',manufacturer='乙厂')])['reason_codes'],['needs_product_confirmation'])
        self.assertEqual(self.choice(dict(name='某药口服溶液'),[document(specs=['5mg','10mg'])])['selected']['doc_id'],'d')
        self.assertEqual(self.choice(dict(name='某药口服溶液',manufacturer='甲厂'),[document(manufacturer=None)])['reason_codes'],['no_exact_product_label'])

    def test_projected_name_not_original_span_is_product_identity(self):
        row = dict(name='注射用头孢噻肟钠（国采）', name_raw='无结构原始跨度')
        d = document(name='注射用头孢噻肟钠', specs=['1.0g', '2.0g'])
        self.assertEqual(cards.product_input(row)['generic_name'], '头孢噻肟钠')
        self.assertTrue(cards.related(row, d[0]['card']))
        self.assertEqual(self.choice(row, [d])['selected']['doc_id'], 'd')
        for name in ('头孢噻肟钠片', '头孢噻肟', '复方头孢噻肟钠'):
            self.assertIsNone(self.choice(dict(name=name), [d])['selected'])

    def test_unknown_form_never_selects_injection_from_bare_name(self):
        self.assertEqual(self.choice(dict(name='某药'), [document(name='某药注射液')])['reason_codes'],
                         ['needs_product_confirmation'])

    def test_internal_ingredient_qualifier_is_not_stripped_by_legacy_helper(self):
        row = dict(name='某药(钠盐)口服溶液')
        self.assertEqual(cards.product_input(row)['generic_name'], '某药(钠盐)')
        self.assertIsNone(self.choice(row, [document()])['selected'])

    def test_product_qualifiers_survive_and_select_only_the_named_variant(self):
        from app.services.patient_record_medication_vocabulary import strip_name_notes
        for stem, qualifier in [('注射用紫杉醇', '白蛋白结合型'), ('注射用某药', '冻干型'),
                ('某药注射液', '脂质体'), ('某药片', 'II'), ('某药片', 'Ⅲ'),
                ('复方氨基酸注射液', '9AA'), ('复方氨基酸注射液', '18AA-V-SF')]:
            with self.subTest(qualifier=qualifier):
                name = stem + '（' + qualifier + '）'
                qualified = document('q', name=name)
                other = document('other', name=stem + '(I)')
                plain = document('plain', name=stem)
                self.assertEqual(strip_name_notes(name + '（国采）'), (stem + '(' + qualifier + ')', ['（国采）']))
                result = self.choice(dict(name=name + '（国采）'), [plain, other, qualified])
                self.assertEqual(result['selected']['doc_id'], 'q')
                self.assertEqual(self.choice(dict(name=stem), [qualified, other])['reason_codes'], ['needs_product_confirmation'])
                self.assertEqual(self.choice(dict(name=stem), [plain, qualified])['reason_codes'], ['needs_product_confirmation'])
                self.assertIsNone(self.choice(dict(name=stem + '(IV)'), [qualified])['selected'])
                self.assertEqual(qualified[0]['card']['product']['generic_name'], name)

    def test_missing_qualifier_cannot_be_filled_by_hospital_preference(self):
        a = document(name='某药片(I)'); b = document('b', name='某药片(II)')
        pref = dict(products={'p': dict(hospital_id='here', doc_id='b', card_revision=2,
            card_hash=b[0]['card_hash'], source_snapshot=b[0]['card']['source_snapshot'])})
        self.assertEqual(self.choice(dict(name='某药片'), [a,b], preferences=pref,
            hospital_id='here')['reason_codes'], ['needs_product_confirmation'])

    def test_actual_notes_are_still_opaque_and_not_product_qualifiers(self):
        from app.services.patient_record_medication_vocabulary import strip_name_notes
        for note in ('进口', '国产', '限二线', '某品牌', '厂家', '冲洗用'):
            with self.subTest(note=note):
                self.assertEqual(strip_name_notes('某药片（' + note + '）'), ('某药片', ['（' + note + '）']))
                self.assertEqual(self.choice(dict(name='某药片（' + note + '）'), [document(name='某药片')])['reason_codes'],
                    ['needs_product_confirmation'])

    def test_confirmed_default_excluded_card_is_not_eligible(self):
        d, row, _ = document()
        row['default_retrieval_excluded'] = True
        self.assertEqual(cards.qualifies(row), 'source_default_excluded')

    def test_opaque_notes_and_unknown_route_require_confirmation_or_gap(self):
        self.assertEqual(self.choice(dict(name='某药口服溶液（某品牌）'),[document()])['reason_codes'],['needs_product_confirmation'])
        self.assertEqual(self.choice(dict(name='某药口服溶液',route='静脉滴注'),[document()])['reason_codes'],['no_exact_product_label'])

    def test_hospital_preference_requires_same_site_and_confirmed_card_content(self):
        a=document(); b=document('b',manufacturer='乙厂')
        pref=dict(products={'p':dict(hospital_id='here',doc_id='b',card_revision=2,card_hash=b[0]['card_hash'],source_snapshot=b[0]['source_snapshot'])})
        row=dict(name='某药口服溶液')
        self.assertEqual(self.choice(row,[a,b],preferences=pref,hospital_id='here')['selection_reason'],'hospital_preferred_product')
        for site in ('there',None):
            self.assertIn('needs_product_confirmation',self.choice(row,[a,b],preferences=pref,hospital_id=site)['reason_codes'])
        pref['products']['p']['card_revision']=1
        self.assertEqual(self.choice(row,[a,b],preferences=pref,hospital_id='here')['selection_reason'],'hospital_preferred_product')
        pref['products']['p']['source_snapshot']={**b[0]['source_snapshot'],'projection_id':'rebuilt'}
        self.assertEqual(self.choice(row,[a,b],preferences=pref,hospital_id='here')['selection_reason'],'hospital_preferred_product')
        pref['products']['p']['card_hash']='changed-card'
        self.assertIn('needs_product_confirmation',self.choice(row,[a,b],preferences=pref,hospital_id='here')['reason_codes'])
        self.assertEqual(self.choice(dict(name='某药口服溶液',manufacturer='甲厂',specification='5mg'),[a,b],preferences=pref,hospital_id='here')['selected']['doc_id'],'d')

    def test_negative_states_never_read_and_missing_fields_are_unknown(self):
        for reason in ('label_unconfirmed','label_superseded','label_source_changed','label_not_current'):
            self.assertEqual(self.choice(dict(name='某药口服溶液'),[document(reason=reason)])['reason_codes'],[reason])
        d=document(); d[0]['card']['product']['manufacturer']=None
        self.assertEqual(self.choice(dict(name='某药口服溶液'),[d])['reason_codes'],['needs_product_confirmation'])

    def test_grouping_preserves_explicit_products(self):
        base=dict(name='某药口服溶液',classification='drug')
        rows=[dict(base,entry_id=str(i),manufacturer=m,specification=s) for i,(m,s) in enumerate([('甲','5mg'),('乙','5mg'),('乙','10mg')])]
        reader=Mock(return_value=dict(results=[],matched_doc_ids=[],reason_codes=['label_unconfirmed']))
        tools=Mock(executors={})
        packets=lookup.lookup([dict(block_id='record.medications',items=rows)],tools,RunBudget(),label_reader=reader)
        self.assertEqual(len(packets),3);tools.dispatch.assert_not_called()

    def test_general_search_cannot_reintroduce_labels(self):
        tools=Mock();tools.dispatch.return_value.payload=dict(ok=True,results=[
            dict(source_ref='bad',doc_id='x',doc_title='近似产品说明书',content='wrong'),
            dict(source_ref='good',doc_id='g',doc_title='指南',content='general')])
        reader=Mock(return_value=dict(results=[],matched_doc_ids=[],reason_codes=['no_exact_product_label']))
        p=lookup.lookup([dict(block_id='record.medications',items=[dict(entry_id='a',name='某药',classification='drug')])],tools,RunBudget(),label_reader=reader)
        self.assertEqual([h['source_ref'] for h in p[0]['payload']['results']],['good'])
        self.assertEqual(p[0]['reason_codes'],['no_exact_product_label'])


class Reader(unittest.TestCase):
    def test_card_anchor_reads_opaque_title_and_missing_children_never_supplements_iv(self):
        a=document(text='【用法用量】每日核对。');b=document('b',name='某药注射液')
        row=dict(name='某药口服溶液',manufacturer='甲厂',specification='5mg')
        with reader_fixture([a,b],row) as reader:
            result=reader(row)
        self.assertEqual(result['matched_doc_ids'],['d'])
        self.assertEqual([h['section_name'] for h in result['results']],['用法用量'])
        self.assertIn('label_pediatric_missing',result['reason_codes'])
        self.assertEqual(result['results'][0]['card_revision'],2)

    def test_confirmed_section_crosses_pages_with_exact_original_slices(self):
        from app.services import document_retrieval_gateway as gateway
        a=document(text='【用法用量】每日核对。')
        h2={**a[2], 'text':'跨页继续。\n【儿童用药】核对体重。', 'source_unit_id':'v', 'page_no':2,
            'chunk_id':'c2', 'kb_chunk_id':'c2', 'chunk_order':1}
        h2['evidence_text']=h2['text']; h2['evidence_text_hash']=chunk_text_hash(h2['text'])
        h2['source_ref']=dict(char_start=0,char_end=len(h2['text']))
        with patch('app.retrieval.linearrag.medical_ner._optional_spacy_ner',return_value=[]):
            card=extract(a[1],[a[2],h2])
        card['product']=deepcopy(a[0]['card']['product'])
        a[0]['card']=card;a[0]['card_hash']=digest(card);a[1]['identity_card_json']=card
        row=dict(name='某药口服溶液',manufacturer='甲厂',specification='5mg')
        with reader_fixture([a],row) as reader,patch.object(gateway,'fetch_evidence',return_value=[a[2],h2]):
            result=reader(row)
        doses=[h for h in result['results'] if h['section_name']=='用法用量']
        self.assertEqual([h['page_no'] for h in doses],[1,2])
        self.assertEqual(doses[1]['content'],'跨页继续。\n')
        self.assertTrue(all(h['section_complete'] for h in doses))

    def test_order_invalid_and_hash_corrupt_invalidate_entire_section(self):
        for change in ('hash','order','anchor'):
            d=document();section=d[0]['card']['sections'][0]
            if change=='hash':d[2]['evidence_text']='tampered'
            if change=='order':section['fragments'].append(deepcopy(section['fragments'][0]))
            if change=='anchor':section['fragments'][0]['char_start']=-1
            # Keep the frozen and live card equal; the source/chunk/anchor is invalid.
            d[0]['card_hash']=digest(d[0]['card'])
            row=dict(name='某药口服溶液',manufacturer='甲厂',specification='5mg')
            with reader_fixture([d],row) as reader:
                result=reader(row)
            self.assertFalse(any(h['section_name']=='用法用量' for h in result['results']))
            self.assertTrue(set(result['reason_codes']) & {'label_order_unreliable','label_anchor_invalid'})

    def test_file_change_and_replacement_drift_fail_closed(self):
        for field,value in [('identity_card_revision',3),('file_sha256','changed'),('source_file_id','another'),('source_version_state','superseded')]:
            d=document();d[1][field]=value
            row=dict(name='某药口服溶液',manufacturer='甲厂',specification='5mg')
            with reader_fixture([d],row) as reader, patch('app.services.document_file_identity_service.fetch_one',return_value={'count':0,'safe':False}):
                result=reader(row)
            self.assertEqual(result['results'],[]);self.assertEqual(result['reason_codes'],['label_source_changed'])

    def test_automatic_revision_does_not_revoke_same_confirmed_card(self):
        d=document();d[1]['identity_card_revision']=3
        row=dict(name='某药口服溶液',manufacturer='甲厂',specification='5mg')
        with reader_fixture([d],row) as reader, patch('app.services.document_file_identity_service.confirmation_revision_matches', return_value=True):
            result=reader(row)
        self.assertTrue(result['results'])

    def test_no_scope_and_unfrozen_medication_never_fetch(self):
        with patch.object(cards,'load_scope',side_effect=ValueError('label_catalog_scope_unavailable')):
            r=labels.LabelReader(Mock(),'run','actor',Mock())(dict(name='药'))
        self.assertEqual(r['reason_codes'],['label_catalog_scope_unavailable'])
        row=dict(name='某药口服溶液',manufacturer='甲厂',specification='5mg')
        with reader_fixture([document()],row) as reader:
            r=reader(dict(name='别药'))
        self.assertEqual(r['reason_codes'],['label_medication_not_frozen'])

    def test_revoked_acl_and_ambiguous_card_do_not_mint(self):
        row=dict(name='某药口服溶液',manufacturer='甲厂',specification='5mg')
        with reader_fixture([document()],row) as reader,patch.object(cards,'inventory',return_value=[]):
            self.assertEqual(reader(row)['reason_codes'],['label_access_denied'])
            self.assertEqual(list(reader.registry._receipts.values()) if hasattr(reader.registry,'_receipts') else [],[])
        row=dict(name='某药口服溶液')
        with reader_fixture([document(),document('b',manufacturer='乙厂')],row) as reader:
            self.assertEqual(reader(row)['results'],[])


class DoseGate(unittest.TestCase):
    def test_missing_or_partial_exact_dose_cannot_be_reported_checked(self):
        raw=dict(encounter_ref={},facts=[],issues=[],gaps=[],ledger=[dict(entry_id='a',dimensions={
            'dose':dict(verdict='checked',reason='model claim'), 'route':dict(verdict='checked',reason='independent')})])
        candidates=[dict(entry_ids=['a'],selection=dict(transition={'mode':'confirmed_only'}),matched_doc_ids=['d'],reason_codes=['label_unconfirmed'])]
        for sent in ([],[dict(entry_ids=['a'],payload=dict(results=[dict(doc_id='d',section_name='用法用量',section_complete=False)]))]):
            result=lookup.guard_label_dimensions({'report':raw},candidates,sent)
            self.assertEqual(result['ledger'][0]['dimensions']['dose']['verdict'],'not_checked')
            self.assertEqual(result['ledger'][0]['dimensions']['route']['verdict'],'checked')
        delivered=[dict(entry_ids=['a'],payload=dict(results=[dict(doc_id='d',section_name='用法用量',section_complete=True)]))]
        self.assertEqual(lookup.guard_label_dimensions(raw,candidates,delivered),raw)

    def test_presentation_repair_cannot_bypass_missing_label_gate(self):
        raw=dict(encounter_ref={},facts=[],issues=[],gaps=[],ledger=[dict(entry_id='a',dimensions={'dose':' checked ', 'route':{'verdict':'checked'}})])
        candidates=[dict(entry_ids=['a'],selection={'transition':{'mode':'confirmed_only'}},matched_doc_ids=[],reason_codes=['label_unconfirmed'])]
        for value in ({'outer':{'inner':raw}}, json.dumps({'outer':{'inner':raw}}), [raw]):
            result=lookup.guard_label_dimensions(value,candidates,[])
            self.assertEqual(result['ledger'][0]['dimensions']['dose']['verdict'],'not_checked')
            self.assertEqual(result['ledger'][0]['dimensions']['route']['verdict'],'checked')

    def test_incomplete_inventory_never_claims_missing_drug(self):
        r=cards.catalog_choice(dict(name='unknown'),[document()[0]],{},None,False)
        self.assertEqual(r['reason_codes'],['label_catalog_identity_incomplete'])
