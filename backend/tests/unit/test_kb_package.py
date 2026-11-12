from __future__ import annotations
import unittest
import os
from decimal import Decimal
from unittest.mock import patch
from scripts.ops.kb_package import compare_columns, prefix_residues, row_conflict, settings, type_equivalence, strict_json, json_semantically_equal, apply_acl, exact_row_hash
from scripts.active_kb_snapshot import rewrite_path_prefixes


def col(name, kind='text', nullable=True, default=None):
    return {'name':name,'type':kind,'nullable':nullable,'default':default,'generated':''}


class KbPackageTests(unittest.TestCase):
    def test_unused_auth_does_not_generate_key_for_empty_environment(self):
        with patch.dict(os.environ, {'JWT_SECRET':''}), patch('app.core.config.get_settings',return_value='settings'):
            self.assertEqual(settings(),'settings')
            self.assertEqual(os.environ['JWT_SECRET'],'kb-package-tool-unused-auth-placeholder')
        with patch.dict(os.environ, {'JWT_SECRET':'existing'}), patch('app.core.config.get_settings',return_value='settings'):
            settings()
            self.assertEqual(os.environ['JWT_SECRET'],'existing')

    def test_schema_whitelist_requires_every_value_default(self):
        source=[col('folder_id'),col('lifecycle_status')]
        target=[col('folder_id')]
        self.assertEqual(compare_columns('library_folders',source,target,{'lifecycle_status':'active'}),([],['lifecycle_status']))
        self.assertTrue(compare_columns('library_folders',source,target,{'lifecycle_status':'archived'})[0])
        self.assertTrue(compare_columns('files',source,target,{'lifecycle_status':'active'})[0])

    def test_schema_types_and_required_extra_stop(self):
        self.assertEqual(compare_columns('t',[col('id')],[col('id','character varying')],{}),([],[]))
        self.assertTrue(compare_columns('t',[col('id')],[col('id','character varying(80)')],{})[0])
        self.assertTrue(compare_columns('t',[col('id')],[col('id'),col('required',nullable=False)],{})[0])
        self.assertEqual(compare_columns('t',[col('id')],[col('id'),col('optional'),col('defaulted',nullable=False,default="'x'")],{}),([],[]))

    def test_only_narrow_type_equivalences_are_allowed(self):
        self.assertEqual(type_equivalence('text','character varying'),'unbounded_text_alias')
        self.assertEqual(type_equivalence('character varying','text'),'unbounded_text_alias')
        self.assertEqual(type_equivalence('text','jsonb'),'validated_text_to_json')
        self.assertEqual(type_equivalence('text','json'),'validated_text_to_json')
        for a,b in [('text','character varying(10)'),('jsonb','text'),('character varying','jsonb'),('integer','bigint'),('timestamp with time zone','text')]:
            self.assertIsNone(type_equivalence(a,b))

    def test_json_validation_and_semantics_preserve_types_and_precision(self):
        self.assertTrue(json_semantically_equal(strict_json('{"a":1,"b":[1.0]}'),{'b':[Decimal('1')],'a':Decimal('1.0')}))
        self.assertFalse(json_semantically_equal(strict_json('true'),Decimal('1')))
        self.assertFalse(json_semantically_equal(strict_json('"1"'),Decimal('1')))
        self.assertEqual(strict_json('"x"'),'x')
        self.assertEqual(strict_json('123456789012345678901234567890.1'),Decimal('123456789012345678901234567890.1'))
        for value in ['NaN','Infinity','-Infinity','{"a":}','"\\ud800"']:
            with self.assertRaises((ValueError,UnicodeError)):
                strict_json(value)
        self.assertTrue(row_conflict({'v':'null'},{'v':None,'__kbpkg_json_sql_nulls':{'v':True}},('v',)))
        self.assertFalse(row_conflict({'v':'null'},{'v':None,'__kbpkg_json_sql_nulls':{'v':False}},('v',)))
        self.assertTrue(row_conflict({'v':None},{'v':None,'__kbpkg_json_sql_nulls':{'v':False}},('v',)))
        self.assertFalse(row_conflict({'v':'"x"'},{'v':'x','__kbpkg_json_sql_nulls':{'v':False}},('v',)))

    def test_system_acl_changes_only_authorized_fields(self):
        row={'doc_id':'d','kb_tier':'personal','visibility_scope':'user','owner_user_id':'old-owner','department_id':'old-dept','source_channel':'chat_upload','identity_card_json':{'frozen':True},'active_projection_hash':'unchanged','lifecycle_status':'deleted'}
        self.assertEqual(apply_acl('kb_documents',row,'keep'),row)
        changed=apply_acl('kb_documents',row,'system')
        self.assertEqual({k:changed[k] for k in ('kb_tier','visibility_scope','owner_user_id','department_id')},{'kb_tier':'system','visibility_scope':'system','owner_user_id':'system','department_id':None})
        for key in ('doc_id','source_channel','identity_card_json','active_projection_hash','lifecycle_status'):
            self.assertEqual(changed[key],row[key])
        self.assertEqual(apply_acl('retrieval_chunks',row,'system'),row)
        self.assertEqual(row['owner_user_id'],'old-owner')

    def test_exact_receipt_hash_distinguishes_json_types_precision_and_sql_null(self):
        self.assertNotEqual(exact_row_hash('{"v":null}',{'v':True}),exact_row_hash('{"v":null}',{'v':False}))
        self.assertNotEqual(exact_row_hash('{"v":true}',{}),exact_row_hash('{"v":1}',{}))
        self.assertNotEqual(exact_row_hash('{"v":1}',{}),exact_row_hash('{"v":"1"}',{}))
        self.assertNotEqual(exact_row_hash('{"v":12345678901234567890.1}',{}),exact_row_hash('{"v":12345678901234567890.2}',{}))

    def test_nested_paths_longest_prefix_and_residue(self):
        value={'a':'/source/ir/doc/a.json','b':'{"file":"/source/uploads/a.pdf"}', 'c':['/source2/x']}
        result=rewrite_path_prefixes(value,{'/source':'/target/storage','/source/ir':'/target/artifacts'})
        self.assertEqual(result['a'],'/target/artifacts/doc/a.json')
        self.assertIn('/target/storage/uploads/a.pdf',result['b'])
        self.assertEqual(result['c'],['/source2/x'])
        self.assertEqual(prefix_residues(result,['/source/']),[])
        self.assertEqual(prefix_residues(value,['/source/']),['/source/'])

    def test_conflict_compares_content_preserving_json_types(self):
        expected={'id':'x','json':{'n':1},'empty':None}
        self.assertFalse(row_conflict(expected,{**expected,'new_optional':None}))
        self.assertTrue(row_conflict(expected,{'id':'x','json':{'n':'1'},'empty':None}))
        self.assertTrue(row_conflict(expected,{'id':'x','json':{},'empty':None}))


if __name__=='__main__':
    unittest.main()
