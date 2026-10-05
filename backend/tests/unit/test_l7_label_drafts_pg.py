"""Private drafts persist on real test PG; only synthetic contents."""
from tests.support import test_env  # noqa: F401
import json
from unittest.mock import patch
from tests.unit import test_skill_run_patient_record_result as saving
from app.services.material_blocks import drafts
from app.services.trace_view_service import build_general_run_trace_payload
from app.api.v1.patient_records import report_drafts
from app.services.patient_record_run_context import load_user
from fastapi import HTTPException
import unittest


class DraftPG(unittest.TestCase):
    setUpClass=classmethod(saving.PatientReportSavingPG.setUpClass.__func__)
    tearDownClass=classmethod(saving.PatientReportSavingPG.tearDownClass.__func__)
    connection=saving.PatientReportSavingPG.connection
    client=saving.PatientReportSavingPG.client
    upload=saving.PatientReportSavingPG.upload
    encounter=saving.PatientReportSavingPG.encounter
    readable=saving.PatientReportSavingPG.readable
    setUp=saving.PatientReportSavingPG.setUp
    raw=saving.PatientReportSavingPG.raw
    launch=saving.PatientReportSavingPG.launch

    def test_original_rounds_acl_private_api_trace_and_run_cascade(self):
        with self.connection() as conn:
            run_id=self.launch(conn,False);conn.commit()
            raw='```json\n{"report":"SYNTHETIC ORIGINAL"}\n```'
            with patch.object(drafts,'get_conn',self.connection):
                drafts.persist(run_id,1,raw)
                drafts.persist(run_id,1,status='failed',audit=dict(rejections=[dict(path='issues[0]',reason='issue_fact_not_verified')]))
                drafts.persist(run_id,2,'SYNTHETIC SECOND')
                drafts.persist(run_id,2,status='success',audit=dict(repairs=[dict(path='ledger[0].verdict',rule='required_field_missing',action='not_applicable_from_category')]))
            records=drafts.read(conn,run_id,self.owner)
            self.assertEqual([r['round_no'] for r in records],[1,2]);self.assertEqual(records[0]['model_content'],raw)
            self.assertIn('issue_fact_not_verified',records[0]['review_json'])
            for actor in (self.other,):
                with self.assertRaises(HTTPException):drafts.read(conn,run_id,actor)
            response=report_drafts(run_id,load_user(conn,self.owner),conn)
            self.assertEqual(response.headers['cache-control'],'private, no-store')
            self.assertIn(raw,json.loads(response.body)['data']['drafts'][0]['model_content'])
            step=dict(step='material_medication_lookup',host_calls=1,drugs=[dict(entry_ids=['synthetic-entry'],matched_doc_ids=['label'],sections=['用法用量'])])
            trace=build_general_run_trace_payload(runtime_mode='deep_agent',agent_trace=dict(steps=[step]))
            conn.execute('UPDATE general_runs SET trace_json=%s WHERE run_id=%s',(json.dumps(trace),run_id));conn.commit()
            from app.services.general_task_service import get_general_task
            detail=get_general_task(conn,run_id)
            self.assertNotIn(raw,json.dumps(detail,ensure_ascii=False))
            self.assertEqual(detail['trace']['steps'][0],step)
            conn.execute('DELETE FROM general_run_events WHERE run_id=%s',(run_id,))
            conn.execute('DELETE FROM general_runs WHERE run_id=%s',(run_id,));conn.commit()
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM patient_record_report_drafts WHERE run_id=%s',(run_id,)).fetchone()['n'],0)
