"""PR5 persisted parent/children + original proof/read APIs in an isolated PG schema."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from uuid import uuid4
from app.core.database import loads_json
from app.services import general_authoring_service as authoring
from app.services import general_task_service as tasks
from app.services import general_workflow_v2_service as v2
from app.services import general_workflow_v2_studio_projection as studio
from tests.unit import test_workflow_cards_pg as pg_fixtures
from tests.unit.test_workflow_cards import draft, card, source


class CardsRunsPG(unittest.TestCase):
    setUpClass = classmethod(pg_fixtures.CardsPG.setUpClass.__func__)
    tearDownClass = classmethod(pg_fixtures.CardsPG.tearDownClass.__func__)
    connection = pg_fixtures.CardsPG.connection
    prepare = pg_fixtures.CardsPG.prepare

    def setUp(self):
        with self.connection() as conn:
            conn.execute("DELETE FROM general_run_events")
            conn.execute("DELETE FROM general_runs")
        pg_fixtures.CardsPG.setUp(self)
        with self.connection() as conn:
            # Prompt children use the existing offline/mock model; no sandbox or provider.
            conn.execute("UPDATE skill_versions SET runtime_mode='default', compiled_dsl_json=%s WHERE skill_id LIKE 'child_%%'",
                         (json.dumps(dict(prompt_template='整理 {{context}}')),))

    def parent(self, value=None):
        with self.connection() as conn:
            assembled=self.prepare(conn,value)
            self.assertFalse(assembled['issues'],assembled)
            session=dict(session_id=str(uuid4()),request_id=str(uuid4()),object_type='workflow',operation='create',
                workflow_format='general_workflow_v2',resources=[], current_valid_snapshot=dict(display_name='合成流程',description='PR5离线运行',
                    workflow_spec={'workflow_definition':assembled['projection']}))
            with patch.object(authoring,'_runtime_model_ready',return_value=True):
                result=authoring.apply_session_candidate(conn,session=session,user_id='cards-user',is_admin=False)
            sidecar=dict(schema_version='workflow_cards/v1',cards=value or draft(),step_node_map=assembled['step_node_map'],
                execution_definition_hash=assembled['execution_definition_hash'])
            conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
                (json.dumps(dict(workflow_cards=sidecar)),result['version_id']))
            conn.commit()
        return result,assembled

    def row(self,result):
        with self.connection() as conn:
            return conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(result['version_id'],)).fetchone()

    def run_parent(self,result,*,files=None,purpose='studio_eval',inputs=None,options=None):
        with self.connection() as conn:
            return tasks.run_skill_sync(conn,skill_id=result['skill_id'],version=self.row(result), input_text='合成材料',
                user_id='cards-user',is_admin=False,safe_mode=False,lifecycle_enforcement='allow_non_active',run_purpose=purpose,
                runtime_file_ids=[f['file_id'] for f in (files or [])],
                 options_override=dict(_workflow_inputs=inputs or {'question':'合成材料'},**(options or {})))

    def readiness(self,result):
        with self.connection() as conn:
            return studio.build_workflow_v2_publish_readiness(conn,skill_id=result['skill_id'],version_id=result['version_id'],user_id='cards-user',is_admin=False)

    def test_persisted_children_exact_versions_full_proof_position_and_semantics(self):
        result,assembled=self.parent();run=self.run_parent(result)
        self.assertEqual(run['status'],'success',run)
        with self.connection() as conn:
            parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run['run_id'],)).fetchone()
            children=conn.execute('SELECT * FROM general_runs WHERE parent_run_id=%s ORDER BY skill_id',(run['run_id'],)).fetchall()
            self.assertEqual([r['skill_version_id'] for r in children],['version_a','version_b'])
            self.assertTrue(all(r['status']=='success' and r['run_purpose']=='studio_eval' for r in children))
            snap=loads_json(parent['skill_version_snapshot_json'],{})
            self.assertEqual([s['skill_version_id'] for s in snap['workflow_cards_display_snapshot']['steps']],['version_a','version_b'])
            trace=loads_json(parent['workflow_trace_json'],{})
            child_ids={e['child_run_id'] for e in trace['nodes'] if e.get('child_run_id')}
            self.assertEqual(child_ids,{r['run_id'] for r in children})
        self.assertTrue(self.readiness(result)['publishable'])
        original=self.row(result);graph=loads_json(original['compiled_dsl_json'],{})
        graph['nodes'][1]['position']['x'] += 100
        with self.connection() as conn:
            v2.autosave_workflow_v2_draft(conn,skill_id=result['skill_id'],version_id=result['version_id'],workflow_definition=graph,
                expected_draft_etag_hash=v2.compute_draft_etag_hash(loads_json(original['compiled_dsl_json'],{})),user_id='cards-user',is_admin=False)
        self.assertTrue(self.readiness(result)['tested'])
        moved=self.row(result);# A different, valid execution input contract invalidates the old proof.
        graph['nodes'][0]['config']['fields'][0]['label']='新输入名'
        graph['nodes'][0]['config']['fields'][0]['required']=False
        with self.connection() as conn:
            v2.autosave_workflow_v2_draft(conn,skill_id=result['skill_id'],version_id=result['version_id'],workflow_definition=graph,
                expected_draft_etag_hash=v2.compute_draft_etag_hash(loads_json(moved['compiled_dsl_json'],{})),user_id='cards-user',is_admin=False)
        self.assertFalse(self.readiness(result)['tested'])

    def test_production_failed_selected_and_cancelled_do_not_prove_publish(self):
        result,assembled=self.parent()
        production=self.run_parent(result,purpose='production_review')
        self.assertEqual(production['status'],'success')
        self.assertFalse(self.readiness(result)['tested'])
        selected=self.run_parent(result,options={'workflow_v2_test_scope':'selected_step','workflow_v2_target_node_id':assembled['step_node_map']['a']['skill']})
        self.assertEqual(selected['status'],'success',selected)
        with self.connection() as conn:
            row=conn.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(selected['run_id'],)).fetchone()
            self.assertEqual(loads_json(row['skill_version_snapshot_json'],{})['workflow_v2_proof']['test_scope'],'selected_step')
        self.assertFalse(self.readiness(result)['tested'])
        with self.assertRaisesRegex(Exception,'workflow_input_invalid'):
            self.run_parent(result,inputs={'wrong':'missing required'})
        with self.connection() as conn:
            failed=conn.execute("SELECT status FROM general_runs WHERE skill_id=%s ORDER BY created_at DESC LIMIT 1",(result['skill_id'],)).fetchone()
        self.assertEqual(failed['status'],'failed')
        self.assertFalse(self.readiness(result)['tested'])
        full=self.run_parent(result)
        with self.connection() as conn: conn.execute("UPDATE general_runs SET status='cancelled' WHERE run_id=%s",(full['run_id'],))
        self.assertFalse(self.readiness(result)['tested'])

    def test_published_parent_stays_pinned_after_child_upgrade_and_run_snapshot_survives(self):
        result,_=self.parent();trial=self.run_parent(result)
        self.assertTrue(self.readiness(result)['tested'])
        with self.connection() as conn:
            # Synthetic published fixture: publication policy is separately checked by readiness.
            conn.execute("UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s",(result['version_id'],))
            conn.execute("UPDATE skills SET status='published' WHERE skill_id=%s",(result['skill_id'],))
            conn.execute("UPDATE skill_versions SET is_published=0 WHERE skill_version_id IN ('version_a','version_b')")
        run=self.run_parent(result,purpose='production_review')
        self.assertEqual(run['status'],'success',run)
        with self.connection() as conn:
            child=conn.execute('SELECT skill_version_id FROM general_runs WHERE parent_run_id=%s',(run['run_id'],)).fetchall()
            self.assertEqual({r['skill_version_id'] for r in child},{'version_a','version_b'})
            conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',('{}',result['version_id']))
            from app.api.v1.skill_test import _project_saved_version_preview
            old=_project_saved_version_preview(conn,trial['run_id'],user_id='cards-user',is_admin=False)
            self.assertEqual(old['skill_version_snapshot']['workflow_cards_display_snapshot']['steps'][0]['skill_version_id'],'version_a')

    def test_each_partial_and_two_upstream_merge_use_real_persisted_trace(self):
        value=draft();value['start_fields'][0]['type']='list<file>'
        value['steps'][0].update(handling='each',items_source=source('start','question'))
        value['steps'][0]['inputs']['context'].update(source=source('iteration','item'),transform='read_file_text')
        value['steps'][1]['inputs']['context'].update(source=source('step','items','a'),encoding='json_text')
        value['steps'][1]['inputs']['statuses']=dict(source=source('step','item_statuses','a'),encoding='json_text')
        with self.connection() as conn:
            schema=dict(fields=[dict(key='context',type='textarea',required=True),dict(key='statuses',type='textarea',required=True)])
            conn.execute('UPDATE skill_versions SET input_schema_json=%s WHERE skill_id=%s',(json.dumps(schema),'child_b'))
        result,assembled=self.parent(value)
        original=tasks._execute_default
        def offline(version,text,**kwargs):
            if '合成失败项' in text and version['skill_id']=='child_a': raise ValueError('synthetic item failure')
            return original(version,text,**kwargs)
        files=[dict(file_id='synthetic-file-'+str(i),original_name='合成对象.txt',inline_context=text) for i,text in enumerate(['合成对象一','合成失败项','合成对象三'])]
        with self.connection() as conn:
            for file in files:
                conn.execute("INSERT INTO files(file_id,original_name,storage_key,file_sha256,file_size_bytes,inline_context,created_at,owner_user_id,visibility_scope) VALUES(%s,%s,%s,'synthetic-hash',10,%s,'fixture','cards-user','user')", (file['file_id'],file['original_name'],file['file_id'],file['inline_context']))
        with patch.object(tasks,'_execute_default',side_effect=offline):
            run=self.run_parent(result,inputs={'question':[f['file_id'] for f in files]},files=files)
        self.assertEqual(run['status'],'success',run)
        self.assertTrue(run['warnings'])
        with self.connection() as conn:
            row=conn.execute('SELECT workflow_trace_json,output FROM general_runs WHERE run_id=%s',(run['run_id'],)).fetchone()
            trace=loads_json(row['workflow_trace_json'],{})
            container=next(n for n in trace['nodes'] if n['node_id']==assembled['step_node_map']['a']['container'])
            self.assertEqual([i['status'] for i in container['item_statuses']],['success','failed','success'])
            self.assertTrue(any(n['node_id']==assembled['step_node_map']['b']['skill'] and n['status']=='success' for n in trace['nodes']))
        ready=self.readiness(result);self.assertTrue(ready['tested']);self.assertTrue(ready['warnings'])
        with self.connection() as conn:
            receipt=studio.build_workflow_v2_publish_result(conn,skill_id=result['skill_id'],version_id=result['version_id'],user_id='cards-user',is_admin=False)
        self.assertEqual(receipt['test_record']['run_id'],run['run_id'])
        self.assertEqual(receipt['warnings'],ready['warnings'])
        self.assertEqual(receipt['workflow_cards_display_snapshot'],ready['workflow_cards_display_snapshot'])
        value=draft();last=card('c',source('collect','values'));last['inputs']['context']['encoding']='json_text'
        last['collect_sources']=[dict(key='first',source=source('step','text','a')),dict(key='second',source=source('step','text','b'))]
        value['steps'].append(last);value['output_fields'][0]['source']=source('step','text','c')
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET input_schema_json=%s WHERE skill_id=%s',(json.dumps(dict(fields=[dict(key='context',type='textarea',required=True)])),'child_b'))
        result,assembled=self.parent(value);run=self.run_parent(result)
        self.assertEqual(run['status'],'success',run)
        with self.connection() as conn:
            row=conn.execute('SELECT workflow_trace_json FROM general_runs WHERE run_id=%s',(run['run_id'],)).fetchone()
            self.assertTrue(any(n['node_id']==assembled['step_node_map']['c']['merge'] and n['status']=='success' for n in loads_json(row['workflow_trace_json'],{})['nodes']))
