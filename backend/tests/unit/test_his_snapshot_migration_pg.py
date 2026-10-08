from tests.support import test_env  # noqa: F401
from dataclasses import replace
import json
import psycopg
from sqlalchemy import text
from unittest.mock import patch
from app.core import database_pg as db
from app.core.config import get_settings
from tests.support.his_snapshot import SnapshotPGBase


class SnapshotMigrationTests(SnapshotPGBase):
    def ensure(self):
        with self.engine.begin() as conn:db._ensure_patient_record_snapshot_schema(conn)

    def test_full_init_twice_source_types_and_constraints(self):
        with patch.object(db,'get_engine',return_value=self.engine),patch.object(db,'get_settings',return_value=replace(get_settings(),pg_schema=self.schema)):
            db.init_pg_tables();db.init_pg_tables()
        with self.connection() as conn:
            columns=conn.execute("SELECT table_name,column_name,data_type,character_maximum_length FROM information_schema.columns WHERE table_schema=%s AND table_name IN ('mda_medcase_info','mda_medcase_data')",(self.schema,)).fetchall()
            lookup={(r['table_name'],r['column_name']):r for r in columns}
            self.assertEqual(lookup[('mda_medcase_info','id')]['character_maximum_length'],40)
            self.assertEqual(lookup[('mda_medcase_data','id')]['character_maximum_length'],36)
            self.assertEqual(lookup[('mda_medcase_info','platform_user_id')]['data_type'],'uuid')
            self.assertEqual(lookup[('mda_medcase_data','data_json')]['data_type'],'jsonb')
            self.assertEqual(lookup[('mda_medcase_data','keywords')]['data_type'],'ARRAY')
            constraints=conn.execute("SELECT conname,convalidated FROM pg_constraint WHERE conrelid=ANY(ARRAY['document_content_units'::regclass,'encounter_fact_sources'::regclass,'encounter_versions'::regclass])").fetchall()
            names={c['conname'] for c in constraints}
            self.assertTrue({'fk_content_units_parse_run','ck_document_content_units_location','ck_encounter_fact_sources_location','ck_encounter_versions_source_kind'}<=names)
            self.assertTrue(all(c['convalidated'] for c in constraints))
            for relation in ('document_content_units','encounter_fact_sources'):
                self.assertFalse(conn.execute('SELECT attnotnull FROM pg_attribute WHERE attrelid=%s::regclass AND attname=\'page_no\'',(relation,)).fetchone()['attnotnull'])
        response=self.upload();self.assertEqual(response.status_code,200,response.text)

    def test_legacy_columns_upgrade_twice_retains_pdf(self):
        version=self.upload().json()['data']['version_id']
        with self.engine.begin() as conn:
            conn.execute(text('ALTER TABLE encounter_versions DROP CONSTRAINT ck_encounter_versions_source_kind'))
            conn.execute(text('ALTER TABLE encounter_versions DROP COLUMN source_kind, DROP COLUMN source_metadata_json'))
            for relation in ('document_content_units','encounter_fact_sources'):
                conn.execute(text(f'ALTER TABLE {relation} DROP CONSTRAINT ck_{relation}_location'))
                conn.execute(text(f'ALTER TABLE {relation} ALTER COLUMN page_no SET NOT NULL'))
            conn.execute(text('ALTER TABLE document_content_units DROP CONSTRAINT fk_content_units_parse_run'))
        self.ensure();self.ensure()
        with self.connection() as conn:
            row=conn.execute('SELECT source_kind,source_metadata_json FROM encounter_versions WHERE version_id=%s',(version,)).fetchone()
            self.assertEqual(row,{'source_kind':'pdf','source_metadata_json':{}})
        self.assertEqual(self.client().get('/api/v1/patient-records/versions/'+version).status_code,200)

    def test_pg_rejects_null_or_illegal_pdf_pages_or_orphan_parse_run(self):
        result=self.upload().json()['data'];run=result['parse_run_id']
        insert="""INSERT INTO document_content_units(parse_run_id,unit_id,page_no,order_index,unit_type,full_text,
            quality_json,usage_restrictions_json,source_json,content_json) VALUES(%s,%s,%s,0,'text','x','{}','[]',%s,'{}')"""
        for parse,page,source in [(run,None,'{}'),(run,0,'{}'),('absent',1,'{}'),(run,1,'{"locator":{"kind":"snapshot_detail"}}')]:
            with self.subTest(page=page,parse=parse),self.connection() as conn:
                with self.assertRaises(psycopg.IntegrityError):conn.execute(insert,(parse,'bad',page,source))
                conn.rollback()
        with self.connection() as conn:
            conn.execute(insert,(run,'pdf-valid',1,'{}'))
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM document_content_units WHERE parse_run_id=%s',(run,)).fetchone()['n'],1)

    def test_snapshot_check_requires_full_locator_and_parse_membership(self):
        run=self.upload().json()['data']['parse_run_id']
        locator={'kind':'snapshot_detail','version_id':'v','parse_run_id':run,'snapshot_sha256':'a'*64,'manifest_sha256':'b'*64,
                 'detail_id':'d','unit_id':'u','field':'data_content','segment_index':0,'start':0,'end':1,'detail_start':0,'detail_end':1}
        insert="""INSERT INTO document_content_units(parse_run_id,unit_id,page_no,order_index,unit_type,full_text,quality_json,usage_restrictions_json,source_json,content_json)
            VALUES(%s,'u',NULL,0,'text','x','{}','[]',%s,'{}')"""
        for missing in locator:
            bad={k:v for k,v in locator.items() if k!=missing}
            with self.subTest(missing=missing),self.connection() as conn:
                with self.assertRaises(psycopg.IntegrityError):conn.execute(insert,(run,json.dumps({'locator':bad})))
                conn.rollback()
        for change in ({'parse_run_id':'other'},{'unit_id':'other'},{'end':3},{'detail_end':0},{'start':-1}):
            with self.connection() as conn:
                with self.assertRaises(psycopg.IntegrityError):conn.execute(insert,(run,json.dumps({'locator':{**locator,**change}})))
                conn.rollback()
        with self.connection() as conn:conn.execute(insert,(run,json.dumps({'locator':locator})))
