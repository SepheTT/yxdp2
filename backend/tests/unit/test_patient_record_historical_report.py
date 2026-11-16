"""Historical report ACL follows the record, while execution stays active-only."""
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from app.services import patient_record_run_access as access
from app.services import skill_run_router_service as router
from tests.unit import test_skill_run_encounter_contract as s2


class HistoricalReportPG(unittest.TestCase):
    setUpClass = classmethod(s2.EncounterInputPGContracts.setUpClass.__func__)
    tearDownClass = classmethod(s2.EncounterInputPGContracts.tearDownClass.__func__)
    connection = s2.EncounterInputPGContracts.connection
    client = s2.EncounterInputPGContracts.client
    upload = s2.EncounterInputPGContracts.upload
    encounter = s2.EncounterInputPGContracts.encounter
    readable = s2.EncounterInputPGContracts.readable
    setUp = s2.EncounterInputPGContracts.setUp
    raw = s2.EncounterInputPGContracts.raw
    launch = s2.EncounterInputPGContracts.launch

    def test_voided_report_read_list_label_and_new_run_refusal(self):
        with self.connection() as conn:
            run_id = self.launch(conn, False)
            conn.execute("UPDATE general_runs SET status='success',output='历史结果' WHERE run_id=%s", (run_id,))
            self.assertEqual(access.bound_run_read_access(conn, run_id, self.owner), (True, None))
            conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s", (self.vid,))
        for actor, allowed in ((self.owner, True), (self.other, False)):
            with self.connection() as conn:
                self.assertEqual(access.bound_run_read_access(conn, run_id, actor),
                    (True, None if allowed else 'access_denied'))
                clause, params = access.bound_run_read_where(user_id=actor, conn=conn)
                visible = conn.execute(f'SELECT run_id FROM general_runs gr WHERE run_id=%s AND {clause}',
                    [run_id, *params]).fetchall()
                self.assertEqual(bool(visible), allowed)
                with patch.object(router, '_ensure_general_engine_enabled'):
                    if allowed:
                        result = router.get_skill_run_detail(conn, run_id, user_id=actor, role='member',
                            department=None, is_department_head=False)
                        self.assertEqual(result['record_version_status'], 'voided')
                        self.assertEqual(result['analysis_result']['output'], '历史结果')
                    else:
                        with self.assertRaises(router.SkillRunRouteError):
                            router.get_skill_run_detail(conn, run_id, user_id=actor, role='member',
                                department=None, is_department_head=False)
        for query in ('', '?version_id=' + self.vid):
            response = self.client().get(f'/api/v1/patient-records/encounters/{self.eid}/runs' + query)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['data']['total'], 1)
            self.assertEqual(response.json()['data']['items'][0]['record_version_status'], 'voided')
        self.assertEqual(self.client(self.other).get(
            f'/api/v1/patient-records/encounters/{self.eid}/runs').status_code, 404)
        # Live database role, rather than a claimed API admin role, owns the ACL.
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.other,))
            self.assertEqual(access.bound_run_read_access(conn, run_id, self.other), (True, None))
            clause, params = access.bound_run_read_where(user_id=self.other, conn=conn)
            self.assertEqual(len(conn.execute(f'SELECT run_id FROM general_runs gr WHERE run_id=%s AND {clause}',
                [run_id, *params]).fetchall()), 1)
        for stream in (False, True):
            with self.connection() as conn:
                with self.assertRaises(HTTPException) as raised:
                    self.launch(conn, stream)
                self.assertEqual(raised.exception.detail, 'PATIENT_RECORD_VERSION_VOIDED')
        with self.connection() as conn:
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, self.eid))
            self.assertEqual(access.bound_run_read_access(conn, run_id, self.owner), (True, 'access_denied'))
            clause, params = access.bound_run_read_where(user_id=self.owner, conn=conn)
            self.assertFalse(conn.execute(f'SELECT run_id FROM general_runs gr WHERE run_id=%s AND {clause}',
                [run_id, *params]).fetchall())
