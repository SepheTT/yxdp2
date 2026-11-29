from tests.support import test_env  # noqa: F401

from copy import deepcopy
from io import BytesIO
import json
import unittest
import uuid
from unittest.mock import patch
from openpyxl import Workbook, load_workbook
from app.core.database import execute, fetch_one, get_conn, utc_now_iso
from app.services import result_item_review_service as reviews
from app.services.skill_result_view_service import ResultViewError, batch_view
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema
from tests.unit.test_result_item_reviews import scope_report


class ItemReviewPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix='item_reviews')

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def setUp(self):
        self.run_id, self.skill_id = str(uuid.uuid4()), str(uuid.uuid4())
        self.report = dict(schema_version='check_items/v1', items=[dict(object_id='o', check_id='c',
            object_name='合成对象', check_label='检查一', conclusion_code='issue', conclusion='有问题',
            reason='合成原因', basis=[dict(quote='合成原文')])])
        now = utc_now_iso()
        with get_conn() as conn:
            execute(conn, '''INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,status,created_at,updated_at)
                VALUES (%s,'s',%s,'drug','general','published',%s,%s)''', (self.skill_id,self.skill_id,now,now))
            execute(conn, '''INSERT INTO general_runs(run_id,skill_id,user_id,input_text,status,created_at,output_object_json,visibility_scope,department_id)
                VALUES (%s,%s,'review-owner','','success',%s,%s,'shared','review-dept')''',
                (self.run_id,self.skill_id,now,json.dumps(self.report,ensure_ascii=False)))
            conn.commit()

    def read(self, conn, **extra):
        return reviews.read(conn,self.run_id,user_id=extra.pop('user_id','review-owner'),role=extra.pop('role','member'),**extra)

    def save(self, conn, item, **extra):
        return reviews.save(conn,self.run_id,user_id=extra.pop('user_id','review-owner'),role=extra.pop('role','member'),
            item_key=item['item_key'],item_hash=item['item_hash'],expected_revision=item['revision'],
            status=extra.pop('status','confirmed'),note=extra.pop('note','已核对原文'),**extra)

    def test_round_trip_immutable_report_conflicts_and_history(self):
        with get_conn() as conn:
            before = fetch_one(conn,'SELECT output_object_json FROM general_runs WHERE run_id=%s',(self.run_id,))
            original = self.read(conn)['items'][0]
            current = self.save(conn,original); conn.commit()
            self.assertEqual(current['pending_count'],0)
            self.assertEqual(current['items'][0]['history'][0]['note'],'已核对原文')
            self.assertTrue(current['items'][0]['updated_at'])
            self.assertEqual(before,fetch_one(conn,'SELECT output_object_json FROM general_runs WHERE run_id=%s',(self.run_id,)))
            with self.assertRaises(ResultViewError) as conflict:
                self.save(conn,original,status='dismissed')
            self.assertEqual(conflict.exception.status,409); conn.rollback()
            changed = deepcopy(self.report); changed['items'][0]['basis'][0]['quote']='新的原文'
            execute(conn,'UPDATE general_runs SET output_object_json=%s WHERE run_id=%s',
                (json.dumps(changed,ensure_ascii=False),self.run_id)); conn.commit()
            with self.assertRaises(ResultViewError) as stale:
                self.save(conn,current['items'][0],status='resolved')
            self.assertEqual(stale.exception.status,409);conn.rollback()
            fresh = self.read(conn)
            self.assertEqual(fresh['pending_count'],1)
            self.assertFalse(fresh['items'][0]['history'][0]['current_result'])

    def test_archive_is_idempotent_and_only_filters_product_lists(self):
        from app.services.skill_run_router_service import SkillRunRouteError, export_skill_runs, list_skill_runs, set_run_archived
        actor = dict(user_id='review-owner', role='admin')
        def listing(conn, **filters):
            return list_skill_runs(conn, skill_id=self.skill_id, department=None, is_department_head=False,
                                   **actor, **filters)
        with get_conn() as conn:
            self.assertEqual(listing(conn)['total'], 1)
            with self.assertRaises(SkillRunRouteError) as caught:
                set_run_archived(conn, self.run_id, archived=True, user_id='review-owner', role='member')
            self.assertEqual(caught.exception.status_code, 403)
            archived = set_run_archived(conn, self.run_id, archived=True, **actor)
            self.assertIsNotNone(archived['archived_at'])
            self.assertEqual(set_run_archived(conn, self.run_id, archived=True, **actor), archived)
            self.assertEqual(listing(conn)['total'], 0)
            self.assertEqual(listing(conn, archived=True)['total'], 1)
            self.assertEqual(self.read(conn)['total'], 1)
            with self.assertRaises(SkillRunRouteError) as caught:
                export_skill_runs(conn, skill_id=self.skill_id, department=None, **actor)
            self.assertEqual(caught.exception.status_code, 404)
            self.assertIsNone(set_run_archived(conn, self.run_id, archived=False, **actor)['archived_at'])
            self.assertEqual(listing(conn)['total'], 1)
            events = conn.execute("""SELECT payload_json FROM general_run_events
                WHERE run_id=%s AND event_type='run_archive_changed' ORDER BY seq""", (self.run_id,)).fetchall()
            self.assertEqual([json.loads(row['payload_json'])['archived'] for row in events], [True, False])

    def test_read_acl_precedes_write_and_owner_viewer_cannot_write(self):
        with get_conn() as conn:
            item = self.read(conn)['items'][0]
            with patch('app.services.object_access_policy._lookup_user_department', return_value='review-dept'):
                self.assertEqual(self.read(conn,user_id='same-dept')['total'],1)
                self.assertFalse(self.read(conn,user_id='same-dept')['editable'])
                for args in (dict(user_id='same-dept'),dict(role='viewer')):
                    with self.assertRaises(ResultViewError) as denied:
                        self.save(conn,item,**args)
                    self.assertEqual(denied.exception.status,403)
                    conn.rollback()
            with patch('app.services.object_access_policy.check_object_read_access',return_value='access_denied'):
                with self.assertRaises(ResultViewError):
                    self.save(conn,item,role='admin')
            conn.rollback()
            self.assertEqual(self.read(conn)['pending_count'],1)

    def test_old_table_no_child_persists_and_exports_status(self):
        with get_conn() as conn:
            # The scope is the parent run and iteration index, not a fabricated child run.
            from unittest.mock import patch
            saved = dict(result=dict(findings=[dict(check_label='检查一',verdict='需人工',reason='资料缺口')]))
            real_one = reviews.fetch_one
            def one(c, sql, params):
                if 'FROM workflow_v2_iteration_items' in sql:
                    return dict(result_json=json.dumps(saved,ensure_ascii=False))
                return real_one(c,sql,params)
            with patch.object(reviews,'fetch_one',side_effect=one):
                value=self.read(conn,item_index=4)
                result=self.save(conn,value['items'][0],item_index=4,status='resolved');conn.commit()
                self.assertEqual(self.read(conn,item_index=4)['pending_count'],0)
                self.assertEqual(result['items'][0]['item_key'],'table/4/findings/0')
                book=Workbook();out=BytesIO();book.save(out)
                data=reviews.with_export_reviews(out.getvalue(),conn,self.run_id,user_id='review-owner',role='member',
                    rows=[dict(item_index=4,label='合成表格对象',child_run_id='text-child',review_scope='table_item')])
                sheet=load_workbook(BytesIO(data))['复核处理']
                self.assertEqual(sheet.cell(2,4).value,'已处理')
                self.assertEqual(sheet.cell(2,5).value,'已核对原文')

    def test_pending_filter_is_before_paging(self):
        rows=[dict(item_index=i,bucket='problem',review_pending_count=0 if i < 51 else 1) for i in range(53)]
        with patch('app.services.skill_result_view_service.batch_rows',return_value=(rows,None)):
            value=batch_view(None,'parent',user_id='u',role='member',only_pending=True,limit=1)
        self.assertEqual(value['filtered'],2)
        self.assertEqual(value['rows'][0]['item_index'],51)

    def test_scope_review_reuses_storage_acl_and_stale_history(self):
        report = scope_report()
        with get_conn() as conn:
            execute(conn, 'UPDATE general_runs SET output_object_json=%s WHERE run_id=%s',
                    (json.dumps(report, ensure_ascii=False), self.run_id))
            execute(conn, '''INSERT INTO users(user_id,username,display_name,password_hash,created_at,updated_at)
                VALUES ('review-owner','review-owner','合成复核人','unused',%s,%s)''', (utc_now_iso(), utc_now_iso()))
            conn.commit()
            first, second, third = self.read(conn)['items']
            for params, status in ((dict(role='viewer'), 403), (dict(status='pending'), 422)):
                with self.assertRaises(ResultViewError) as caught:
                    self.save(conn, first, **params)
                self.assertEqual(caught.exception.status, status)
                conn.rollback()
            self.save(conn, first)
            self.save(conn, second, status='dismissed')
            value = self.save(conn, third, status='resolved')
            conn.commit()
            self.assertEqual(reviews.scope_counts(value), dict(reviewed=3, unreviewed=0))
            reviewed = value['items'][0]
            self.assertEqual(reviewed['review_notice'], reviews.SCOPE_NOT_CHECKED)
            self.assertEqual(reviewed['user_label'], '合成复核人')
            self.assertTrue(reviewed['updated_at'])
            self.assertEqual(json.loads(fetch_one(conn, 'SELECT output_object_json FROM general_runs WHERE run_id=%s',
                                                   (self.run_id,))['output_object_json']), report)
            with self.assertRaises(ResultViewError) as caught:
                self.save(conn, first, status='dismissed')
            self.assertEqual(caught.exception.status, 409)
            conn.rollback()
            report['coverage_snapshot']['objects'][0]['name'] = '合成药新名称'
            execute(conn, 'UPDATE general_runs SET output_object_json=%s WHERE run_id=%s',
                    (json.dumps(report, ensure_ascii=False), self.run_id))
            conn.commit()
            fresh = self.read(conn)['items'][0]
            self.assertEqual(fresh['status'], 'pending')
            self.assertNotIn('review_notice', fresh)
            self.assertFalse(fresh['history'][0]['current_result'])

    def test_legacy_record_export_does_not_promote_unverified_facts(self):
        with get_conn() as conn:
            report=dict(encounter_ref={'version_id':'v'},issues=[],facts=[dict(record_evidence_status=status,
                assertion=status+'断言',record_refs=[dict(excerpt=status+'原文')]) for status in ('verified','blocked','unverified')])
            execute(conn,'UPDATE general_runs SET output_object_json=%s WHERE run_id=%s',
                (json.dumps(report,ensure_ascii=False),self.run_id));conn.commit()
            book=load_workbook(BytesIO(reviews.result_workbook(conn,self.run_id,user_id='review-owner',role='member',rows=[])))
            rows=list(book['原文出处'].values)
            self.assertEqual(rows,[('内容','原文'),('verified断言','verified原文')])


if __name__=='__main__':
    unittest.main()
