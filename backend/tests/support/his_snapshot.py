"""Synthetic MDA rows and a private PostgreSQL fixture (never clinical samples)."""
import unittest
from tests.unit import test_patient_record_api as fixtures



class SnapshotPGBase(unittest.TestCase):
    setUpClass=classmethod(fixtures.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass=classmethod(fixtures.PatientRecordApiTests.tearDownClass.__func__)
    setUp=fixtures.PatientRecordApiTests.setUp
    connection=fixtures.PatientRecordApiTests.connection
    client=fixtures.PatientRecordApiTests.client
    upload=fixtures.PatientRecordApiTests.upload

    def source_only_run(self):
        """A frozen original-reading consumer, not a default medication check."""
        import json
        from tests.unit.test_patient_record_p2m1_pg import PatientRecordM1PGTests
        run_id=PatientRecordM1PGTests.host_run(self,self.owner)
        material=dict(record_reading_contract='skill_loop_v1',
            input_schema={'fields':[{'key':'record','type':'encounter','required':True}]},
            plan=dict(schema_version='material_plan_v1',ledger_mode='not_applicable',
                      blocks=[dict(key='original',block='record.original_pages',version=1,params={})]))
        with self.connection() as conn:
            conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
                         (json.dumps({'_material_plan_snapshot':material}),run_id))
        return run_id

    def seed(self, body='原文\n😀', *, empty=False):
        import uuid
        info_id=uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("INSERT INTO mda_medcase_info(id,instid,mc_code,patient_name,visit_type,visit_number,visit_date) VALUES(%s,'synthetic','00012345','合成',2,'00056789','2026-01-01')",(info_id,))
            if not empty:
                conn.execute("INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content,data_json) VALUES(%s,%s,'LONGTERM_ORDER','MEDICATION',%s,%s::jsonb)", (uuid.uuid4().hex,info_id,body,'"{\\"dose\\":\\"1 mg\\"}"'))
        return info_id
