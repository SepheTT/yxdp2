"""Synthetic PostgreSQL S4 inventory, retry, ACL and privacy regressions."""
from tests.support import test_env  # noqa: F401
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from app.services import terminology_collection as collect
from app.services.terminology_vocabulary import load_seed
from tests.unit import test_patient_record_api as fixture


class InventoryPure(unittest.TestCase):
    def setUp(self):
        self.inv = collect.Inventory()
        self.context = dict(owner_id='owner', scope_id='unknown-source', snapshot=load_seed(), generation_id='g1')
        self.ref = dict(version_id='v', parse_run_id='p', unit_id='u', page_no=1, row_no=1, cell_columns=[2])

    def test_unknown_ambiguous_broader_missing_are_not_recognized(self):
        for n, (raw, dim) in enumerate([('bid', 'frequency'), ('院频', 'frequency'), ('iv', 'route'), ('静脉注射或静脉滴注', 'route'), ('', 'route')]):
            self.inv.add(raw, dim, dict(self.ref, row_no=n), **self.context)
        report = self.inv.report()
        self.assertEqual(report['recognized_count'], 1)
        self.assertEqual(report['occurrence_count'], 4)
        self.assertEqual(self.inv.coverage['missing_fields'], 1)
        self.assertEqual({r['status'] for r in report['counts']}, {'matched','unknown','ambiguous','broader_only'})

    def test_generation_and_logical_document_do_not_duplicate_physical_term(self):
        self.inv.add('院频', 'frequency', dict(self.ref, document_id='logical1', excerpt='患者全文'), **self.context)
        self.inv.add('院频', 'frequency', dict(self.ref, document_id='logical2'), **dict(self.context, generation_id='g2'))
        self.assertEqual(len(self.inv.occurrences), 1)
        row = next(iter(self.inv.occurrences.values()))
        self.assertEqual(len(row['observations']), 2)
        self.assertNotIn('患者全文', json.dumps(self.inv.report(), ensure_ascii=False))
        self.inv.add('院频', 'frequency', dict(self.ref, parse_run_id='other'), **self.context)
        self.assertEqual(len(self.inv.occurrences), 2)

    def test_suffix_unknown_retained_without_claiming_frequency_or_route(self):
        collect._name_suffix(self.inv, '合成药片 5mg ivgtt bid 院余词', self.ref, self.context)
        report = self.inv.report()
        self.assertEqual(report['recognized_count'], 0)
        self.assertEqual(report['top_unknown_terms'][0]['dimension'], 'unclassified')
        self.assertNotIn('合成药片', report['top_unknown_terms'][0]['raw_text'])
        self.assertEqual(report['gap_counts'], {'unclassified_usage_remainder': 1})

    def test_missing_location_and_long_text_are_gaps_not_terms(self):
        self.inv.add('bid', 'frequency', {}, **self.context)
        self.inv.add('患者全文' * 50, 'route', self.ref, **self.context)
        self.assertEqual(len(self.inv.occurrences), 0)
        self.assertEqual(len(self.inv.gaps), 2)

    def test_projection_includes_failed_excluded_and_unknown_fields(self):
        source = dict(self.ref, excerpt='院频', char_start=0, char_end=2)
        projection = {bucket: [dict(frequency_raw='院频', field_sources={'frequency':[source]})]
                      for bucket in ('items','unresolved_items','excluded_items')}
        collect.scan_projection(self.inv, projection, self.context, {1})
        self.assertEqual(len(self.inv.occurrences), 1)
        self.assertEqual(self.inv.report()['recognized_count'], 0)

    def test_counts_only_has_no_terms_or_source_identifiers(self):
        self.inv.add('院频', 'frequency', self.ref, **self.context)
        self.inv.gap('missing', self.ref)
        report = self.inv.report(counts_only=True)
        self.assertNotIn('院频', json.dumps(report, ensure_ascii=False))
        self.assertNotIn('source_ref', json.dumps(report))
        self.assertEqual(report['gap_counts']['missing'], 1)

    def test_projection_substring_cannot_upgrade_unknown_mapped_cell(self):
        self.inv.add('bid 必要时', 'frequency', self.ref, **self.context)
        source = dict(self.ref, excerpt='bid 必要时', char_start=0, char_end=7)
        projection = {'items':[dict(frequency_raw='bid',field_sources={'frequency':[source]})]}
        collect.scan_projection(self.inv,projection,self.context,{1})
        self.assertEqual(self.inv.report()['recognized_count'],0)
        self.assertEqual(self.inv.report()['occurrence_count'],1)


