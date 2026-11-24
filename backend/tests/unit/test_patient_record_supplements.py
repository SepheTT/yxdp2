"""L6 API + isolated PG contracts; prepared pages and deterministic tables only."""
from tests.support import test_env  # noqa: F401
import asyncio
import copy
import hashlib
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from app.api.deps import get_db, get_current_user
from app.schemas.auth import CurrentUser
from app.schemas.skill_runs import SkillRunCreateRequest, SupplementaryFileInput
from app.services import general_task_service as tasks, skill_run_service as streams
from app.services import patient_record_result_contract as gate, patient_record_run_context as contexts
from app.services.common_result_exit_service import submit_result
from app.services.material_blocks import supplements as sup
from app.services.material_blocks.assembly import DeliverySet
from app.services.material_blocks.runtime import run_record_agent
from app.services.material_blocks.skill_input import CONTRACT, RecordSkillInput
from app.services.tool_loop_budget import ToolLoopBudget
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
from tests.unit import test_skill_run_encounter_contract as s2


class SupplementInputTests(unittest.TestCase):
    def test_strict_roles_confirmation_and_count(self):
        invalid = [dict(file_id='f'), dict(file_id='f',role='sample'),dict(file_id='f',role='patient_data'),
                   dict(file_id='f',role='patient_data',association_confirmed='true'),
                   dict(file_id='f',role='patient_data',association_confirmed=False),
                   dict(file_id='f',role='reference',association_confirmed=True),
                   dict(file_id='f',role='reference',user_id='admin')]
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ValueError): SupplementaryFileInput.model_validate(item)
        with self.assertRaises(ValueError):
            SkillRunCreateRequest(skill_id='s',supplementary_files=[dict(file_id=str(n),role='reference') for n in range(4)])

    def test_optional_encounter_cannot_use_legacy_main_file_and_ordinary_input_is_unchanged(self):
        from app.services.patient_record_skill_input import parse_input
        optional={'input_schema':{'fields':[dict(key='record',type='encounter',required=False)]}}
        with self.assertRaisesRegex(ValueError,'MIXED_INPUT'):
            parse_input(None,optional,{},user_id='actor',input_files=['record.pdf'])
        with self.assertRaisesRegex(ValueError,'SUPPLEMENT_ENCOUNTER_REQUIRED'):
            parse_input(None,{},dict(focus='text'),user_id='actor',supplementary_files=[dict(file_id='f',role='reference')])
        self.assertEqual(parse_input(None,{},dict(focus='text'),user_id='actor',input_files=['f']),({'focus':'text'},None))

    def test_schema_preserves_top_level_raw_shape_in_studio(self):
        from app.api.v1.skill_test import SavedVersionPreviewRequest
        raw=[dict(file_id='f',role='patient_data',association_confirmed=True)]
        run=SkillRunCreateRequest(skill_id='s',general_input={'record':{'encounter_id':'e','version_id':'v'}},supplementary_files=raw)
        preview=SavedVersionPreviewRequest(inputs=run.general_input,supplementary_files=raw)
        self.assertEqual(run.model_dump()['supplementary_files'],preview.model_dump()['supplementary_files'])


