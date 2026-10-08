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

    def seed(self, body='原文\n😀', *, empty=False):
        import uuid
        info_id=uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("INSERT INTO mda_medcase_info(id,instid,mc_code,patient_name,visit_type,visit_number,visit_date) VALUES(%s,'synthetic','00012345','合成',2,'00056789','2026-01-01')",(info_id,))
            if not empty:
                conn.execute("INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content,data_json) VALUES(%s,%s,'LONGTERM_ORDER','MEDICATION',%s,%s::jsonb)", (uuid.uuid4().hex,info_id,body,'"{\\"dose\\":\\"1 mg\\"}"'))
        return info_id