class InventoryPG(unittest.TestCase):
    setUpClass = classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection = fixture.PatientRecordApiTests.connection
    client = fixture.PatientRecordApiTests.client
    upload = fixture.PatientRecordApiTests.upload
    encounter = fixture.PatientRecordApiTests.encounter

    def setUp(self):
        self.owner, self.other = 's4-' + uuid.uuid4().hex, 's4-other-' + uuid.uuid4().hex
        with self.connection() as conn:
            for uid in (self.owner, self.other):
                conn.execute("""INSERT INTO users(user_id,username,password_hash,role,is_clinical_reviewer,created_at,updated_at)
                VALUES(%s,%s,'synthetic','member',true,'now','now')""", (uid,uid))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.version_id = self.upload().json()['data']['version_id']
        self.gid, self.sid, self.pid = [uuid.uuid4().hex for _ in range(3)]
        self.page_path = Path(self.tmp.name) / 'page.json'
        self.page_path.write_text('{}')
        self.structure_path = Path(self.tmp.name) / 'structure.json'
        self.structure_path.write_text(json.dumps(dict(version_id=self.version_id, parse_run_id=self.pid, input_hash='structure-hash')))
        self.unit = dict(unit_id='s4-unit', page_no=1, unit_type='table', full_text='', table_ref={'raw_structure':{'rows':[]}}, source={})
        self.snapshot = dict(version_id=self.version_id,parse_run_id=self.pid,structure_id=self.sid,units=[self.unit],documents=[])
        atoms = [dict(atom_id='a'+str(i),unit_id='s4-unit',page_no=1,row_no=i,document_id='logical',
                      cells=['合成药片 5mg ivgtt bid 余词', freq, route]) for i,(freq,route) in enumerate([('bid','po'),('院频','iv'),('夜术前','院途')])]
        self.work = dict(signature='synthetic-map',kind='table',atoms=atoms)
        mapping = dict(series=[dict(dimension='medication_order',columns={'name':0,'frequency':1,'route':2})])
        with self.connection() as conn:
            v = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(self.version_id,)).fetchone()
            conn.execute("""INSERT INTO document_parse_runs(parse_run_id,source_document_id,source_file_id,source_file_sha256,
            parse_strategy,parse_status,created_by,created_at,updated_at) VALUES(%s,%s,%s,%s,'complete_transcription','success',%s,'now','now')""",
                (self.pid,v['document_id'],v['file_id'],v['file_sha256'],self.owner))
            conn.execute('UPDATE encounter_versions SET parse_run_id=%s WHERE version_id=%s',(self.pid,self.version_id))
            conn.execute("""INSERT INTO document_parse_pages(parse_run_id,page_no,status,recognition_method,quality_grade,
            artifact_path,artifact_sha256,updated_at) VALUES(%s,1,'success','synthetic','高可信度',%s,%s,'now')""",
                (self.pid,str(self.page_path),collect.file_hash(self.page_path)))
            conn.execute("""INSERT INTO patient_record_structures(structure_id,version_id,parse_run_id,input_hash,status,
            artifact_path,artifact_sha256,created_at,updated_at) VALUES(%s,%s,%s,'structure-hash','complete',%s,%s,'now','now')""",
                (self.sid,self.version_id,self.pid,str(self.structure_path),collect.file_hash(self.structure_path)))
            conn.execute("""INSERT INTO encounter_fact_generations(generation_id,version_id,parse_run_id,structure_id,input_hash,
            ruleset,model_name,status,snapshot_json,state_json,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,'synthetic','offline','failed',%s,%s,'now','now')""",
                (self.gid,self.version_id,self.pid,self.sid,self.gid,json.dumps(self.snapshot),json.dumps({'maps':{'synthetic-map':mapping}})))
            conn.execute("""INSERT INTO encounter_fact_work_items(generation_id,work_index,input_hash,input_json,status,result_json)
                VALUES(%s,0,'work-hash',%s,'failed',%s)""", (self.gid,json.dumps(self.work),json.dumps({'facts':[], 'outcomes':[{'status':'no_fact'},{'status':'failed'}]})))

    def scan(self, user=None, gid=None):
        with self.connection() as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            return collect.collect(conn,[dict(version_id=self.version_id,generation_id=gid or self.gid)],user or self.owner)

    def test_dry_run_zero_writes_failed_rows_and_leftover_visible(self):
        with self.connection() as conn:
            before = conn.execute('SELECT count(*) AS n FROM terminology_occurrences').fetchone()['n']
        inv = self.scan()
        self.assertEqual(inv.coverage['scanned_mapped_rows'], 3)
        self.assertEqual(inv.report()['recognized_count'], 2)
        self.assertIn('work_failed', inv.report()['gap_counts'])
        self.assertIn('outcome_no_fact', inv.report()['gap_counts'])
        self.assertIn('unclassified_usage_remainder', inv.report()['gap_counts'])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM terminology_occurrences').fetchone()['n'],before)

    def test_rerun_idempotent_review_decision_not_reset_and_privacy(self):
        inv = self.scan()
        with self.connection() as conn:
            self.assertEqual(collect.record(conn,inv,self.owner),len(inv.occurrences))
            conn.execute("UPDATE terminology_candidates SET status='rejected',decision='reject',reason='合成拒绝',revision=2")
        with self.connection() as conn:
            self.assertEqual(collect.record(conn,self.scan(),self.owner),0)
            self.assertEqual(collect.visible_report(conn,self.owner)['occurrence_count'],len(inv.occurrences))
            self.assertEqual({r['status'] for r in conn.execute('SELECT status FROM terminology_candidates')},{'rejected'})
            encoded = json.dumps(collect.visible_occurrences(conn,self.owner),ensure_ascii=False)
            self.assertNotIn('合成药片',encoded)
            self.assertNotIn('excerpt',encoded)
            self.assertNotIn(str(self.page_path),encoded)

    def test_acl_matrix_and_inactive_profile_counts(self):
        with self.connection() as conn: collect.record(conn,self.scan(),self.owner)
        with self.assertRaises(HTTPException): self.scan(self.other)
        with self.connection() as conn:
            self.assertEqual(collect.visible_report(conn,self.other)['occurrence_count'],0)
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s",(self.other,))
            self.assertGreater(collect.visible_report(conn,self.other)['occurrence_count'],0)
            conn.execute("UPDATE users SET is_active=false WHERE user_id=%s",(self.other,))
            with self.assertRaises(HTTPException): collect.visible_report(conn,self.other)
            conn.execute("UPDATE users SET is_active=true,role='member',access_profile='chat_first' WHERE user_id=%s",(self.other,))
            with self.assertRaises(HTTPException): collect.visible_report(conn,self.other)
            conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s",(self.version_id,))
            self.assertEqual(collect.visible_report(conn,self.owner)['occurrence_count'],0)

    def test_record_permission_viewer_and_nonclinical_member(self):
        inv = self.scan()
        for role in ('viewer','member'):
            with self.connection() as conn:
                conn.execute('UPDATE users SET role=%s,is_clinical_reviewer=false WHERE user_id=%s',(role,self.owner))
                with self.assertRaises(HTTPException): collect.record(conn,inv,self.owner)
                self.assertEqual(collect.visible_report(conn,self.owner)['occurrence_count'],0)

    def test_corrupt_artifact_missing_generation_and_structure_gaps(self):
        self.page_path.write_text('corrupt')
        inv = self.scan()
        self.assertEqual(len(inv.occurrences),0)
        self.assertIn('page_artifact_corrupt',inv.report()['gap_counts'])
        self.page_path.write_text('{}')
        inv = self.scan(gid='missing')
        self.assertIn('generation_missing',inv.report()['gap_counts'])
        self.structure_path.write_text('corrupt')
        inv = self.scan()
        self.assertIn('structure_artifact_corrupt',inv.report()['gap_counts'])
        self.assertEqual(len(inv.occurrences),0)

    def test_queue_failure_atomic_rollback_and_retry(self):
        inv = self.scan()
        original = collect.vocabulary.canonical
        def fail(value):
            if isinstance(value,list): raise RuntimeError('synthetic queue failure')
            return original(value)
        with self.connection() as conn:
            before = conn.execute('SELECT count(*) AS n FROM terminology_candidates').fetchone()['n']
            with patch.object(collect.vocabulary,'canonical',side_effect=fail):
                with self.assertRaises(RuntimeError): collect.record(conn,inv,self.owner)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM terminology_candidates').fetchone()['n'],before)
            self.assertEqual(collect.record(conn,inv,self.owner),len(inv.occurrences))

    def test_source_drift_fails_before_queue_writes(self):
        inv = self.scan()
        self.page_path.write_text('corrupt')
        with self.connection() as conn:
            with self.assertRaises(ValueError): collect.record(conn,inv,self.owner)
            self.assertEqual(collect.visible_report(conn,self.owner)['occurrence_count'],0)

    def test_new_generation_same_physical_term_retains_history_not_count(self):
        inv = self.scan()
        with self.connection() as conn: collect.record(conn,inv,self.owner)
        new_gid = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("""INSERT INTO encounter_fact_generations(generation_id,version_id,parse_run_id,structure_id,input_hash,
            ruleset,model_name,status,snapshot_json,state_json,created_at,updated_at)
            SELECT %s,version_id,parse_run_id,structure_id,%s,ruleset,model_name,status,snapshot_json,state_json,created_at,updated_at
            FROM encounter_fact_generations WHERE generation_id=%s""",(new_gid,new_gid,self.gid))
            conn.execute("""INSERT INTO encounter_fact_work_items(generation_id,work_index,input_hash,input_json,status,result_json)
            SELECT %s,work_index,input_hash,input_json,status,result_json FROM encounter_fact_work_items WHERE generation_id=%s""",(new_gid,self.gid))
        later = self.scan(gid=new_gid)
        with self.connection() as conn:
            self.assertEqual(collect.record(conn,later,self.owner),0)
            rows = collect.visible_occurrences(conn,self.owner)
            self.assertEqual(len(rows),len(inv.occurrences))
            self.assertTrue(all({o['generation_id'] for o in r['observations']} == {self.gid,new_gid} for r in rows))

    def test_unstructured_work_and_pending_checkpoint_visible(self):
        work = dict(self.work, atoms=[dict(atom_id='a',unit_id='s4-unit',page_no=1,row_no=None,text='合成自由叙述')])
        with self.connection() as conn:
            conn.execute("UPDATE encounter_fact_work_items SET input_json=%s,status='pending',result_json=NULL WHERE generation_id=%s",(json.dumps(work),self.gid))
        report = self.scan().report()
        self.assertEqual(report['recognized_count'],0)
        self.assertEqual(report['gap_counts']['work_pending'],1)
        self.assertEqual(report['gap_counts']['narrative_not_exhaustively_scanned'],1)
        self.assertNotIn('合成自由叙述',json.dumps(report,ensure_ascii=False))

    def test_checkpoint_drift_rejects_record(self):
        inv = self.scan()
        with self.connection() as conn:
            conn.execute("UPDATE encounter_fact_work_items SET status='complete' WHERE generation_id=%s",(self.gid,))
        with self.connection() as conn:
            with self.assertRaisesRegex(ValueError,'inventory_work_drift'): collect.record(conn,inv,self.owner)
            self.assertEqual(collect.visible_report(conn,self.owner)['occurrence_count'],0)

    def test_scope_isolation_same_term_public_fallback_not_hospital(self):
        from app.services import terminology_store as store
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s",(self.owner,))
            a = store.create_hospital_scope(conn,hospital_name='合成甲医院'+uuid.uuid4().hex,approval_basis='合成确认',user_id=self.owner)
            b = store.create_hospital_scope(conn,hospital_name='合成乙医院'+uuid.uuid4().hex,approval_basis='合成确认',user_id=self.owner)
            for scope,cid in [(a,'bid'),(b,'tid')]:
                draft = dict(base_public_release_id=scope['draft_json']['base_public_release_id'],aliases=[dict(text='院频',dimension='frequency',concept_id=cid,reason='合成批准')])
                saved = store.save_draft(conn,scope['scope_id'],expected_revision=1,draft=draft,user_id=self.owner)
                store.publish(conn,scope['scope_id'],expected_revision=saved['revision'],user_id=self.owner)
        self.assertEqual(self.scan().report()['recognized_count'],2)
        cid = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("""INSERT INTO encounter_identity_confirmations(confirmation_id,version_id,candidates_json,confirmed_values_json,
            modification_basis,config_version,match_result_json,confirmed_by,confirmed_at)
            VALUES(%s,%s,'[]',%s,'合成手动依据','synthetic','{}',%s,'now')""",
            (cid,self.version_id,json.dumps([dict(field='hospital',value=a['hospital_name_raw'],manual=True)]),self.owner))
        inv = self.scan()
        self.assertEqual(inv.report()['recognized_count'],3)
        self.assertTrue(all(x['scope_id']==a['scope_id'] for x in inv.occurrences.values()))
        with self.connection() as conn:
            collect.record(conn,inv,self.owner)
            rows = [r for r in collect.visible_occurrences(conn,self.owner) if r['version_id']==self.version_id]
            self.assertEqual(collect.summarize(rows)['counts'],inv.report()['counts'])

    def test_table_frozen_material_unknown_and_acl(self):
        # The file is synthetic; its source values are frozen, never OCR/model inputs.
        from openpyxl import Workbook
        workbook = Workbook()
        workbook.active['A1'] = '院频'
        path = Path(self.tmp.name) / 'synthetic.xlsx'
        workbook.save(path)
        file_id, run_id = uuid.uuid4().hex, uuid.uuid4().hex
        sha = collect.file_hash(path)
        prescription = {'rows': [{'row': 1, 'fields': {'频次': '院频'}}], 'cell_refs': {'cell-1': dict(field='频次',file_id=file_id,file_hash=sha,sheet='Sheet',anchor='A1',coordinate='A1',raw_text='院频',value='院频')}}
        marker = dict(kind='user_table_review/v1', inputs={'file':file_id, 'mapping': {'supply_days_mapping': {'frequency': '频次'}}},item_count=1)
        with self.connection() as conn:
            conn.execute("""INSERT INTO files(file_id,original_name,storage_key,stored_path,file_sha256,file_size_bytes,uploaded_by,owner_user_id,
                source_channel,lifecycle_status,visibility_scope,created_at) VALUES(%s,'synthetic.xlsx','synthetic/test.xlsx',%s,%s,1,%s,%s,'legacy','active','user','now')""",
                (file_id,str(path),sha,self.owner,self.owner))
            skill_id = uuid.uuid4().hex
            conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,created_at,updated_at)
                VALUES(%s,'synthetic',%s,'general','general','now','now')""",(skill_id,skill_id))
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,user_id,input_text,status,inputs_json,created_at)
                VALUES(%s,%s,%s,'','failed',%s,'now')""",(run_id,skill_id,self.owner,json.dumps({'_table_review':marker})))
            conn.execute("""INSERT INTO workflow_v2_iteration_items(parent_run_id,iteration_node_id,item_index,profile,item_key,
                frozen_input_json,status,created_at,updated_at) VALUES(%s,'review_objects',0,'user_table_review/v1','synthetic',%s,'failed','now','now')""",
                (run_id,json.dumps(prescription)))
        with self.connection() as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            inv = collect.collect(conn,[{'table_run_id':run_id}],self.owner)
        self.assertEqual(inv.report()['recognized_count'],0)
        self.assertEqual(inv.report()['occurrence_count'],1)
        self.assertEqual(inv.report()['gap_counts']['table_field_not_mapped'],1)
        with self.connection() as conn:
            collect.record(conn,inv,self.owner)
            self.assertEqual(collect.visible_report(conn,self.other)['occurrence_count'],0)
            conn.execute("UPDATE files SET source_channel='external_facade' WHERE file_id=%s",(file_id,))
            self.assertEqual(collect.visible_report(conn,self.owner)['occurrence_count'],0)
            conn.execute("UPDATE files SET source_channel='legacy',lifecycle_status='deleted' WHERE file_id=%s",(file_id,))
            self.assertEqual(collect.visible_report(conn,self.owner)['occurrence_count'],0)

    def test_cli_default_dry_run_outside_repo_and_retry_after_queue_error(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('s4_cli',Path(__file__).resolve().parents[3]/'scripts/collect_hospital_vocabulary.py')
        cli = importlib.util.module_from_spec(spec); spec.loader.exec_module(cli)
        # Test the real inside/outside guard relative to a synthetic repository,
        # so TMPDIR can itself be inside the task worktree without bypassing it.
        root_scope = patch.object(cli, 'ROOT', Path(self.tmp.name).resolve() / 'repo')
        root_scope.start(); self.addCleanup(root_scope.stop)
        manifest = Path(self.tmp.name)/'manifest.json'
        manifest.write_text(json.dumps([dict(version_id=self.version_id,generation_id=self.gid)]))
        output = Path(self.tmp.name)/'report.json'
        with self.connection() as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            inv = collect.collect(conn,[dict(version_id=self.version_id,generation_id=self.gid)],self.owner)
        # Actual collect() read-only boundary is exercised above; CLI wiring has no writes by default.
        args = ['--dsn',self.dsn,'--user-id',self.owner,'--manifest',str(manifest),'--output',str(output)]
        # Model an external report root without writing outside constrained
        # TMPDIR. The separate real-checkout rejection below remains exercised.
        real_output_path = cli.output_path
        output_guard = patch.object(cli, 'output_path', side_effect=lambda value:
            Path(value).resolve() if Path(value).resolve() == output.resolve() else real_output_path(value))
        output_guard.start()
        self.addCleanup(output_guard.stop)
        with patch.object(collect,'collect',return_value=inv), patch.object(collect,'record') as write:
            self.assertEqual(cli.main(args),0)
            write.assert_not_called()
        report = json.loads(output.read_text())
        self.assertEqual(report['mode'],'dry-run')
        self.assertTrue(report['top_unknown_terms'])
        with self.assertRaises(Exception): cli.output_path(str(cli.ROOT/'report.json'))

        with patch.object(collect,'collect',return_value=inv), patch.object(collect,'record',side_effect=RuntimeError('synthetic')):
            self.assertEqual(cli.main(args+['--record-candidates']),1)
        self.assertEqual(list(output.parent.glob(output.name+'.*.tmp')),[])
        with patch.object(collect,'collect',return_value=inv), patch.object(collect,'record',return_value=len(inv.occurrences)):
            self.assertEqual(cli.main(args+['--record-candidates']),0)
        self.assertEqual(json.loads(output.read_text())['inserted_occurrences'],len(inv.occurrences))

    def test_stored_fact_field_with_span_and_without_structure_is_gap(self):
        self.snapshot['units'][0]['full_text']='合成 院途'
        with self.connection() as conn:
            conn.execute('UPDATE encounter_fact_generations SET snapshot_json=%s WHERE generation_id=%s',(json.dumps(self.snapshot),self.gid))
            conn.execute("""INSERT INTO encounter_facts(generation_id,occurrence_id,fact_id,dimension,quality,payload_json)
                VALUES(%s,'stored','synthetic','medication_order','confirmed',%s)""",
                (self.gid,json.dumps(dict(fields={'route':'院途'},field_columns={}))))
            conn.execute("""INSERT INTO encounter_fact_sources(generation_id,occurrence_id,source_index,source_id,unit_id,page_no,payload_json)
                VALUES(%s,'stored',0,%s,'s4-unit',1,%s)""", (self.gid,uuid.uuid4().hex,
                json.dumps(dict(unit_id='s4-unit',page_no=1,row_no=None,excerpt='合成 院途',field_spans={'route':'院途'}))))
        inv = self.scan()
        hits = [x for x in inv.occurrences.values() if any(o['origin']=='stored_fact' for o in x['observations'])]
        self.assertEqual(len(hits),1)
        self.assertEqual(hits[0]['raw_text'],'院途')
        self.assertEqual(hits[0]['source_ref']['char_start'],3)
        with self.connection() as conn:
            conn.execute("UPDATE patient_record_structures SET status='failed' WHERE structure_id=%s",(self.sid,))
        inv = self.scan()
        self.assertEqual(inv.report()['gap_counts']['structure_unavailable'],1)
        self.assertEqual(len(inv.occurrences),0)

    def test_no_cell_structure_is_explicit_gap(self):
        work = dict(self.work,atoms=[dict(a,structure_defect=True) for a in self.work['atoms']])
        with self.connection() as conn:
            conn.execute('UPDATE encounter_fact_work_items SET input_json=%s WHERE generation_id=%s',(json.dumps(work),self.gid))
        report = self.scan().report()
        self.assertEqual(report['gap_counts']['unreliable_table_structure'],3)
        self.assertEqual(report['occurrence_count'],0)