class SupplementPG(unittest.TestCase):
    setUpClass = classmethod(s2.EncounterInputPGContracts.setUpClass.__func__)
    tearDownClass = classmethod(s2.EncounterInputPGContracts.tearDownClass.__func__)
    connection = s2.EncounterInputPGContracts.connection
    client = s2.EncounterInputPGContracts.client
    upload = s2.EncounterInputPGContracts.upload
    encounter = s2.EncounterInputPGContracts.encounter
    readable = s2.EncounterInputPGContracts.readable
    raw = s2.EncounterInputPGContracts.raw

    def setUp(self):
        s2.EncounterInputPGContracts.setUp(self)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)

    def file(self, text='项目,结果\n体重,60 kg\n药品,阿司匹林\n', *, owner=None, suffix='.csv'):
        from app.core.storage import get_storage
        fid=uuid.uuid4().hex;key='l6-tests/'+fid+suffix
        get_storage().save(key,text.encode() if isinstance(text,str) else text)
        path=get_storage().local_path(key)
        sha=hashlib.sha256(path.read_bytes()).hexdigest()
        with self.connection() as conn:
            conn.execute('''INSERT INTO files(file_id,original_name,stored_path,storage_key,file_sha256,file_size_bytes,
                uploaded_by,owner_user_id,visibility_scope,source_channel,lifecycle_status,created_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'user','legacy','active','fixture')''',
                (fid,'资料'+suffix,str(path),key,sha,path.stat().st_size,owner or self.owner,owner or self.owner))
        return fid,path

    def launch(self, conn, stream, files, *, user=None, case_id=None, main_files=None, version=None, raw=None):
        user=user or self.owner;version=version or self.version;raw=self.raw() if raw is None else raw
        if stream:
            async def start():
                return await streams.stream_skill_run(conn,self.skill,version,user_id=user,is_admin=False,
                    inputs=raw,input_files=main_files,supplementary_files=files,case_id=case_id,
                    run_purpose='studio_eval')
            run,generator=asyncio.run(start())
            asyncio.run(generator.aclose())
            return run
        return tasks.create_general_task(conn,dict(skill_id=self.sid,general_input=raw,supplementary_files=files,
            input_files=main_files or [],case_id=case_id),user_id=user,is_admin=False)['run_id']

    def activate(self, conn, run):
        context,_,_=contexts.start_run_context(conn,run)
        delivery=DeliverySet(context);packets=sup.prepare(conn,run);delivery.activate(packets)
        return context,delivery,packets

    def draft(self, context, delivery, dimension='medication'):
        patient=next(r for r in delivery.supplement_receipts.values() if r['role']=='patient_data')
        return dict(encounter_ref={k:context[k] for k in ('encounter_id','version_id')},
            facts=[dict(fact_id='s1',dimension=dimension,record_refs=[dict(source_ref=patient['source_ref'])])],
            issues=[],ledger=[],gaps=[])

    def record_input(self, conn, run, *, input_type=RecordSkillInput, material_plan=None,
                     medication_items=(), **options):
        context, _, _ = contexts.start_run_context(conn, run)
        version = {**self.version, 'skill_config_json': {'record_reading_contract': CONTRACT}}
        if material_plan is not None:
            version['skill_config_json']['material_plan'] = material_plan
        identity = {k: context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')}
        read_empty = lambda args: ToolDispatchResult(dict(ok=True, **identity, items=[], has_more=False))
        tools = RuntimeToolSet(schemas=[], executors={name: read_empty for name in
            ('patient_record_list_records', 'patient_record_medication_list', 'patient_record_read_original')})
        if medication_items:
            tools.executors['patient_record_medication_list'] = lambda args: ToolDispatchResult(
                dict(ok=True, **identity, items=list(medication_items), has_more=False))
        return input_type(conn=conn, run_id=run, context=context, version=version, tool_set=tools,
            registry=None, loop_budget=ToolLoopBudget(SimpleNamespace()), prompt='核对资料', user_input='检查', **options)

    def test_record_first_packet_activates_full_supplement_receipt(self):
        file_id, _ = self.file()
        with self.connection() as conn:
            run = self.launch(conn, False, [dict(file_id=file_id, role='patient_data', association_confirmed=True)])
            reader = self.record_input(conn, run)
            sent = reader.message()
            self.assertEqual(reader.delivery.supplement_receipts, {})
            reader.input_sent([sent])
            ref = next(iter(reader.delivery.supplement_receipts))
            draft = dict(encounter_ref={k: reader.context[k] for k in ('encounter_id', 'version_id')},
                facts=[dict(fact_id='s1', dimension='other', record_refs=[dict(source_ref=ref)])],
                issues=[], ledger=[], gaps=[])
            result = reader.finish(draft, terminal=True)
            self.assertEqual(result['status'], 'success', result['audit'])
            self.assertEqual(result['output_object']['facts'][0]['record_refs'][0]['file_id'], file_id)
            other = next(r for r in reader.delivery.supplement_receipts if r != ref)
            receipt = reader.delivery.supplement_receipts[other]
            for field in ('general_run_id', 'document_name', 'channel', 'end'):
                reader.delivery.supplement_receipts[other] = {k:v for k,v in receipt.items() if k != field}
                self.assertEqual(sup.resolve_ref(conn, run, dict(source_ref=other), 'patient_data',
                    reader.delivery)[1], 'supplement_receipt_invalid')
            draft['facts'].append(dict(fact_id='broken', dimension='other', record_refs=[dict(source_ref=other)]))
            draft['issues'].append(dict(problem='{fact:broken}', trigger='{fact:broken}',
                reasoning='待核对', recommendation='请核对', fact_ids=['broken'], basis_refs=[]))
            rejected = reader.finish(draft, terminal=True)
            self.assertEqual(rejected['status'], 'success')
            self.assertIn('supplement_receipt_invalid', [r['reason'] for r in rejected['audit']['rejections']])
            self.assertEqual([f['fact_id'] for f in rejected['output_object']['facts']], ['s1'])
            self.assertEqual(rejected['output_object']['issues'], [])

    def role_review_fixture(self, conn):
        patient_id, _ = self.file('项目,结果\n甲项,已记录\n')
        misplaced_id, misplaced_path = self.file('项目,结果\n乙项,待核对\n')
        reference_id, _ = self.file('要求\n核对原始记录\n')
        run = self.launch(conn, False, [
            dict(file_id=patient_id, role='patient_data', association_confirmed=True),
            dict(file_id=misplaced_id, role='patient_data', association_confirmed=True),
            dict(file_id=reference_id, role='reference'),
        ])
        reader = self.record_input(conn, run)
        reader.input_sent([reader.message()])
        refs = {r['file_id']: r['source_ref'] for r in reader.delivery.supplement_receipts.values()}
        patient, misplaced, reference = (refs[file_id] for file_id in (patient_id, misplaced_id, reference_id))
        draft = dict(encounter_ref={k: reader.context[k] for k in ('encounter_id', 'version_id')},
            facts=[dict(fact_id='f1', dimension='other', record_refs=[dict(source_ref=patient)])],
            issues=[self.role_review_issue('f1', misplaced), self.role_review_issue('f1', reference)],
            ledger=[], gaps=[])
        return reader, draft, misplaced, reference, misplaced_path

    @staticmethod
    def role_review_issue(fact, basis):
        return dict(problem='原始记录需核对', trigger='{fact:' + fact + '}', reasoning='{basis:' + basis + '}',
            recommendation='核对原始记录', fact_ids=[fact], basis_refs=[dict(source_ref=basis)])

    @staticmethod
    def submit_role_review(reader, draft):
        checked = reader.finish(draft, terminal=True)
        return submit_result({**checked, 'trace': {'patient_record_report': checked['audit']}},
                             version=reader.version, run_id=reader.run_id)

    def test_delivered_patient_attachment_in_issue_basis_is_local(self):
        with self.connection() as conn:
            reader, draft, misplaced, reference, _ = self.role_review_fixture(conn)
            result = self.submit_role_review(reader, draft)
            self.assertEqual(result['status'], 'success', result['audit']['rejections'])
            self.assertEqual(result['verification_status'], 'needs_manual')
            self.assertTrue(result['audit']['degraded_items_to_manual'])
            report = result['output_object']
            manual, verified = report['issues']
            self.assertEqual(manual['evidence_floor_verdict'], '需人工')
            self.assertEqual(manual['basis_refs'], [])
            self.assertEqual(manual['basis_status'], 'unverified')
            self.assertEqual(manual['reasoning'], '【依据未核实，需人工】')
            rejection, = manual['basis_rejections']
            self.assertEqual(rejection['claim'], dict(source_ref=misplaced))
            self.assertEqual(rejection['reason_code'], 'supplement_role_mismatch')
            self.assertIn('supplement_role_mismatch', [r['reason'] for r in result['audit']['rejections']])
            self.assertEqual(verified['basis_status'], 'source_verified')
            self.assertEqual(verified['basis_refs'][0]['source_ref'], reference)
            self.assertEqual(verified['evidence_floor_verdict'], '已核对依据')
            fact, = report['facts']
            self.assertEqual(fact['record_refs'][0]['source_ref'], draft['facts'][0]['record_refs'][0]['source_ref'])

    def test_delivered_reference_attachment_in_patient_facts_is_local(self):
        with self.connection() as conn:
            reader, draft, _, reference, _ = self.role_review_fixture(conn)
            draft['facts'].append(dict(fact_id='misplaced', dimension='other',
                                       record_refs=[dict(source_ref=reference)]))
            draft['issues'][0] = self.role_review_issue('misplaced', reference)
            result = self.submit_role_review(reader, draft)
            self.assertEqual(result['status'], 'success', result['audit']['rejections'])
            self.assertEqual(result['verification_status'], 'needs_manual')
            report = result['output_object']
            self.assertEqual([f['fact_id'] for f in report['facts']], ['f1'])
            issue, = report['issues']
            self.assertEqual(issue['issue_id'], 'I2')
            self.assertEqual(issue['basis_status'], 'source_verified')
            self.assertTrue(any('misplaced' in g.get('detail', '') and '需人工复核' in g['detail']
                                for g in report['gaps']))
            self.assertTrue(any(g.get('removed_issue', {}).get('fact_ids') == ['misplaced']
                                for g in report['gaps']))
            self.assertIn('supplement_role_mismatch', [r['reason'] for r in result['audit']['rejections']])

    def test_misplaced_attachment_still_fails_on_hard_rejections(self):
        with self.connection() as conn:
            reader, draft, misplaced, reference, path = self.role_review_fixture(conn)
            receipt = reader.delivery.supplement_receipts[misplaced]
            files = sup.frozen_inputs(conn, reader.run_id)

            def assert_hard(reason):
                result = self.submit_role_review(reader, draft)
                self.assertEqual(result['status'], 'failed', result['audit']['rejections'])
                self.assertEqual(result['error'], 'PATIENT_RECORD_REPORT_INVALID')
                self.assertEqual(result['audit']['rejections'], [dict(path='issues[0].basis_refs', reason=reason)])
                self.assertEqual(result['output_object']['issues'][0]['basis_refs'], [])
                self.assertEqual(result['output_object']['issues'][1]['basis_refs'][0]['source_ref'], reference)

            for problem in ('unfrozen', 'frozen_role'):
                with self.subTest(problem=problem):
                    changed = [f if f['file_id'] != receipt['file_id'] else {**f, 'role': 'reference'}
                               for f in files if problem == 'frozen_role' or f['file_id'] != receipt['file_id']]
                    with patch.object(sup, 'frozen_inputs', return_value=changed):
                        assert_hard('supplement_not_frozen')
            for field, value, reason in (
                ('content_hash', '0' * 64, 'supplement_receipt_hash_changed'),
                ('general_run_id', str(uuid.uuid4()), 'supplement_cross_run'),
            ):
                with self.subTest(reason=reason), patch.dict(receipt, {field: value}):
                    assert_hard(reason)
            with self.subTest(problem='revoked'), conn.transaction(force_rollback=True):
                conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.other, receipt['file_id']))
                assert_hard('supplement_file_access_denied')
            with self.subTest(problem='file_changed'):
                original = path.read_bytes()
                try:
                    path.write_text('项目,结果\n替换内容,已变更\n')
                    assert_hard('supplement_file_identity_changed')
                finally:
                    path.write_bytes(original)
            with self.subTest(problem='misplaced_range'):
                trial = copy.deepcopy(draft)
                trial['issues'][0]['basis_refs'][0]['subrange'] = dict(start=0, end=receipt['end'] + 1)
                result = self.submit_role_review(reader, trial)
                self.assertEqual(result['status'], 'success', result['audit']['rejections'])
                issue = result['output_object']['issues'][0]
                self.assertEqual(issue['basis_refs'], [])
                self.assertEqual(issue['evidence_floor_verdict'], '需人工')
                self.assertEqual(result['audit']['rejections'],
                                 [dict(path='issues[0].basis_refs', reason='supplement_range_not_delivered')])
            with self.subTest(problem='correct_role_range'):
                trial = copy.deepcopy(draft)
                trial['issues'][0] = self.role_review_issue('f1', reference)
                trial['issues'][0]['basis_refs'][0]['subrange'] = dict(start=0, end=9999)
                result = self.submit_role_review(reader, trial)
                self.assertEqual(result['status'], 'success', result['audit']['rejections'])
                self.assertEqual(result['output_object']['issues'][0]['basis_refs'], [])
                self.assertEqual(result['audit']['rejections'],
                                 [dict(path='issues[0].basis_refs', reason='supplement_range_not_delivered')])

    def tool_page(self, reader, args, *, sent=True):
        result = reader.dispatch(sup.READ_TOOL, args).payload
        reader.returned(sup.READ_TOOL, result, args)
        if sent:
            reader.input_sent([dict(role='tool', content=sup.encoded(result))])
        return result

    def packet(self, reader):
        payloads = [json.loads(m['content']) for m in
                    (reader.messages() if hasattr(reader, 'messages') else [reader.message()])]
        packets = [p for payload in payloads for p in payload.get('prepared_materials', []) if p.get('attachment')]
        navigation = next(p['supplementary_attachments'] for p in payloads if 'supplementary_attachments' in p)
        return packets, navigation

    def test_three_table_domains_and_fixed_41_by_8_first_packet(self):
        from app.services.patient_record_output_budget import size
        for header, row in (
                ('日期,项目,数量,单价,金额,单位,来源,备注', '04-03,合成费用,2,6,12,次,门诊,测试'),
                ('日期,用药,剂量,频次,途径,数量,单位,备注', '04-03,合成药,2,qd,口服,7,片,测试'),
                ('日期,项目,结果,参考,单位,标记,样本,备注', '04-03,合成检验,8,0-10,mmol/L,正常,血,测试')):
            with self.subTest(header=header), self.connection() as conn:
                file_id, _ = self.file(header + '\n' + (row + '\n') * 40)
                run = self.launch(conn, False, [dict(file_id=file_id, role='patient_data', association_confirmed=True)])
                reader = self.record_input(conn, run)
                (packet,), (handle,) = self.packet(reader)
                self.assertEqual(len(packet['items']), 40)
                self.assertFalse(packet['has_more'])
                self.assertEqual(set(packet['items'][0]), {'source_ref', 'text', 'location'})
                self.assertEqual(packet['attachment'], handle['attachment'])
                self.assertLessEqual(size([packet]) + size(sup.navigation(run, reader.supplement_files)), 8000)
                reader.input_sent([reader.message()])
                resolved, reason = sup.resolve_ref(conn, run, dict(source_ref=packet['items'][-1]['source_ref']),
                                                   'patient_data', reader.delivery)
                self.assertIsNone(reason)
                self.assertEqual(resolved['location']['row'], 41)
                self.assertEqual(resolved['location']['cells'][-1]['cell'], 'H41')

    def test_500_rows_delivery_keyword_findings_and_saved_source(self):
        file_id, _ = self.file('患者姓名,项目,结果\n' + ''.join(
            f'合成姓名庚,合成项目{n:03d},唯一数据{n:03d}\n' for n in range(1, 501)))
        with self.connection() as conn:
            run = self.launch(conn, False, [dict(file_id=file_id, role='patient_data', association_confirmed=True)])
            reader = self.record_input(conn, run, findings_enabled=True)
            (packet,), (handle,) = self.packet(reader)
            self.assertTrue(packet['has_more'])
            self.assertNotIn('合成姓名庚', reader.message()['content'])
            reader.input_sent([reader.message()])
            args = dict(attachment=handle['attachment'], cursor=packet['next_cursor'])
            page = self.tool_page(reader, args, sent=False)
            self.assertTrue(page['ok'], page)
            second = page['items'][0]
            claim = dict(source_ref=second['source_ref'])
            self.assertEqual(sup.resolve_ref(conn, run, claim, 'patient_data', reader.delivery)[1],
                             'supplement_ref_not_delivered')
            reader.input_sent([dict(role='tool', content=sup.encoded(page))])
            literal = second['text'].split('；')[1]
            self.assertFalse(reader.record_finding(dict(label='核对', status='supported', quote='编造原文', **claim))['ok'])
            self.assertTrue(reader.record_finding(dict(label='核对', status='supported', quote=literal, **claim))['ok'])
            draft = dict(encounter_ref={k: reader.context[k] for k in ('encounter_id', 'version_id')},
                         facts=[], issues=[], ledger=[], gaps=[])
            for bounded in (False, True):
                result = reader.finish(draft, terminal=True, bounded=bounded,
                                       stop_reason='input_cap' if bounded else 'findings_complete')
                self.assertEqual(result['status'], 'success', result['audit'])
                saved, = result['output_object']['facts']
                self.assertEqual(saved['assertion'], literal)
                self.assertEqual(saved['record_refs'][0]['location']['cell'], f"C{len(packet['items']) + 2}")
                self.assertIn('补充资料未读全', result['output'])
            conn.execute('UPDATE general_runs SET trace_json=%s,output_object_json=%s WHERE run_id=%s',
                (sup.encoded({sup.PRIVATE_KEY: result[sup.PRIVATE_KEY]}), sup.encoded(result['output_object']), run))
            source, _ = sup.source_for_viewer(conn, run, second['source_ref'], self.owner)
            self.assertEqual(source['excerpt'], second['text'])
            self.assertEqual(source['location']['row'], len(packet['items']) + 2)
            self.assertEqual(source['location']['cell'], f"B{len(packet['items']) + 2}:C{len(packet['items']) + 2}")

            rows = packet['items'] + page['items']
            pages = 1
            while page['has_more']:
                page = self.tool_page(reader, {**args, 'cursor': page['next_cursor']})
                self.assertTrue(page['ok'], page)
                rows.extend(page['items'])
                pages += 1
            self.assertEqual([i['location'] for i in rows], [f'CSV/{n}' for n in range(2, 502)])
            fresh = self.record_input(conn, run)
            start = handle['start_args']
            last_only = dict(**start, keywords=['唯一数据500', '不存在的项目'])
            for _ in range(2):
                matched = self.tool_page(fresh, last_only)
                self.assertEqual([i['location'] for i in matched['items']], ['CSV/501'])
            self.assertEqual(self.tool_page(fresh, dict(**start, keywords=['合成姓名庚']))['items'], [])
            covered = fresh.delivery.supplements.coverage(run, fresh.supplement_files)[handle['attachment']]
            self.assertEqual((covered['expected_count'], covered['delivered_count'], covered['pending_count']), (500, 1, 499))
            final = reader.finish(draft, terminal=True)
            self.assertNotIn('补充资料未读全', final['output'])
            self.assertEqual(reader.delivery.supplements.coverage(run, reader.supplement_files)
                [handle['attachment']]['delivered_count'], 500)
            print('supplement_offline_500', dict(first_items=len(packet['items']), first_chars=sup.size(packet),
                  continuation_pages=pages, continuation_items=len(rows)-len(packet['items']),
                  receipts=len(reader.delivery.supplement_receipts),
                  last_row=rows[-1]['location']))

    def test_continuation_is_bound_and_revocation_adds_no_delivery(self):
        file_id, path = self.file('结果\n' + '合成命中项目\n' * 300)
        other_file, _ = self.file('结果\n合成其他项目\n')
        with self.connection() as conn:
            files = [dict(file_id=f, role='reference') for f in (file_id, other_file)]
            run = self.launch(conn, False, files)
            reader = self.record_input(conn, run)
            (first, _), (handle, other) = self.packet(reader)
            self.assertNotEqual(handle['attachment'], other['attachment'])
            initial = self.tool_page(reader, dict(**handle['start_args'], keywords=['合成命中']))
            next_args = dict(attachment=handle['attachment'], cursor=initial['next_cursor'], keywords=['合成命中'])
            self.assertTrue(initial['has_more'])
            before = copy.deepcopy(reader.delivery.ranges)
            for invalid in ({**next_args, 'attachment': other['attachment']}, {**next_args, 'keywords': ['其他']}):
                self.assertEqual(self.tool_page(reader, invalid)['error_code'], 'SUPPLEMENT_CURSOR_INVALID')
            another_run = self.launch(conn, False, files)
            another = self.record_input(conn, another_run)
            _, (another_handle, _) = self.packet(another)
            self.assertEqual(self.tool_page(another, {**next_args, 'attachment': another_handle['attachment']})
                             ['error_code'], 'SUPPLEMENT_CURSOR_INVALID')
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.other, file_id))
            self.assertEqual(self.tool_page(reader, next_args)['error_code'], 'SUPPLEMENT_FILE_ACCESS_DENIED')
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.owner, file_id))
            path.write_text('结果\n不是冻结内容\n')
            self.assertEqual(self.tool_page(reader, next_args)['error_code'], 'SUPPLEMENT_FILE_HASH_CHANGED')
            self.assertEqual(reader.delivery.ranges, before)

    def test_supplement_medication_keeps_main_ledger_denominator(self):
        from tests.unit.test_patient_record_material_blocks import declaration, plan
        file_id, _ = self.file('药品,剂量\n附件合成药,5 mg\n')
        medication = dict(entry_id='main-order', name='病历合成药', classification='drug',
                          source_role='order', sources=[dict(page_no=1, unit_id='unit')])
        attached = [dict(file_id=file_id, role='patient_data', association_confirmed=True)]
        reports = []
        with self.connection() as conn:
            for files in ([], attached):
                run = self.launch(conn, False, files)
                reader = self.record_input(conn, run, material_plan=plan([declaration('record.medications')],
                    ledger_mode='medication_entries'), medication_items=[medication])
                self.assertEqual(list(reader.delivery.expected), ['main-order'])
                self.assertEqual(sup.READ_TOOL in reader.tool_set.executors, bool(files))
                reader.input_sent([reader.message()])
                draft = self.draft(reader.context, reader.delivery) if files else dict(
                    encounter_ref={k: reader.context[k] for k in ('encounter_id', 'version_id')},
                    facts=[], issues=[], ledger=[], gaps=[])
                result = self.submit_role_review(reader, draft)
                report = result['output_object']
                reports.append([r['entry_id'] for r in report['ledger']])
                self.assertEqual(any('主清单完整性承诺' in gap.get('detail', '') for gap in report['gaps']), bool(files))
                if files:
                    arranged = self.organize_attachment_report(result)
                    self.assertEqual(arranged['state'], 'manual_required')
                    self.assertIn('有方面没查成，不能下没有问题的结论', arranged['reasons'])
        self.assertEqual(reports, [['main-order'], ['main-order']])

    @staticmethod
    def organize_attachment_report(result, *, problem='', sources=()):
        from app.services.author_result_service import organize
        from tests.unit.test_author_result_service import reply, version
        shape = dict(kind='sections', conclusion=dict(options=['未发现问题', '发现问题']),
                     sections=[dict(key='problems', title='问题')])
        # Fixed arrangement response: only the host may override this conclusion.
        return organize(version(shape), result, call_model=lambda *_: reply(
            {'结论': '发现问题' if problem else '未发现问题', '问题': problem,
             '_sources': {'问题': list(sources)}}))

    def attachment_question_reader(self, conn, text):
        from tests.unit.test_patient_record_material_blocks import declaration, plan
        file_id, _ = self.file(text)
        run = self.launch(conn, False, [dict(file_id=file_id, role='patient_data', association_confirmed=True)])
        reader = self.record_input(conn, run, material_plan=plan([declaration('record.diagnoses')],
                                                                 ledger_mode='not_applicable'))
        reader.input_sent([reader.message()])
        return reader

    def test_verified_attachment_without_ledger_can_finish_without_issues(self):
        with self.connection() as conn:
            reader = self.attachment_question_reader(conn, '项目,记录\n合成检查项,已记录\n')
            result = self.submit_role_review(reader, self.draft(reader.context, reader.delivery, dimension='other'))
            report = result['output_object']
            self.assertEqual(result['status'], 'success', result['audit'])
            self.assertEqual(report['analysis_completion'], 'completed')
            self.assertEqual(report['facts'][0]['record_evidence_status'], 'verified')
            arranged = self.organize_attachment_report(result)
            self.assertEqual((arranged['state'], arranged['conclusion']), ('done', '未发现问题'), arranged['reasons'])
            self.assertEqual(arranged['reasons'], [])
            self.assertEqual(report['gaps'], [])

    def test_attachment_question_with_unread_material_or_only_manual_issues_stays_manual(self):
        from app.schemas.author_shape import PENDING
        with self.connection() as conn:
            reader = self.attachment_question_reader(conn, '项目,记录\n' + '合成检查项,已记录\n' * 500)
            draft = self.draft(reader.context, reader.delivery, dimension='other')
            result = self.submit_role_review(reader, draft)
            coverage, = result['output_object']['material_coverage']['supplementary_attachments'].values()
            self.assertGreater(coverage['pending_count'], 0)
            self.assertIn('补充资料未读全', result['output'])
            arranged = self.organize_attachment_report(result)
            self.assertEqual(arranged['state'], 'manual_required')
            self.assertIn('有方面没查成，不能下没有问题的结论', arranged['reasons'])

            reader = self.attachment_question_reader(conn, '项目,记录\n合成检查项,已记录\n')
            draft = self.draft(reader.context, reader.delivery, dimension='other')
            draft['issues'] = [dict(problem='原始记录需核对', trigger='{fact:s1}', reasoning='记录待核对',
                                    recommendation='人工核对', fact_ids=['s1'], basis_refs=[])]
            result = self.submit_role_review(reader, draft)
            issue, = result['output_object']['issues']
            self.assertEqual(issue['evidence_floor_verdict'], '需人工')
            arranged = self.organize_attachment_report(result, problem=issue['problem'], sources=('F1',))
            self.assertEqual((arranged['state'], arranged['conclusion']), ('manual_required', PENDING))
            self.assertIn('查出的问题都需人工确认，结论待人工判断', arranged['reasons'])

    def test_prefetch_timeout_and_summary_keep_start_handles(self):
        from app.services.material_blocks.run_budget import BudgetExceeded, RunBudget
        files = [self.file('项目\n合成行\n')[0] for _ in range(3)]
        with self.connection() as conn:
            run = self.launch(conn, False, [dict(file_id=f, role='reference') for f in files])
            with patch.object(RunBudget, 'prefetch', side_effect=BudgetExceeded('prefetch_response_cap')):
                unavailable = sup.prepare(conn, run, RunBudget())
            self.assertEqual(len({p['attachment'] for p in unavailable}), 3)
            self.assertTrue(all(p['next_cursor'] == 0 and p['items'] == [] for p in unavailable))
            with patch.object(RecordSkillInput, '_choose_input_mode',
                              lambda reader, *_: reader._withhold(lambda _: True)):
                reader = self.record_input(conn, run)
            packets, handles = self.packet(reader)
            self.assertEqual(packets, [])
            self.assertEqual(len(handles), 3)
            self.assertTrue(self.tool_page(reader, handles[-1]['start_args'])['items'])
            frozen = reader.supplement_files[0]
            timed = sup.read_page(conn, run, frozen, deadline=0, clock=lambda: 0)
            self.assertIsNone(timed['coverage']['expected_count'])
            self.assertIn('supplement_scan_scope_unknown', [g['code'] for g in timed['gaps']])

    def test_long_row_and_pdf_tail_stay_citable(self):
        long = 'x' * 20000 + '合成尾段'
        table, _ = self.file(f'原文\n{long}\n')
        import fitz
        with fitz.open() as document:
            for _ in range(3):
                document.new_page().insert_text((72, 72), 'synthetic fixture')
            uploaded = self.upload(payload=document.tobytes())
        self.assertEqual(uploaded.status_code, 200)
        with self.connection() as conn:
            row = conn.execute('SELECT file_id,parse_run_id FROM encounter_versions WHERE version_id=%s',
                               (uploaded.json()['data']['version_id'],)).fetchone()
            for n, content in ((1, long), (2, '第二页合成尾段')):
                path = Path(self.tmp.name) / f'pdf-page-{n}.json'
                path.write_text(sup.encoded(dict(blocks=[dict(text=content, unit_id='block0', quality='fixture')])))
                conn.execute("""UPDATE document_parse_pages SET status='success',artifact_path=%s,artifact_sha256=%s
                             WHERE parse_run_id=%s AND page_no=%s""",
                             (str(path), sup.file_hash(path), row['parse_run_id'], n))
            conn.execute("UPDATE document_parse_runs SET parse_status='success' WHERE parse_run_id=%s",
                         (row['parse_run_id'],))
            for file_id, expected, locator in ((table, '原文: ' + long, {'sheet': 'CSV', 'row': 2}),
                                               (row['file_id'], long, {'page_no': 1, 'unit_id': 'block0'})):
                run = self.launch(conn, False, [dict(file_id=file_id, role='patient_data', association_confirmed=True)])
                reader = self.record_input(conn, run)
                (first,), (handle,) = self.packet(reader)
                reader.input_sent([reader.message()])
                items, page = list(first['items']), first
                self.assertEqual(reader.delivery.supplements.coverage(run, reader.supplement_files)
                                 [handle['attachment']]['delivered_count'], 0)
                while page['has_more']:
                    cursor = page['next_cursor']
                    page = self.tool_page(reader, dict(attachment=handle['attachment'], cursor=cursor))
                    self.assertTrue(page['ok'], page)
                    self.assertNotEqual(cursor, page['next_cursor'])
                    items.extend(page['items'])
                sources = []
                for item in items:
                    source, reason = sup.resolve_ref(conn, run, dict(source_ref=item['source_ref']),
                                                     'patient_data', reader.delivery)
                    self.assertIsNone(reason)
                    sources.append(source)
                main = [s for s in sources if all(s['location'][k] == v for k, v in locator.items())]
                self.assertEqual(''.join(s['excerpt'] for s in main), expected)
                self.assertEqual([s['start'] for s in main], [0] + [s['end'] for s in main[:-1]])
                tail = main[-1]
                claim = dict(source_ref=tail['source_ref'], subrange=dict(start=tail['end']-4, end=tail['end']))
                self.assertEqual(sup.resolve_ref(conn, run, claim, 'patient_data', reader.delivery)[0]['excerpt'], '合成尾段')
                if file_id == row['file_id']:
                    self.assertEqual(sources[-1]['location']['page_no'], 2)
                    self.assertEqual(sources[-1]['excerpt'], '第二页合成尾段')
                    summary = reader.finish(self.draft(reader.context, reader.delivery), terminal=True)
                    self.assertIn('部分原文未解析', summary['output'])
                    covered = summary['output_object']['material_coverage']['supplementary_attachments'][handle['attachment']]
                    self.assertEqual(covered['delivered_count'], 2)
                    self.assertEqual(covered['gaps'][0]['pages'], [3])
                else:
                    self.assertEqual(tail['location']['cells'][0]['cell'], 'A2')

    def test_bound_attachment_ranges_and_actual_public_exits(self):
        from app.api.v1 import general_tasks, skill_runs
        from app.services.general_run_event_service import append_general_run_event
        from app.services.tool_runtime.bound_document_input import BoundDocumentInput
        from app.services.trace_view_service import parse_general_run_trace_view
        name, marker = '合成姓名癸', '仅附件窗口可见的独特原文'
        file_id, _ = self.file(f'患者姓名,结果\n{name},{marker}\n')
        with self.connection() as conn:
            run = self.launch(conn, False, [dict(file_id=file_id, role='patient_data', association_confirmed=True)])
            reader = self.record_input(conn, run, input_type=BoundDocumentInput)
            (packet,), (handle,) = self.packet(reader)
            self.assertNotIn(name, sup.encoded(reader.messages()))
            item, = packet['items']
            ref = item['source_ref']
            reader.input_sent([dict(role='user', content=sup.encoded(dict(prepared_materials=[
                {**packet, 'items': [{**item, 'text': item['text'][:5]}]}])))])
            resolved, err = sup.resolve_ref(conn, run, dict(source_ref=ref), 'patient_data', reader.delivery)
            self.assertIsNone(err)
            self.assertEqual(resolved['excerpt'], item['text'][:5])
            self.assertEqual(sup.resolve_ref(conn, run, dict(source_ref=ref, subrange=dict(start=0, end=6)),
                             'patient_data', reader.delivery)[1], 'supplement_range_not_delivered')
            self.assertTrue(self.tool_page(reader, handle['start_args'])['ok'])
            self.assertEqual(reader.registry.delivery_windows[ref]['source']['source_kind'], 'supplement')
            from app.services.check_items_contract import authorize_source
            self.assertIsNone(authorize_source(reader.registry.delivery_windows[ref]['source'], ref,
                registry=reader.registry, run_id=run, context=reader.context, conn=conn, delivery=reader.delivery))
            result = reader.finish(dict(encounter_ref={k: reader.context[k] for k in ('encounter_id', 'version_id')},
                facts=[], issues=[], gaps=[], ledger=[]), terminal=True)
            # Exercise current windows and historical traces persisted before
            # the fix, through the same detail/event endpoints.
            legacy_snapshot = dict(step='document_delivery_snapshot', schema_version='document_delivery/v1',
                windows=[dict(source_ref=ref, start=0, end=len(item['text']), sent_ranges=[[0,len(item['text'])]],
                              text=marker, source=dict(source_kind='supplement', excerpt=marker, metadata=name))])
            result.update(trace={sup.PRIVATE_KEY: result[sup.PRIVATE_KEY],
                                'steps': [*reader.steps, legacy_snapshot],
                                'document_delivery_snapshot': reader.registry.export_delivery_windows()}, artifacts=[])
            conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s", (run,))
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.owner,))
            conn.commit()
            with patch.object(streams, 'get_conn', self.connection):
                streams._update_run_success(run, result, runtime_mode='deep_agent')
            append_general_run_event(conn, run, event_type='fixture', status='running', payload=legacy_snapshot)
            conn.commit()
            stored = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run,)).fetchone()
            self.assertIn(marker, stored['trace_json'])
            private_snapshot = json.loads(stored['trace_json'])[sup.PRIVATE_KEY]['document_delivery_snapshot']
            from app.services.knowledge_source_projection_service import validate_delivery_snapshot
            self.assertIn(ref, {w['source_ref'] for w in validate_delivery_snapshot(private_snapshot, run)['windows']})
            for view in (stored['agent_trace_json'], sup.encoded(parse_general_run_trace_view(stored))):
                self.assertNotIn(marker, view)
                self.assertNotIn(name, view)
                self.assertIn(ref, view)
        app = FastAPI()
        for module in (skill_runs, general_tasks):
            app.include_router(module.router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(self.owner, 'admin', 'fixture', 'fixture', 'standard')
        app.dependency_overrides[general_tasks._require_general_engine] = lambda: None
        def db():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db] = db
        client = TestClient(app)
        with patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
            for prefix in ('skill-runs', 'general-tasks'):
                for suffix in ('', '/events'):
                    response = client.get(f'/api/v1/{prefix}/{run}{suffix}')
                    self.assertEqual(response.status_code, 200, response.text)
                    public = sup.encoded(response.json())
                    self.assertIn(ref, public)
                    self.assertNotIn(name, public)
                    self.assertNotIn(marker, public)
        response = client.get(f'/api/v1/skill-runs/{run}/supplement-sources/{ref}')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(marker, sup.encoded(response.json()))

    def test_both_starts_freeze_same_inputs_and_legacy_rejections(self):
        fid,_=self.file();raw=[dict(file_id=fid,role='patient_data',association_confirmed=True)]
        frozen=[]
        for stream in (False,True):
            with self.connection() as conn:
                run=self.launch(conn,stream,raw)
                row=conn.execute('SELECT inputs_json,input_files_json FROM general_runs WHERE run_id=%s',(run,)).fetchone()
                frozen.append(json.loads(row['inputs_json'])['supplementary_files'])
                self.assertEqual(json.loads(row['input_files_json']),[fid])
                for kwargs in (dict(raw={}),dict(case_id='case'),dict(main_files=[fid])):
                    with self.assertRaises((ValueError,HTTPException)): self.launch(conn,stream,raw,**kwargs)
            with self.connection() as conn:
                before=conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
                bindings=conn.execute('SELECT count(*) AS n FROM encounter_run_bindings').fetchone()['n']
                bind=contexts.bind_run
                def fail_after_binding(*args,**kwargs):
                    bind(*args,**kwargs)
                    raise RuntimeError('supplement-binding-failure')
                with patch.object(contexts,'bind_run',side_effect=fail_after_binding),self.assertRaises(RuntimeError):
                    self.launch(conn,stream,raw)
                conn.commit()
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'],before)
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_run_bindings').fetchone()['n'],bindings)
        self.assertEqual(frozen[0],frozen[1]);self.assertEqual(frozen[0][0]['location']['sheets'][0]['rows'],3)
        self.assertNotIn('supplementary_files',self.raw())

    def test_invalid_association_multi_patient_lifecycle_acl_hash(self):
        fid,path=self.file('患者姓名,项目\n张甲,体重\n李乙,体重\n')
        for stream in (False,True):
            for item in (dict(file_id=fid,role='patient_data'),dict(file_id=fid,role='patient_data',association_confirmed=True)):
                with self.connection() as conn,self.assertRaisesRegex(ValueError,'(CONFIRMATION|MULTI_PATIENT)'):
                    self.launch(conn,stream,[item])
        private,_=self.file(owner=self.other)
        with self.connection() as conn,self.assertRaises(HTTPException):
            self.launch(conn,False,[dict(file_id=private,role='reference')])
        with self.connection() as conn:
            conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s",(fid,))
            with self.assertRaisesRegex(ValueError,'EXPIRED'): self.launch(conn,False,[dict(file_id=fid,role='reference')])
            conn.execute("UPDATE files SET lifecycle_status='active' WHERE file_id=%s",(fid,))
        path.write_text('changed')
        with self.connection() as conn,self.assertRaisesRegex(ValueError,'HASH_CHANGED'):
            self.launch(conn,True,[dict(file_id=fid,role='reference')])

    def test_hash_drift_after_freeze_and_expired_source(self):
        fid,path=self.file()
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=fid,role='reference')])
            frozen=sup.frozen_inputs(conn,run)[0]
            path.write_text('new data')
            conn.execute('UPDATE files SET file_sha256=%s WHERE file_id=%s',(hashlib.sha256(path.read_bytes()).hexdigest(),fid))
            with self.assertRaisesRegex(ValueError,'HASH_CHANGED'): sup.read_page(conn,run,frozen)

    def test_roles_cross_run_range_and_attachment_medications_outside_ledger(self):
        patient,_=self.file('药品\n阿司匹林\n');reference,_=self.file('说明\n指南依据\n')
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=patient,role='patient_data',association_confirmed=True),dict(file_id=reference,role='reference')])
            context,delivery,_=self.activate(conn,run);draft=self.draft(context,delivery)
            result=gate.validate_report(conn,run,draft,model_delivery=delivery)
            self.assertEqual(result['status'],'success',result)
            self.assertEqual(result['output_object']['facts'][0]['source_type'],'supplemental_patient_data')
            self.assertEqual(result['output_object']['ledger'],[]);self.assertEqual(delivery.expected,{})
            self.assertEqual(delivery.medications,[]);self.assertIn('主清单完整性承诺',result['output'])
            ref=next(r for r in delivery.supplement_receipts.values() if r['role']=='reference')
            swapped=copy.deepcopy(draft);swapped['facts'][0]['record_refs']=[dict(source_ref=ref['source_ref'])]
            self.assertEqual(gate.validate_report(conn,run,swapped,model_delivery=delivery)['status'],'failed')
            patient_ref=draft['facts'][0]['record_refs'][0]['source_ref']
            for source in (patient_ref,ref['source_ref']):
                issue=dict(problem='{fact:s1}',trigger='{fact:s1}',reasoning='{basis:'+source+'}',recommendation='请核对',fact_ids=['s1'],basis_refs=[dict(source_ref=source)])
                trial={**draft,'issues':[issue]}
                self.assertEqual(gate.validate_report(conn,run,trial,model_delivery=delivery)['status'],'failed' if source==patient_ref else 'success')
            trial=copy.deepcopy(draft);trial['facts'][0]['record_refs'][0]['subrange']=dict(start=0,end=9999)
            self.assertEqual(gate.validate_report(conn,run,trial,model_delivery=delivery)['status'],'failed')
            other=self.launch(conn,False,[dict(file_id=patient,role='patient_data',association_confirmed=True)])
            self.assertEqual(sup.resolve_ref(conn,other,dict(source_ref=patient_ref),'patient_data',delivery)[1],'supplement_cross_run')
            undelivered=DeliverySet(context)
            self.assertEqual(gate.validate_report(conn,run,draft,model_delivery=undelivered)['status'],'failed')

    def test_conflicts_remain_side_by_side(self):
        from app.schemas.author_shape import PENDING
        fid,_=self.file('体重\n60 kg\n')
        reference_id, _ = self.file('要求\n核对原始记录\n')
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=fid,role='patient_data',association_confirmed=True),
                                        dict(file_id=reference_id,role='reference')])
            context,delivery,_=self.activate(conn,run)
            delivery.ledger_mode = 'not_applicable'
            delivery.skill_defined_scope = True
            from app.services import patient_record_qa_evidence as evidence
            ctx,_,_=contexts.new_qa_context(conn,run)
            source=evidence.register(conn,ctx,'read',unit_id='u',page_no=1,representation='full_text',start=0,end=5,text='70 kg',quality='fixture',citation_eligible=True)
            evidence.mark_returned(conn,ctx,'read',{'source':source});delivery.ranges[source['source_ref']]=[(0,5)]
            attached=next(r for r in delivery.supplement_receipts.values() if r['excerpt']=='体重: 60 kg')
            draft=dict(encounter_ref={k:context[k] for k in ('encounter_id','version_id')},facts=[
                dict(fact_id='main',dimension='other',raw_fields=dict(weight='70 kg'),record_refs=[dict(source_ref=source['source_ref'])]),
                dict(fact_id='extra',dimension='other',raw_fields=dict(weight='60 kg'),record_refs=[dict(source_ref=attached['source_ref'])])],issues=[],ledger=[],gaps=[])
            result=gate.validate_report(conn,run,draft,model_delivery=delivery)
            self.assertEqual(result['status'],'success',result)
            self.assertEqual([f['raw_fields']['weight'] for f in result['output_object']['facts']],['70 kg','60 kg'])
            conflict=result['output_object']['supplement_conflicts'][0]
            self.assertEqual((conflict['record_value'],conflict['supplement_value']),('70 kg','60 kg'))
            self.assertIn('冲突待人工核对',result['output'])
            arranged = self.organize_attachment_report(submit_result(result, run_id=run))
            self.assertEqual((arranged['state'], arranged['conclusion']), ('manual_required', PENDING))
            self.assertIn('附件与病历记载不一致，需人工核对', arranged['reasons'])
            self.assertTrue(any('weight' in note and '病历 70 kg' in note and '附件 60 kg' in note
                                for note in arranged['notes']))

            independent = evidence.register(conn, ctx, 'read', unit_id='other', page_no=2,
                representation='full_text', start=0, end=6, text='另有原始记载', quality='fixture', citation_eligible=True)
            evidence.mark_returned(conn, ctx, 'read', {'source': independent})
            delivery.ranges[independent['source_ref']] = [(0, 6)]
            draft['facts'].append(dict(fact_id='independent', dimension='other',
                                       record_refs=[dict(source_ref=independent['source_ref'])]))
            reference = next(ref for ref in delivery.supplement_receipts.values() if ref['role'] == 'reference')
            draft['issues'] = [self.role_review_issue('independent', reference['source_ref'])]
            result = submit_result(gate.validate_report(conn, run, draft, model_delivery=delivery), run_id=run)
            issue, = result['output_object']['issues']
            self.assertEqual(issue['evidence_floor_verdict'], '已核对依据')
            arranged = self.organize_attachment_report(result, problem=issue['problem'], sources=('F3', 'B1'))
            self.assertEqual((arranged['state'], arranged['conclusion']), ('done', '发现问题'), arranged['reasons'])
            self.assertEqual(arranged['sections']['problems'], issue['problem'])
            self.assertTrue(any('病历 70 kg' in note and '附件 60 kg' in note for note in arranged['notes']))

    def test_pdf_pages_and_unparsed_gap_and_row_cell_paging(self):
        # Prepare a separate supplement; the main record's directory and facts stay current.
        import fitz
        with fitz.open() as document:
            document.new_page().insert_text((72,72),'weight: 60 kg')
            uploaded=self.upload(payload=document.tobytes())
        self.assertEqual(uploaded.status_code,200)
        supplement_version=uploaded.json()['data']['version_id']
        with self.connection() as conn:
            fid=conn.execute('SELECT file_id FROM encounter_versions WHERE version_id=%s',(supplement_version,)).fetchone()['file_id']
            page=conn.execute('SELECT p.* FROM document_parse_pages p JOIN encounter_versions v ON v.parse_run_id=p.parse_run_id WHERE v.version_id=%s AND p.page_no=1',(supplement_version,)).fetchone()
            path=Path(self.tmp.name)/'supplement-page.json'
            path.write_text(json.dumps(dict(page_no=1,blocks=[dict(text='体重60 kg',quality='fixture')],quality_grade='fixture')))
            conn.execute("UPDATE document_parse_pages SET status='success',artifact_path=%s,artifact_sha256=%s WHERE parse_run_id=%s AND page_no=1",(str(path),sup.file_hash(path),page['parse_run_id']))
            conn.execute("UPDATE document_parse_runs SET parse_status='success' WHERE parse_run_id=%s",(page['parse_run_id'],))
            run=self.launch(conn,False,[dict(file_id=fid,role='patient_data',association_confirmed=True)])
            context,_,_=contexts.start_run_context(conn,run)
            self.assertTrue(context['generation_id'])
            self.assertTrue(context['structure_id'])
            frozen=sup.frozen_inputs(conn,run)[0];packet=sup.read_page(conn,run,frozen)
            self.assertTrue(packet['items']);self.assertEqual(packet['items'][0]['source']['location']['page_no'],1)
            self.assertEqual(packet['items'][0]['text'],'体重60 kg')
            self.assertNotIn('upload_document_id',packet['items'][0]['source'])
        table,_=self.file('项目,结果\n体重,60 kg\n肌酐,100 umol/L\n')
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=table,role='reference')]);frozen=sup.frozen_inputs(conn,run)[0]
            packet=sup.read_page(conn,run,frozen)
            refs=[i['source']['location'] for i in packet['items']]
            self.assertTrue(any(r['row']==2 and r['cells'][1]['cell']=='B2' and r['sheet']=='CSV' for r in refs))
        pdf,_=self.file('unparsed fixture',suffix='.pdf')
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=pdf,role='reference')]);packets=sup.prepare(conn,run)
            self.assertEqual(packets[0]['items'],[]);self.assertEqual(packets[0]['gaps'][0]['code'],'supplement_parse_not_ready')

    def test_report_access_sql_combines_all_sources_and_fails_closed(self):
        fact_file, _ = self.file()
        issue_file, _ = self.file()
        frozen_file, _ = self.file()
        private_file, _ = self.file(owner=self.other)
        with self.connection() as conn:
            run = self.launch(conn, False, [])

            def store(report, frozen):
                inputs = json.dumps({'supplementary_files': [{'file_id': file} for file in frozen]})
                # Escaped key names and channel values are semantically identical to plain JSON.
                inputs = inputs.replace('supplementary_files', r'\u0073upplementary_files')
                raw = json.dumps(report).replace('"facts"', r'"\u0066acts"').replace(
                    'supplemental_patient_data', r'\u0073upplemental_patient_data')
                conn.execute('UPDATE general_runs SET output_object_json=%s,inputs_json=%s WHERE run_id=%s',
                             (raw, inputs, run))

            report = {
                'facts': [{'record_refs': [{'channel': 'supplemental_patient_data', 'file_id': fact_file}]}],
                'issues': [{'basis_refs': [{'channel': 'supplement_reference', 'file_id': issue_file},
                                           {'channel': 'supplement_reference', 'file_id': fact_file}]}],
            }
            store(report, [frozen_file, fact_file])
            with patch.object(sup, 'readable_file', wraps=sup.readable_file) as read:
                self.assertIsNone(sup.check_report_access(conn, run, self.owner))
            self.assertCountEqual([call.args[1] for call in read.call_args_list], [fact_file, issue_file, frozen_file])

            store({}, [private_file])
            self.assertIsNone(sup.check_report_access(conn, run, self.owner))
            store({'facts': []}, [private_file])
            self.assertIn('SUPPLEMENT_REPORT_ACCESS_DENIED', sup.check_report_access(conn, run, self.owner))
            for reference in ({}, {'file_id': None}, {'file_id': ''}, {'file_id': '  '}, {'file_id': private_file}):
                with self.subTest(reference=reference):
                    store({'facts': [{'record_refs': [{'channel': 'supplemental_patient_data', **reference}]}]}, [])
                    self.assertIn('SUPPLEMENT_REPORT_ACCESS_DENIED', sup.check_report_access(conn, run, self.owner))

    def test_private_area_hidden_and_admin_private_report_reviewer_denied(self):
        fid,_=self.file(owner=self.other)
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s",(self.other,))
            run=self.launch(conn,True,[dict(file_id=fid,role='patient_data',association_confirmed=True)],user=self.other)
            context,delivery,packets=self.activate(conn,run)
            result=gate.validate_report(conn,run,self.draft(context,delivery),model_delivery=delivery)
            area=sup.private_area(delivery,conn,run)
            trace={'patient_record_report':result['audit'],sup.PRIVATE_KEY:area,'steps':[result['audit']]}
            from app.services.trace_view_service import build_general_run_trace_payload,parse_general_run_trace_view
            unified=build_general_run_trace_payload(runtime_mode='deep_agent',agent_trace=trace)
            self.assertIn(sup.PRIVATE_KEY,unified)
            visible=parse_general_run_trace_view(dict(trace_json=json.dumps(unified)))[0]
            self.assertNotIn(sup.PRIVATE_KEY,visible);self.assertNotIn('facts',visible['patient_record_report'])
            result.update(trace=trace,artifacts=[])
            conn.commit()
            with patch.object(streams,'get_conn',self.connection): streams._update_run_success(run,result,runtime_mode='deep_agent')
            stored=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run,)).fetchone()
            self.assertIn(sup.PRIVATE_KEY,json.loads(stored['trace_json']))
            self.assertNotIn(sup.PRIVATE_KEY,json.loads(stored['agent_trace_json']))
            from app.services.patient_record_run_access import bound_run_read_access
            self.assertIn('SUPPLEMENT_REPORT_ACCESS_DENIED',bound_run_read_access(conn,run,self.owner)[1])
            self.assertIsNone(bound_run_read_access(conn,run,self.other)[1])
            conn.execute("UPDATE general_runs SET run_purpose='production_review' WHERE run_id=%s",(run,))
            conn.commit()
            from app.services.skill_run_router_service import get_skill_run_detail,SkillRunRouteError
            with patch('app.services.skill_run_router_service._ensure_general_engine_enabled'),self.assertRaises(SkillRunRouteError) as denied:
                get_skill_run_detail(conn,run,user_id=self.owner,role='member',department=None,is_department_head=False)
            self.assertEqual(denied.exception.status_code,403)
            self.assertIn('SUPPLEMENT_REPORT_ACCESS_DENIED',str(denied.exception.detail))

            ref=next(iter(delivery.supplement_receipts))
            with self.assertRaises(HTTPException): sup.source_for_viewer(conn,run,ref,self.owner)
            source,_=sup.source_for_viewer(conn,run,ref,self.other)
            self.assertEqual(source['file_id'],fid)
            from app.services.general_run_event_service import append_general_run_event,list_general_run_events
            append_general_run_event(conn,run,event_type='fixture',status='running',payload={sup.PRIVATE_KEY:area,'count':1})
            self.assertNotIn(sup.PRIVATE_KEY,list_general_run_events(conn,run)[-1]['payload'])

    def test_runtime_uses_delivery_set_and_8000_combined_cap(self):
        fid,_=self.file('药品,剂量\n阿司匹林,100 mg\n')
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=fid,role='patient_data',association_confirmed=True)])
            context,_,_=contexts.start_run_context(conn,run)
            packets=sup.prepare(conn,run);self.assertLessEqual(len(json.dumps(packets,ensure_ascii=False,separators=(',',':'))),8000)
            selected=next(i for i in packets[0]['items'] if i['text']=='药品: 阿司匹林；剂量: 100 mg')
            draft=dict(encounter_ref={k:context[k] for k in ('encounter_id','version_id')},facts=[dict(fact_id='f1',dimension='medication',record_refs=[dict(source_ref=selected['source_ref'])])],issues=[],ledger=[],gaps=[])
            observed=[]
            def model(messages,*args,**kwargs):
                observed.append(messages);return {'content':json.dumps(draft)}
            result,_=run_record_agent(conn=conn,run_id=run,context=context,version_meta=self.version,prompt='只核对来源',user_input='检查',tool_set=RuntimeToolSet(schemas=[],executors={}),registry=None,call_model=model,llm_kwargs={},source_context={})
            self.assertEqual(result['status'],'success',result)
            self.assertIn('supplementation.patient_data',json.dumps(observed,ensure_ascii=False))
            self.assertIn(sup.PRIVATE_KEY,result)
            self.assertEqual(result['output_object']['ledger'],[])

    def test_queue_never_mounts_supplements_as_generic_input_files(self):
        fid,_=self.file()
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=fid,role='patient_data',association_confirmed=True)])
        result=dict(status='success',output='fixture',trace={'steps':[]},artifacts=[],warnings=[])
        with patch.object(tasks,'get_conn',self.connection),patch.object(tasks,'_resolve_runtime_files') as mount,patch.object(tasks,'_execute_deep_agent',return_value=result) as agent:
            tasks._run_task(run,dict(input_text='检查'),self.version)
        mount.assert_not_called()
        self.assertEqual(agent.call_args.kwargs['runtime_files'],[])
        with self.connection() as conn:
            self.assertEqual(json.loads(conn.execute('SELECT input_files_json FROM general_runs WHERE run_id=%s',(run,)).fetchone()['input_files_json']),[fid])

    def test_studio_preview_api_freezes_same_role_objects_as_queue(self):
        from dataclasses import replace
        from app.api.v1 import skill_test
        from app.core.config import get_settings
        fid,_=self.file();raw=[dict(file_id=fid,role='patient_data',association_confirmed=True)]
        created=[]
        real_stream = streams.stream_skill_run
        async def preview(*args,**kwargs):
            run,generator=await real_stream(*args,**kwargs)
            await generator.aclose();created.append(run)
            async def empty():
                if False: yield ''
            return run,empty()
        app=FastAPI();app.include_router(skill_test.router,prefix='/api/v1')
        app.dependency_overrides[get_current_user]=lambda:CurrentUser(self.owner,'member','fixture','fixture','standard')
        def db():
            with self.connection() as conn: yield conn
        app.dependency_overrides[get_db]=db
        with patch.object(skill_test,'get_settings',return_value=replace(get_settings(),feature_skill_studio=True)),patch.object(streams,'stream_skill_run',side_effect=preview):
            response=TestClient(app).post(f'/api/v1/skill-editor/{self.sid}/versions/{self.svid}/preview-stream',json=dict(inputs=self.raw(),supplementary_files=raw))
        self.assertEqual(response.status_code,200,response.text)
        with self.connection() as conn:
            run=self.launch(conn,False,raw)
            records=[json.loads(conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()['inputs_json'])['supplementary_files'] for rid in [run,created[0]]]
            self.assertEqual(records[0],records[1])

    def test_xlsx_locations_and_three_large_files_share_8000(self):
        import io, openpyxl
        book=openpyxl.Workbook();sheet=book.active;sheet.title='检验单'
        sheet.append(['项目','结果','患者姓名']);sheet.append(['体重','60 kg','合成姓名甲'])
        other = book.create_sheet('第二张')
        other.append(['患者姓名','项目','结果']);other.append(['合成姓名甲','血糖','6 mmol/L'])
        blob=io.BytesIO();book.save(blob);book.close()
        fid,_=self.file(blob.getvalue(),suffix='.xlsx')
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=fid,role='patient_data',association_confirmed=True)])
            packet=sup.prepare(conn,run)[0]
            cell=next(i for i in packet['items'] if i['text']=='项目: 体重；结果: 60 kg')['source']['location']
            self.assertEqual((cell['sheet'],cell['row'],cell['cells'][1]['cell']),('检验单',2,'B2'))
            self.assertEqual([i['location'] for i in sup.model_packet(packet)['items']], ['检验单/2', '第二张/2'])
            self.assertNotIn('合成姓名甲', sup.encoded(sup.model_packet(packet)))
        book = openpyxl.load_workbook(blob)
        book['第二张']['A2'] = '合成姓名乙'
        invalid = io.BytesIO()
        book.save(invalid);book.close()
        bad_id, _ = self.file(invalid.getvalue(), suffix='.xlsx')
        with self.connection() as conn, self.assertRaisesRegex(ValueError, 'SUPPLEMENT_MULTI_PATIENT_TABLE'):
            self.launch(conn, False, [dict(file_id=bad_id, role='patient_data', association_confirmed=True)])
        files=[self.file('项目,结果\n'+('体重,60 kg\n'*100))[0] for _ in range(3)]
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=f,role='reference') for f in files])
            packets=sup.prepare(conn,run)
            from app.services.patient_record_output_budget import size
            self.assertLessEqual(size([sup.model_packet(p) for p in packets]),8000)
            self.assertTrue(any(p['has_more'] for p in packets))

    def test_api_schema_source_download_and_preview_acl(self):
        from app.api.v1 import skill_runs,skill_test
        from app.api.v1.skill_test import _project_saved_version_preview
        fid,_=self.file()
        with self.connection() as conn:
            run=self.launch(conn,True,[dict(file_id=fid,role='patient_data',association_confirmed=True)])
            context,delivery,_=self.activate(conn,run)
            result=gate.validate_report(conn,run,self.draft(context,delivery),model_delivery=delivery)
            conn.execute('UPDATE general_runs SET trace_json=%s,output_object_json=%s WHERE run_id=%s',
                (json.dumps({sup.PRIVATE_KEY:sup.private_area(delivery,conn,run)}),json.dumps(result['output_object']),run))
            conn.commit()
        app=FastAPI();app.include_router(skill_runs.router,prefix='/api/v1');app.include_router(skill_test.router,prefix='/api/v1')
        user=CurrentUser(self.owner,'member','fixture','fixture','standard')
        app.dependency_overrides[get_current_user]=lambda:user
        def db():
            with self.connection() as conn: yield conn
        app.dependency_overrides[get_db]=db
        client=TestClient(app)
        invalid=client.post('/api/v1/skill-runs',json=dict(skill_id=self.sid,supplementary_files=[dict(file_id=fid)]))
        self.assertEqual(invalid.status_code,422)
        ref=next(iter(delivery.supplement_receipts))
        endpoint=f'/api/v1/skill-runs/{run}/supplement-sources/{ref}'
        self.assertEqual(client.get(endpoint).status_code,200)
        self.assertEqual(client.get(endpoint+'/download').status_code,200)
        with self.connection() as conn:
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s',(self.other,fid))
            with self.assertRaises(HTTPException) as error:
                _project_saved_version_preview(conn,run,user_id=self.owner,is_admin=False)
            self.assertEqual(error.exception.status_code,403)
        self.assertEqual(client.get(endpoint).status_code,403)
        self.assertEqual(client.get(endpoint+'/download').status_code,403)
