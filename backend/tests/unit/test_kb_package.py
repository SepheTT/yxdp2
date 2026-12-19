from __future__ import annotations
from contextlib import nullcontext
import base64
import hashlib
import unittest
import os
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from scripts.ops import kb_package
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


class KbPackageUpdateTests(unittest.TestCase):
    def setUp(self):
        self.old = {
            'doc_id': 'd', 'doc_title': 'Guide A', 'doc_type': 'guide', 'source_file_id': 'f',
            'file_sha256': 'sha', 'parse_run_id': 'old-run', 'projection_id': 'old-index',
            'projection_hash': 'old-hash', 'ready': True, 'governance_sha256': 'target-policy',
        }
        self.new = {**self.old, 'parse_run_id': 'new-run', 'projection_id': 'new-index', 'projection_hash': 'new-hash'}
        self.conn = Mock()

    def child_receipt(self, *, name='child', **fields):
        return {'format': kb_package.FORMAT, 'target_fingerprint': 'target', 'manifest_sha256': 'package',
                'roots': {}, 'rows': {}, 'points': {'path': name+'.points', 'count': 0}, 'files': [],
                'directories': [], **fields}

    def parent_receipt(self, documents):
        return {'format': kb_package.UPDATE_FORMAT, 'target_fingerprint': 'target',
                'manifest_sha256': 'package', 'allow_update': True, 'documents': documents}

    def classify(self, current, expected, candidates=('d',), allow_update=True):
        self.conn.execute.side_effect = ([{'doc_id': doc_id} for doc_id in candidates], [])
        with patch.object(kb_package, 'document_baseline', return_value=current):
            return kb_package.classify_document(self.conn, self.new, expected, allow_update=allow_update)

    def test_requires_explicit_update_for_exact_target_baseline(self):
        self.assertEqual(self.classify(self.old, self.old), ('update', self.old))
        with self.assertRaisesRegex(kb_package.Stop, 'existing_document_requires_explicit_update'):
            self.classify(self.old, self.old, allow_update=False)
        self.assertEqual(self.classify(None, None, candidates=()), ('add', None))

    def test_other_id_with_same_sha_stops_even_if_expected_id_also_exists(self):
        for candidates in [('other',), ('other', 'd')]:
            with self.assertRaisesRegex(kb_package.Stop, 'other_document_same_source_sha'):
                self.classify(self.old, self.old, candidates=candidates)

    def test_baseline_includes_projection_and_governance(self):
        for field in ('projection_id', 'governance_sha256'):
            with self.assertRaisesRegex(kb_package.Stop, 'target_baseline_mismatch'):
                self.classify({**self.old, field: 'target-drift'}, self.old)

    def test_normalized_same_name_for_missing_id_stops(self):
        self.conn.execute.side_effect = ([], [
            {'doc_title': 'ＧＵＩＤＥ　a', 'doc_type': 'guide', 'document_family_key': None},
        ])
        with patch.object(kb_package, 'document_baseline', return_value=None):
            with self.assertRaisesRegex(kb_package.Stop, 'same_name_or_family_requires_review'):
                kb_package.classify_document(self.conn, self.new, None, allow_update=True)

    def test_update_does_not_import_source_governance(self):
        source_policy = {'visibility_scope': 'system', 'owner_user_id': 'source-owner',
                         'department_id': 'source-department'}
        for table in ('kb_documents', 'files', 'documents', 'library_folders', 'kb_document_identity_events'):
            self.assertEqual(kb_package.comparable_row(table, source_policy, preserving_target=True), {})
        self.assertTrue({'skill_kb_bindings', 'content_managed_assets'}.isdisjoint(kb_package.TABLES))
        self.assertTrue(set(source_policy).isdisjoint(kb_package.ACTIVE_FIELDS))
        self.assertEqual(kb_package.comparable_row('files', source_policy), source_policy)

    def test_missing_documents_require_resolved_target_acl(self):
        check = kb_package.check_new_document_acl
        package = Path('/irrelevant')
        for table, row, reason in (
            ('kb_documents', {'kb_tier': 'personal', 'owner_user_id': None}, 'target_owner_missing'),
            ('kb_documents', {'kb_tier': 'department', 'department_id': 'missing'}, 'target_department_missing'),
            ('files', {'visibility_scope': 'user', 'owner_user_id': 'missing'}, 'target_owner_missing'),
        ):
            self.conn.execute.return_value.fetchone.return_value = None
            with self.subTest(row=row), patch.object(
                kb_package, 'load_table_rows', side_effect=lambda _package, name, _manifest: iter([row] if name == table else []),
            ):
                with self.assertRaisesRegex(kb_package.Stop, reason):
                    check(self.conn, package, {})
        with patch.object(kb_package, 'load_table_rows', return_value=iter([{'visibility_scope': 'system'}])):
            check(self.conn, package, {})

    def test_import_new_v2_document_rechecks_acl_with_member_manifest(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            doc_id = self.new['doc_id']
            self.write_package_member(root, doc_id, department='target-department')
            member = root/'documents'/kb_package.digest(doc_id)
            manifest = kb_package.load(member/'manifest.json')
            receipt = root/'receipt.json'
            intent = {'action': 'add', 'source': manifest['source_baseline']}
            self.conn.execute.return_value.fetchone.return_value = {'id': '42'}
            preflight = Mock(return_value={'verdict': 'OK', **{
                field: {table: {} for table in kb_package.TABLES}
                for field in ('omitted_columns', 'json_conversions')
            }})
            with patch.multiple(
                kb_package, connection=Mock(return_value=nullcontext(self.conn)),
                roots=Mock(return_value={'ir': str(root/'target-ir')}),
                target_fingerprint=Mock(return_value='target'), preflight=preflight,
                classify_document=Mock(return_value=('add', None)), write_and_verify_points=Mock(),
                stage=Mock(), actual_rows=Mock(return_value={}), verify_artifacts=Mock(), record_written_rows=Mock(),
            ):
                result = kb_package._import_package_body(member, receipt, intent=intent)

            preflight.assert_called_once_with(member, preserving_target=False, validated_manifest=manifest)
            self.conn.execute.assert_any_call(
                'SELECT 1 FROM departments WHERE department_id=%s AND is_active IS TRUE', ('target-department',),
            )
            self.conn.commit.assert_called_once_with()
            self.assertEqual(result['verdict'], 'OK')
            self.assertTrue(kb_package.load(receipt)['complete'])

    def test_target_only_supplement_stops(self):
        self.conn.execute.side_effect = ([], [], [{'event_id': 'target-only'}])
        manifest = {'tables': {
            'document_structure_repairs': {'pk': ['repair_id']},
            'text_supplement_drafts': {'pk': ['draft_id', 'revision']},
            'text_supplement_events': {'pk': ['event_id']},
        }}
        with patch.object(kb_package, 'load_table_rows', return_value=iter(())):
            with self.assertRaisesRegex(kb_package.Stop, 'target_only_repair:text_supplement_events'):
                kb_package.check_repair_ledgers(self.conn, Path('/irrelevant'), manifest, 'd')

    def test_target_only_failed_repair_does_not_stop_but_active_ancestor_does(self):
        import sqlite3

        # Execute the scope query against a deterministic active/base chain and
        # a failed off-chain attempt. No knowledge database is involved.
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE document_structure_repairs
                (repair_id text, source_document_id text, base_parse_run_id text);
            CREATE TABLE document_parse_runs (parse_run_id text, structure_repair_id text);
            CREATE TABLE kb_documents (doc_id text, active_parse_run_id text);
            INSERT INTO kb_documents VALUES ('d', 'active');
            INSERT INTO document_parse_runs VALUES
                ('active','current'), ('base','ancestor'), ('root',NULL), ('failed','unapplied');
            INSERT INTO document_structure_repairs VALUES
                ('current','d','base'), ('ancestor','d','root'), ('unapplied','d','root');
        """)
        self.conn.execute.side_effect = (
            lambda query, args: db.execute(query.as_string().replace('%s', '?'), args)
        )
        package = Path('/irrelevant')
        manifest = {'tables': {'document_structure_repairs': {'pk': ['repair_id']}}}
        with patch.dict(kb_package.REPAIR_LEDGERS, {'document_structure_repairs': 'source_document_id'}, clear=True):
            for keys in (('current', 'ancestor'), ('current',)):
                with patch.object(kb_package, 'load_table_rows',
                                  return_value=iter({'repair_id': key} for key in keys)):
                    if len(keys) == 2:
                        kb_package.check_repair_ledgers(self.conn, package, manifest, 'd')
                    else:
                        with self.assertRaisesRegex(kb_package.Stop, 'target_only_repair:document_structure_repairs'):
                            kb_package.check_repair_ledgers(self.conn, package, manifest, 'd')

    def test_same_host_parse_row_compares_using_exported_runtime_nulls(self):
        table = 'document_parse_runs'
        live = {'parse_run_id': 'r', 'origin_ingest_request_id': 'request',
                'distillation_run_id': 'distillation', 'document_id': 'operational-document',
                'document_ir_hash': 'hash'}
        exported = kb_package.normalize(table, dict(live))
        for preserving_target in (False, True):
            comparison = kb_package.comparable_row(table, exported, preserving_target=preserving_target)
            self.assertFalse(kb_package.row_conflict(comparison, live))
            self.assertTrue(kb_package.row_conflict(comparison, {**live, 'document_ir_hash': 'changed'}))

    def test_member_missing_active_repair_or_base_is_rejected(self):
        for defect in ('missing_active_repair', 'missing_active_repair_base'):
            with self.subTest(defect=defect), TemporaryDirectory() as directory:
                package = Path(directory)
                self.write_package_member(package, 'd', defect)
                with self.assertRaisesRegex(kb_package.Stop, 'structure_repair_.*dependency_missing'):
                    kb_package.validate_package(package / 'documents' / kb_package.digest('d'))

    def test_member_rejects_active_repair_pointing_to_wrong_base_in_same_document(self):
        with TemporaryDirectory() as directory:
            for defect in ('matching_active_repair_base', 'wrong_active_repair_base'):
                with self.subTest(defect=defect):
                    package = Path(directory) / defect
                    member = package / 'documents' / kb_package.digest('d')
                    self.write_package_member(package, 'd', defect)
                    if defect == 'matching_active_repair_base':
                        kb_package.validate_package(member)
                    else:
                        with self.assertRaisesRegex(kb_package.Stop, 'structure_repair_base_dependency_hash_mismatch'):
                            kb_package.validate_package(member)

    def test_vector_failure_logs_only_points_owned_by_attempt(self):
        with TemporaryDirectory() as directory:
            package = Path(directory)
            existing = {'id': 1, 'payload': {}, 'vector': [1.0]}
            point = {'id': 2, 'payload': {}, 'vector': [1.0]}
            kb_package.append_log(package/'points.jsonl', [existing, point])
            receipt_path = package/'receipt.json'
            receipt = {'points': {'path': 'owned.jsonl', 'count': 0}}
            with patch.object(kb_package, 'collection_suffix', return_value='/collection'), patch.object(
                kb_package, 'qdrant', side_effect=[[existing], kb_package.Stop('injected_vector_failure')],
            ):
                with self.assertRaisesRegex(kb_package.Stop, 'injected_vector_failure'):
                    kb_package.write_and_verify_points(package, receipt_path, receipt, read_back=True)
            self.assertEqual(list(kb_package.rows(package/'owned.jsonl')), [{'id': 2, 'hash': kb_package.digest(point)}])

    def test_same_pair_readback_is_idempotent_only_for_same_file_and_hash(self):
        self.assertEqual(self.classify(self.new, self.old), ('already_active', self.new))
        self.assertTrue(kb_package.same_pair(self.new, self.new))
        self.assertFalse(kb_package.same_pair({**self.new, 'projection_hash': 'different'}, self.new))

    def test_rollback_blocks_later_active_pair(self):
        with TemporaryDirectory() as directory:
            receipt_path = Path(directory)/'receipt.json'
            kb_package.dump(receipt_path, self.child_receipt(db_ready=True, db_committed=True, intent={
                'action': 'update', 'source': self.new, 'old': self.old,
                'old_document': dict.fromkeys(kb_package.SWITCH_DOCUMENT_FIELDS),
            }))
            self.conn.__enter__ = Mock(return_value=self.conn)
            self.conn.__exit__ = Mock(return_value=False)
            with patch.object(kb_package, 'target_fingerprint', return_value='target'), patch.object(
                kb_package, 'roots', return_value={},
            ), patch.object(kb_package, 'connection', return_value=self.conn), patch.object(
                kb_package, 'document_baseline', return_value={**self.new, 'projection_id': 'later'},
            ), patch.object(kb_package, 'switch_package_pair') as switch:
                with self.assertRaisesRegex(kb_package.Stop, 'rollback_current_projection_changed'):
                    kb_package.rollback_v2_member(receipt_path, execute=True)
                switch.assert_not_called()
                self.conn.commit.assert_not_called()

    def test_stale_failed_receipt_cannot_delete_later_adopted_vector_and_file(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root/'projection.json'
            path.write_bytes(b'reused projection')
            stat = path.stat()
            point = {'id': 23, 'payload': {'source_scope': 'kb', 'chunk_id': 'x', 'projection_id': 'new-index'},
                     'vector': [0.5]}
            live_points = {point['id']: point}
            kb_package.append_log(root/'points.jsonl', [{'id': point['id'], 'hash': kb_package.digest(point)}])
            failed, child = root/'failed.json', root/'child.json'
            kb_package.dump(failed, self.parent_receipt({'d': {'child': child.name}}))
            kb_package.dump(child, self.child_receipt(
                db_ready=False, points={'path': 'points.jsonl', 'count': 1},
                files=[{'path': str(path), 'sha256': kb_package._sha256(path),
                        'inode': stat.st_ino, 'device': stat.st_dev}],
                intent={'action': 'update', 'old': self.old, 'source': self.new},
            ))

            def qdrant(method, endpoint, body):
                if endpoint.endswith('/points'):
                    return [live_points[i] for i in body['ids'] if i in live_points]
                for point_id in body['points']:
                    live_points.pop(point_id, None)

            with patch.object(kb_package, 'target_operation_lock', side_effect=nullcontext) as lock, patch.object(
                kb_package, 'target_fingerprint', return_value='target',
            ), patch.object(kb_package, 'roots', return_value={}), patch.object(
                kb_package, 'connection', side_effect=lambda **_: nullcontext(self.conn),
            ), patch.object(kb_package, 'document_baseline', return_value=self.new), patch.object(
                kb_package, 'collection_suffix', return_value='/collection',
            ), patch.object(kb_package, 'qdrant', side_effect=qdrant):
                answer = kb_package.rollback(failed, execute=True)
                lock.assert_called_once_with()
                self.assertEqual(answer['documents']['d']['reasons'], ['rollback_uncommitted_target_changed'])
                self.assertEqual(kb_package.qdrant('POST', '/collection/points', {'ids': [23]}), [point])
                self.assertEqual(path.read_bytes(), b'reused projection')

    def test_aborted_transaction_with_db_ready_is_not_a_committed_receipt(self):
        self.conn.execute.return_value.fetchone.return_value = {'status': 'aborted'}
        self.assertIs(kb_package.member_commit_status(self.conn, {'db_ready': True, 'transaction_id': '705'}), False)
        self.conn.execute.return_value.fetchone.return_value = {'status': 'committed'}
        self.assertIs(kb_package.member_commit_status(self.conn, {'db_ready': True, 'transaction_id': '706'}), True)

    def test_retained_generation_reference_protects_sibling_files(self):
        with TemporaryDirectory() as directory:
            generation = Path(directory).resolve()
            projection = generation/'projection.json'
            projection.touch()
            sibling = generation/'manifest.json'
            sibling.touch()
            self.conn.execute.side_effect = ([], [{'path': str(projection), 'siblings': True}])
            with self.assertRaisesRegex(kb_package.Stop, 'rollback_uncommitted_file_referenced'):
                kb_package.check_uncommitted_file_references(self.conn, {sibling})

    def supplement_ir(self):
        from app.services.text_supplement_contract import MANIFEST_KEY

        operation = {'operation_id': 'draft:1', 'operation_kind': 'insert', 'page_no': 2, 'anchor': None,
                     'inverse': {'mode': 'segments', 'expected_text': '补录文本', 'restore_segments': []}}
        block = {'block_id': 'b', 'text_supplement_segments': [
            {'operation_id': 'draft:1', 'text': '补录文本'},
        ]}
        return {'blocks': [block], MANIFEST_KEY: [operation]}

    def test_same_supplement_history_cannot_hide_loss_of_effective_text(self):
        target = self.supplement_ir()
        source = {**target, 'blocks': []}  # Same manifest and ledgers, different effective IR.
        with self.assertRaisesRegex(kb_package.Stop, 'target_effective_supplement_missing_from_package'):
            kb_package.check_supplement_preservation(
                kb_package.supplement_snapshot(target), kb_package.supplement_snapshot(source),
            )

    def test_inherited_effective_supplement_keeps_text_anchor_and_inverse(self):
        target = self.supplement_ir()
        source = {**target, 'blocks': [*target['blocks'], {'block_id': 'other-page', 'text': '页修正文'}]}
        original = kb_package.supplement_snapshot(target)
        inherited = kb_package.supplement_snapshot(source)
        self.assertEqual(original, inherited)
        kb_package.check_supplement_preservation(original, inherited)
        dependent = self.supplement_ir()
        from app.services.text_supplement_contract import MANIFEST_KEY
        dependent['blocks'].append({'block_id': 'second', 'text_supplement_segments': [
            {'operation_id': 'draft:2', 'text': '新补录'},
        ]})
        dependent[MANIFEST_KEY].append({
            'operation_id': 'draft:2', 'operation_kind': 'insert', 'anchor': {'anchor_unit_id': 'b'},
            'inverse': {'mode': 'segments', 'expected_text': '新补录', 'restore_segments': []},
        })
        with self.assertRaisesRegex(kb_package.Stop, 'target_effective_supplement_changed_in_package'):
            kb_package.check_supplement_preservation(original, kb_package.supplement_snapshot(dependent))

    def test_packaged_effective_supplement_requires_confirmed_draft_and_matching_image(self):
        from app.services.text_supplement_contract import MANIFEST_KEY

        package = Path('/irrelevant')
        ir = self.supplement_ir()
        image_bytes = b'fixed page image'
        image_sha = hashlib.sha256(image_bytes).hexdigest()
        confirmation = {'render_id': 'image', 'page_image_sha256': image_sha}
        ir[MANIFEST_KEY][0].update(draft_id='draft', revision=1, payload_hash='hash',
                                   confirmation_receipt=confirmation)
        image = {'doc_id': 'd', 'render_id': 'image', 'file_sha256': 'sha', 'page_no': 2,
                 'metadata_json': kb_package.canonical({'sha256': image_sha}),
                 'png_base64': base64.b64encode(image_bytes).decode()}
        tables = {
            'text_supplement_events': [{'doc_id': 'd', 'event_kind': 'confirm', 'subject_id': 'draft',
                                        'payload_json': kb_package.canonical(confirmation)}],
            'text_supplement_drafts': [{'doc_id': 'd', 'draft_id': 'draft', 'revision': 1, 'payload_hash': 'hash'}],
            'text_supplement_page_images': [image],
        }
        manifest = {'scopes': [{'doc_id': 'd', 'parse_run_id': 'new-run', 'projection_id': 'new-index'}],
                    'retained_scopes': [], 'source_baseline': {'file_sha256': 'sha'}}
        with patch.object(kb_package, 'load_member_ir', return_value=ir), patch.object(
            kb_package, 'load_table_rows', side_effect=lambda package, table, manifest: iter(tables[table]),
        ):
            self.assertEqual(kb_package.check_member_supplements(package, manifest), kb_package.supplement_snapshot(ir))
            image['png_base64'] = base64.b64encode(b'changed').decode()
            with self.assertRaisesRegex(kb_package.Stop, 'effective_supplement_dependency_missing_or_changed'):
                kb_package.check_member_supplements(package, manifest)

    def check_target_original_fixture(self, contents):
        from app.core.storage import LocalStorageBackend

        with TemporaryDirectory() as directory:
            root = Path(directory)
            actual = root/'receiver.pdf'
            if contents is not None:
                actual.write_bytes(contents)
            packaged = root/'source-layout.pdf'
            packaged.write_bytes(b'original')
            expected = kb_package._sha256(packaged)
            self.conn.execute.return_value.fetchone.return_value = {
                'file_id': 'f', 'file_sha256': expected, 'storage_key': actual.name, 'stored_path': str(packaged),
            }
            with patch('app.core.storage.get_storage', return_value=LocalStorageBackend(root)), patch(
                'app.core.storage.get_settings', return_value=Mock(file_resolver_mode='strict'),
            ):
                return kb_package.target_original(self.conn, {**self.old, 'file_sha256': expected})

    def test_uses_target_storage_key_instead_of_packaged_original_path(self):
        self.assertEqual(len(self.check_target_original_fixture(b'original')), 64)

    def test_missing_target_original_stops_even_if_packaged_path_exists(self):
        with self.assertRaisesRegex(kb_package.Stop, 'target_original_missing'):
            self.check_target_original_fixture(None)

    def test_mismatched_actual_target_original_stops(self):
        with self.assertRaisesRegex(kb_package.Stop, 'target_original_sha_mismatch'):
            self.check_target_original_fixture(b'replaced')

    def test_middle_member_errors_are_isolated_in_preflight_import_verify_and_rollback(self):
        from app.services.canonical_ingest_service import CanonicalIngestError
        from app.services.document_ir_repository_service import DocumentIrRepositoryError
        from app.services.document_retrieval_projection_repository_service import RetrievalProjectionRepositoryError

        def assert_isolated(result, code):
            self.assertEqual(result['verdict'], 'STOP')
            self.assertEqual([row['verdict'] for row in result['documents'].values()], ['OK', 'STOP', 'OK'])
            self.assertEqual(result['documents']['b']['reasons'], [code])

        with TemporaryDirectory() as directory:
            package = Path(directory)
            receipt = package/'receipt.json'
            kb_package.dump(package/'manifest.json', {'format': kb_package.UPDATE_FORMAT})
            members = [(doc_id, {}, package/doc_id, False, False) for doc_id in 'abc']
            for verify, error, code in (
                (False, DocumentIrRepositoryError('/private/ir'), 'document_ir_artifact_invalid'),
                (True, RetrievalProjectionRepositoryError('/private/projection'), 'document_projection_artifact_invalid'),
            ):
                with self.subTest(verify=verify), patch.object(kb_package, 'v2_members', return_value=members), patch.object(
                    kb_package, 'check_member', side_effect=[{'action': 'update'}, error, {'action': 'update'}],
                ):
                    assert_isolated(kb_package.check_v2(package, None, verify=verify), code)

            def install(member, child, *, intent):
                kb_package.dump(child, {})
                if member.name == 'b':
                    raise CanonicalIngestError('verified', 'three_way_mismatch', '/private/vector')
                return {'verdict': 'OK'}

            with patch.object(kb_package, 'target_fingerprint', return_value='target'), patch.object(
                kb_package, 'v2_members', return_value=members,
            ), patch.object(kb_package, 'check_member', return_value={'action': 'update'}), patch.object(
                kb_package, '_import_package_body', side_effect=install,
            ):
                assert_isolated(kb_package.import_v2(package, receipt, allow_update=True), 'three_way_mismatch')
                assert_isolated({'verdict': 'STOP', 'documents': kb_package.load(receipt)['documents']},
                                'three_way_mismatch')
                with patch.object(kb_package, 'rollback_v2_member', side_effect=[
                    {'verdict': 'OK'}, CanonicalIngestError('activated', 'rollback_target_unavailable', 'sensitive'),
                    {'verdict': 'OK'},
                ]) as rollback:
                    assert_isolated(kb_package.rollback_v2(receipt, execute=True), 'rollback_target_unavailable')
                    self.assertEqual(rollback.call_count, 3)

    def write_package_member(self, package, doc_id, defect=None, *, title=None, family=None, department=None):
        from app.services.document_distillation_scope import canonical_hash
        from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3
        from app.services.document_structure_annotation_service import build_document_structure_annotation

        member = package/'documents'/kb_package.digest(doc_id)
        scope = {'doc_id': doc_id, 'parse_run_id': doc_id+'-run', 'projection_id': doc_id+'-projection'}
        ir = {'schema_version': 'document_ir/v3', 'parse_run_id': scope['parse_run_id'],
              'ir_hash': doc_id+'-ir-hash', 'blocks': [
                  {'block_id': 'body', 'block_kind': 'paragraph', 'role_hint': 'body', 'text': '示例正文。',
                   'page_no': 1, 'page_order_index': 1, 'order_index': 1},
              ]}
        annotation = build_document_structure_annotation(
            ir, source_document_id=doc_id, parse_run_id=scope['parse_run_id'], annotation_id=doc_id+'-annotation',
        )
        embedding = {'model': 'test', 'revision': 'one', 'dimension': 1}
        projection = build_document_retrieval_projection_v3(
            ir, annotation, source_document_id=doc_id, parse_run_id=scope['parse_run_id'],
            projection_id=scope['projection_id'], embedding_identity=embedding,
        )
        chunks = projection['chunks']
        self.assertTrue(chunks)
        source = {**scope, 'ready': True, 'file_sha256': doc_id+'-sha', 'source_file_id': doc_id+'-file',
                  'projection_hash': projection['projection_hash'], 'document_ir_hash': ir['ir_hash']}
        files = []

        def write_blob(name, value):
            blob = member/'blobs'/kb_package.digest(value)
            kb_package.dump(blob, value)
            sha = kb_package._sha256(blob)
            blob.rename(blob.with_name(sha))
            source_path = '/private/generation/'+name
            files.append({'source': source_path, 'root': 'ir', 'relative': name,
                          'sha256': sha, 'bytes': blob.with_name(sha).stat().st_size})
            return source_path

        if defect == 'ir_array':
            ir = []
        elif defect == 'ir_missing_key':
            del ir['blocks']
        elif defect == 'ir_invalid_block':
            ir['blocks'] = [{'block_id': 'b', 'text_supplement_segments': {}}]
        ir_path = write_blob('document_ir.json', ir)
        ir_hashes = {'document_ir.json': canonical_hash(ir)}
        write_blob('source_manifest.json', {
            'schema_version': 'source', 'source_document_id': doc_id, 'parse_run_id': scope['parse_run_id'],
            'document_ir_hash': source['document_ir_hash'], 'projection_write_token': 'token',
            'artifact_hashes': [] if defect == 'source_manifest_hashes' else ir_hashes,
        })
        paths = {'generation_dir': '/private/generation', 'files': {'document_ir.json': ir_path}, 'hashes': ir_hashes}
        if defect == 'paths_array':
            paths['files'] = []
        if defect == 'projection_policy':
            projection['chunk_policy'] = []
        if defect == 'projection_source_ref':
            projection['chunks'][0]['source_ref']['source_boundary_receipt'] = []
        if defect == 'annotation_units':
            annotation['unit_annotations'] = {}
        for kind, artifact, fields in (
            ('retrieval_projection', projection, kb_package.PROJECTION_IDENTITY_FIELDS),
            ('structure_annotation', annotation, kb_package.ANNOTATION_IDENTITY_FIELDS),
        ):
            filename = kind+'.json'
            write_blob(filename, artifact)
            write_blob(kind+'_manifest.json', {
                **{key: artifact[key] for key in fields},
                'schema_version': kind,
                'artifact_hashes': [] if defect == kind+'_hashes' else {filename: canonical_hash(artifact)},
            })
        records = {
            'kb_documents': [{'doc_id': doc_id, 'doc_title': [] if defect == 'document_title' else title or doc_id,
                              'doc_type': 'guide', 'source_file_id': source['source_file_id'],
                              'document_family_key': family, 'active_projection_hash': source['projection_hash']}],
            'files': [{'file_id': source['source_file_id'], 'file_sha256': source['file_sha256']}],
            'document_parse_runs': [{'parse_run_id': scope['parse_run_id'], 'source_document_id': doc_id,
                                     'document_ir_hash': source['document_ir_hash'],
                                     'artifact_paths_json': kb_package.canonical(paths)}],
            'document_retrieval_projections': [{'artifact_path': '/private/generation/retrieval_projection.json'}],
            'document_structure_annotations': [{'artifact_path': '/private/generation/structure_annotation.json'}],
            'retrieval_chunks': [
                {'chunk_id': chunk['chunk_id'], 'doc_id': doc_id, 'run_id': scope['parse_run_id'],
                 'projection_id': scope['projection_id'], 'source_scope': 'kb'} for chunk in chunks
            ],
        }
        if department:
            records['kb_documents'][0].update(kb_tier='department', department_id=department)
            records['files'][0]['visibility_scope'] = 'system'
        if defect == 'supplement_payload_pair':
            records['text_supplement_events'] = [{
                'doc_id': doc_id, 'event_kind': 'rollback', 'subject_id': 'draft',
                'payload_json': kb_package.canonical({'from_pair': [], 'to_pair': scope}),
            }]
        if defect == 'ocr_hits':
            records['document_parse_runs'][0]['ocr_quality_json'] = {'hits': {}}
        if defect == 'missing_active_repair':
            records['document_parse_runs'][0]['structure_repair_id'] = 'absent'
        if defect in ('missing_active_repair_base', 'matching_active_repair_base', 'wrong_active_repair_base'):
            records['document_parse_runs'][0]['structure_repair_id'] = 'repair'
            base_run_id = doc_id + '-base-run'
            base_hash = doc_id + '-base-ir-hash'
            records['document_structure_repairs'] = [{
                'source_document_id': doc_id, 'repair_id': 'repair', 'base_parse_run_id': base_run_id,
                'base_document_ir_hash': base_hash,
                'repair_kind': 'table', 'source_blocks_json': '[]', 'source_span_receipts_json': '[]',
                'repair_payload_json': '{"matrix":[],"caption":[],"footnote":[]}',
            }]
            if defect != 'missing_active_repair_base':
                actual_hash = base_hash if defect == 'matching_active_repair_base' else doc_id + '-wrong-ir-hash'
                base_ir = {**ir, 'parse_run_id': base_run_id, 'ir_hash': actual_hash}
                base_path = write_blob('base/document_ir.json', base_ir)
                base_hashes = {'document_ir.json': canonical_hash(base_ir)}
                write_blob('base/source_manifest.json', {
                    'schema_version': 'source', 'source_document_id': doc_id, 'parse_run_id': base_run_id,
                    'document_ir_hash': actual_hash, 'projection_write_token': 'token',
                    'artifact_hashes': base_hashes,
                })
                records['document_parse_runs'].append({
                    'parse_run_id': base_run_id, 'source_document_id': doc_id, 'document_ir_hash': actual_hash,
                    'artifact_paths_json': kb_package.canonical({'generation_dir': str(Path(base_path).parent),
                        'files': {'document_ir.json': base_path}, 'hashes': base_hashes}),
                })
        if defect == 'supplement_image_metadata':
            records['text_supplement_page_images'] = [{
                'doc_id': doc_id, 'render_id': 'image', 'file_sha256': 'sha', 'page_no': 1,
                'png_base64': '', 'metadata_json': '{"sha256":[]}',
            }]
        if defect == 'supplement_draft_revision':
            records['text_supplement_drafts'] = [
                {'doc_id': doc_id, 'draft_id': 'draft', 'revision': [], 'payload_hash': 'hash'},
            ]
        if defect == 'supplement_draft_payload':
            records['text_supplement_drafts'] = [{
                'draft_id': 'draft', 'doc_id': doc_id, 'revision': 1, 'payload_hash': 'hash',
                'payload_json': '{"base":{},"page_no":1,"operation_kind":"restore_heading","ranges":{}}',
            }]
        if defect == 'repair_row_key':
            records['document_structure_repairs'] = [{'source_document_id': doc_id, 'repair_id': []}]
        if defect == 'repair_payload':
            records['document_structure_repairs'] = [{
                'repair_id': 'repair', 'source_document_id': doc_id, 'repair_kind': 'text_supplement',
                'source_blocks_json': '[]', 'source_span_receipts_json': '[]',
                'repair_payload_json': kb_package.canonical({'expected_active_pair': scope, 'operations': {}}),
            }]
        tables = {}
        for table in kb_package.TABLES:
            path = member/'tables'/(table+'.jsonl')
            path.parent.mkdir(exist_ok=True)
            data = records.get(table, [])
            path.write_text(''.join(kb_package.canonical(row)+'\n' for row in data), encoding='ascii')
            key = next(iter(data[0]), 'unused') if data else 'unused'
            tables[table] = {'count': len(data), 'sha256': kb_package._sha256(path), 'pk': [key],
                             'columns': [{'name': key, 'type': 'text', 'generated': ''}], 'defaults': {}}
        if defect == 'manifest_columns':
            tables['kb_documents']['columns'] = {}
        if defect == 'manifest_pk':
            tables['document_structure_repairs']['pk'] = [[]]
        points = member/'points.jsonl'
        point_entries = [{
            'id': int(kb_package.hashlib.sha1(chunk['chunk_id'].encode()).hexdigest()[:15], 16), 'vector': [1.0],
            'payload': {'chunk_id': chunk['chunk_id'], 'doc_id': [] if defect == 'point_payload' else doc_id,
                        'run_id': scope['parse_run_id'], 'projection_id': scope['projection_id'], 'source_scope': 'kb'},
        } for chunk in chunks]
        kb_package.append_log(points, point_entries)
        vectors = {'size': 1, 'distance': 'Cosine'}
        contract = {'embedding_identity': embedding, 'dense_vectors': vectors, 'payload_indexes': {},
                    'sparse_vectors': {}, 'projection_schema_version': projection['schema_version'],
                    'lexical_analyzer_version': projection['lexical_analyzer_version'],
                    'tokenizer_version': 'unicode_tokenizer/v1'}
        if isinstance(projection['chunk_policy'], dict):
            contract['tokenizer_version'] = projection['chunk_policy']['tokenizer_version']
        if defect == 'index_embedding':
            contract = {**contract, 'embedding_identity': []}
        manifest = {'format': kb_package.MEMBER_FORMAT, 'complete': True, 'tables': tables, 'files': files,
                    'index_contract': contract, 'retained_scopes': [], 'scopes': [scope],
                    'source_baseline': source, 'source_roots': {},
                    'qdrant': {'vectors': vectors, 'count': len(point_entries), 'sha256': kb_package._sha256(points)}}
        if defect == 'manifest_acl_tables':
            manifest['acl_policy'] = {'tables': []}
        kb_package.dump(member/'manifest.json', ['private'] if defect == 'manifest_array' else manifest)
        return {'manifest_sha256': kb_package._sha256(member/'manifest.json'),
                'source_sha256': source['file_sha256'],
                'expected_target': {'doc_id': doc_id, 'ready': []} if defect == 'manifest_entry_target' else None}

    def test_malformed_member_json_does_not_interrupt_three_document_package(self):
        def install(member, child, *, intent):
            kb_package.dump(child, self.child_receipt(db_committed=True, intent={
                **intent, 'old_document': dict.fromkeys(kb_package.SWITCH_DOCUMENT_FIELDS),
            }))
            return {'verdict': 'OK'}

        def assert_isolated(result, reason):
            self.assertEqual(result['verdict'], 'STOP')
            self.assertEqual([(doc_id, state['verdict']) for doc_id, state in result['documents'].items()],
                             [('a', 'OK'), ('b', 'STOP'), ('c', 'OK')], result)
            self.assertEqual(result['documents']['b']['reasons'], [reason])

        for defect, reason in (
            ('ir_array', 'member_ir_structure_invalid'),
            ('ir_missing_key', 'member_ir_structure_invalid'),
            ('ir_invalid_block', 'member_ir_structure_invalid'),
            ('paths_array', 'package_ir_artifact_paths_invalid'),
            ('projection_policy', 'document_projection_artifact_invalid'),
            ('projection_source_ref', 'document_projection_artifact_invalid'),
            ('retrieval_projection_hashes', 'document_projection_manifest_structure_invalid'),
            ('structure_annotation_hashes', 'document_annotation_manifest_structure_invalid'),
            ('annotation_units', 'document_annotation_artifact_invalid'),
            ('source_manifest_hashes', 'document_ir_manifest_structure_invalid'),
            ('supplement_payload_pair', 'member_supplement_payload_invalid'),
            ('ocr_hits', 'package_table_row_structure_invalid:document_parse_runs'),
            ('supplement_image_metadata', 'member_supplement_image_metadata_invalid'),
            ('supplement_draft_revision', 'package_table_row_structure_invalid:text_supplement_drafts'),
            ('supplement_draft_payload', 'member_supplement_draft_payload_invalid'),
            ('repair_row_key', 'package_table_row_structure_invalid:document_structure_repairs'),
            ('repair_payload', 'member_structure_repair_payload_invalid'),
            ('document_title', 'package_table_row_structure_invalid:kb_documents'),
            ('point_payload', 'package_point_membership_invalid'),
            ('manifest_array', 'manifest_format_or_table_allowlist_invalid'),
            ('manifest_columns', 'manifest_format_or_table_allowlist_invalid'),
            ('manifest_pk', 'manifest_format_or_table_allowlist_invalid'),
            ('manifest_acl_tables', 'package_acl_audit_invalid'),
            ('index_embedding', 'manifest_format_or_table_allowlist_invalid'),
            ('manifest_entry_target', 'member_manifest_entry_invalid'),
        ):
            with self.subTest(defect=defect), TemporaryDirectory() as directory:
                package = Path(directory)
                receipt = package/'receipt.json'
                entries = {doc_id: self.write_package_member(package, doc_id, defect if doc_id == 'b' else None)
                           for doc_id in 'abc'}
                kb_package.dump(package/'manifest.json', {'format': kb_package.UPDATE_FORMAT, 'complete': True,
                                                          'documents': entries})
                member_a = package/'documents'/kb_package.digest('a')
                index = kb_package.load_package_manifest(member_a/'manifest.json')['index_contract']
                with patch.multiple(
                    kb_package, target_fingerprint=Mock(return_value='target'), roots=Mock(return_value={}),
                    connection=Mock(side_effect=lambda **_: nullcontext(self.conn)), qdrant=Mock(),
                    collection_suffix=Mock(), index_contract=Mock(return_value=index),
                    classify_document=Mock(side_effect=lambda conn, source, expected, **_: (
                        'update', {**source, 'parse_run_id': source['doc_id']+'-old', 'projection_hash': 'old'},
                    )),
                    target_original=Mock(), target_supplement_snapshot=Mock(return_value={}),
                    check_repair_ledgers=Mock(), verify_artifacts=Mock(),
                    preflight=Mock(return_value={'verdict': 'OK'}), verify_package=Mock(return_value={'verdict': 'OK'}),
                    _import_package_body=Mock(side_effect=install), document_baseline=Mock(), switch_package_pair=Mock(),
                ):
                    assert_isolated(kb_package.check_v2(package, None, allow_update=True), reason)
                    assert_isolated(kb_package.import_v2(package, receipt, allow_update=True), reason)
                    state = kb_package.load(receipt)['documents']
                    self.assertNotIn('child', state['b'])
                    self.assertEqual([call.kwargs['intent']['source']['doc_id']
                                      for call in kb_package._import_package_body.call_args_list], ['a', 'c'])

                    kb_package.classify_document.side_effect = lambda conn, source, expected, **_: ('already_active', source)
                    assert_isolated(kb_package.check_v2(package, None, verify=True), reason)

                    active = {doc_id: kb_package.load(package/state[doc_id]['child'])['intent']['source']
                              for doc_id in ('a', 'c')}
                    kb_package.document_baseline.side_effect = lambda conn, doc_id: active[doc_id]
                    result = kb_package.rollback_v2(receipt, execute=True)
                    self.assertEqual(result['verdict'], 'OK')
                    self.assertEqual(result['documents']['b'], {'verdict': 'OK', 'action': 'nothing_written'})
                    self.assertEqual([call.args[2]['doc_id'] for call in kb_package.switch_package_pair.call_args_list],
                                     ['a', 'c'])

    def test_malformed_middle_child_receipt_does_not_interrupt_rollback(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            receipt = root/'receipt.json'
            documents = {doc_id: {'child': doc_id+'.json'} for doc_id in 'abc'}
            kb_package.dump(receipt, self.parent_receipt(documents))
            for doc_id, state in documents.items():
                child = self.child_receipt(db_committed=True,
                    intent={'source': {**self.new, 'doc_id': doc_id}, 'action': 'add', 'old': None})

                kb_package.dump(root/state['child'], ['private'] if doc_id == 'b' else child)

            with patch.multiple(
                kb_package, target_fingerprint=Mock(return_value='target'), roots=Mock(return_value={}),
                connection=Mock(side_effect=lambda **_: nullcontext(self.conn)),
                _rollback_body=Mock(return_value={'verdict': 'OK'}),
            ):
                result = kb_package.rollback_v2(receipt, execute=True)
                self.assertEqual(result['verdict'], 'STOP')
                self.assertEqual(result['documents']['b']['reasons'], ['member_receipt_structure_invalid'])
                self.assertEqual([call.args[0].name for call in kb_package._rollback_body.call_args_list],
                                 ['a.json', 'c.json'])

    def test_standalone_member_receipt_cannot_enter_generic_rollback(self):
        with TemporaryDirectory() as directory:
            receipt = Path(directory)/'child.json'
            kb_package.dump(receipt, {'format': kb_package.FORMAT, 'intent': {'action': 'update'}})
            with patch.object(kb_package, '_rollback_body') as generic:
                with self.assertRaisesRegex(kb_package.Stop, 'member_receipt_requires_parent_rollback'):
                    kb_package.rollback(receipt, execute=True)
                generic.assert_not_called()

    def test_rollback_isolates_child_receipt_with_array_rows(self):
        malformed = {
            'rows': {'rows': []}, 'row_details': {'rows': {'files': []}}, 'roots': {'roots': []},
            'points': {'points': {'path': [], 'count': 0}}, 'files': {'files': [[]]},
            'staging_files': {'staging_files': [{'path': [], 'device': 1, 'inode': 2}]},
            'intent': {'intent': {'source': [], 'action': 'add', 'old': None}},
            'old_document': {'db_ready': True, 'intent': {
                'source': {**self.new, 'doc_id': 'b'}, 'action': 'update', 'old': self.old, 'old_document': [],
            }},
        }
        for defect in (*malformed, 'parent_state', 'row_log', 'point_log'):
            with self.subTest(defect=defect), TemporaryDirectory() as directory:
                root = Path(directory)
                receipt = root/'receipt.json'
                documents = {doc_id: {'child': doc_id+'.json', 'attempt': 0} for doc_id in 'abc'}
                reason = 'member_receipt_structure_invalid'
                for doc_id, state in documents.items():
                    child = self.child_receipt(name=doc_id, db_committed=True,
                        intent={'source': {**self.new, 'doc_id': doc_id}, 'action': 'add', 'old': None})
                    if doc_id == 'b':
                        child.update(malformed.get(defect, {}))
                        if defect == 'row_log':
                            log = root/'b.rows'
                            kb_package.append_log(log, [{'pk': [[]], 'hash': 'row-hash'}])
                            child['rows']['files'] = {
                                'path': log.name, 'count': 1, 'sha256': kb_package._sha256(log),
                            }
                            reason = 'receipt_row_log_structure_invalid'
                        if defect == 'point_log':
                            log = root/child['points']['path']
                            kb_package.append_log(log, [{'id': [], 'hash': 'point-hash'}])
                            child['points'].update(count=1, sha256=kb_package._sha256(log))
                            reason = 'receipt_point_log_structure_invalid'
                    kb_package.dump(root/state['child'], child)
                if defect == 'parent_state':
                    documents['b']['child'] = []
                kb_package.dump(receipt, self.parent_receipt(documents))
                self.conn.execute.return_value.fetchall.return_value = []
                with patch.multiple(
                    kb_package, target_operation_lock=nullcontext,
                    target_fingerprint=Mock(return_value='target'), roots=Mock(return_value={}),
                    connection=Mock(side_effect=lambda **_: nullcontext(self.conn)),
                    pk_columns=Mock(return_value=['file_id']), schema=Mock(return_value=[]),
                ):
                    for execute in (False, True):
                        result = kb_package.rollback(receipt, execute=execute)
                        self.assertEqual([state['verdict'] for state in result['documents'].values()],
                                         ['OK', 'STOP', 'OK'])
                        self.assertEqual(result['documents']['b']['reasons'], [reason])
                self.assertTrue(kb_package.load(root/'a.json')['rolled_back'])
                self.assertTrue(kb_package.load(root/'c.json')['rolled_back'])
                self.assertFalse(kb_package.load(root/'b.json').get('rolled_back', False))

    def test_import_retry_isolates_invalid_receipt_child_or_parent_state(self):
        for child_field in ('rows', 'parent_child'):
            with self.subTest(child_field=child_field), TemporaryDirectory() as directory:
                package = Path(directory)
                entries = {doc_id: self.write_package_member(package, doc_id) for doc_id in 'abc'}
                manifest = package/'manifest.json'
                kb_package.dump(manifest, {'format': kb_package.UPDATE_FORMAT, 'complete': True, 'documents': entries})
                parent = self.parent_receipt({'b': {'attempt': 0, 'child': 'b.json' if child_field == 'rows' else []}})
                parent['manifest_sha256'] = kb_package._sha256(manifest)
                receipt = package/'receipt.json'
                kb_package.dump(receipt, parent)
                kb_package.dump(package/'b.json', self.child_receipt(rows=[],
                    intent={'action': 'add', 'source': {**self.new, 'doc_id': 'b'}, 'old': None}))
                with patch.multiple(
                    kb_package, target_operation_lock=nullcontext,
                    target_fingerprint=Mock(return_value='target'), check_member=Mock(return_value={'action': 'already_active'}),
                ):
                    result = kb_package.import_package(package, receipt, allow_update=True)
                    self.assertEqual([call.args[1] for call in kb_package.check_member.call_args_list], ['a', 'c'])
                self.assertEqual([state['verdict'] for state in result['documents'].values()], ['OK', 'STOP', 'OK'])
                self.assertEqual(result['documents']['b']['reasons'], ['member_receipt_structure_invalid'])

    def test_invalid_outer_manifest_and_parent_receipt_stop_the_command(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            kb_package.dump(root/'manifest.json', {'format': kb_package.UPDATE_FORMAT, 'complete': True, 'documents': []})
            receipt = root/'receipt.json'
            kb_package.dump(receipt, self.parent_receipt([]))
            baseline = root/'baseline.json'
            kb_package.dump(baseline, {'format': kb_package.BASELINE_FORMAT, 'documents': {
                'a': {**self.old, 'doc_id': 'a'}, 'b': {**self.old, 'doc_id': 'b', 'ready': []},
                'c': {**self.old, 'doc_id': 'c'},
            }})
            with patch.object(kb_package, 'target_operation_lock', nullcontext):
                for verify in (False, True):
                    with self.assertRaisesRegex(kb_package.Stop, '^package_v2_manifest_invalid$'):
                        kb_package.check_v2(root, None, verify=verify)
                with self.assertRaisesRegex(kb_package.Stop, '^package_v2_manifest_invalid$'):
                    kb_package.import_package(root, receipt, allow_update=True)
                with self.assertRaisesRegex(kb_package.Stop, '^package_receipt_structure_invalid$'):
                    kb_package.rollback(receipt, execute=True)
                with self.assertRaisesRegex(kb_package.Stop, '^target_baseline_format_invalid$'):
                    kb_package.load_target_baseline(baseline)

    def test_members_detect_name_and_family_conflicts_consistently(self):
        with TemporaryDirectory() as directory:
            package = Path(directory)
            outer = {}
            for doc_id, title, family in [('a', 'Guide A', 'first'), ('b', 'Ｇｕｉｄｅ a', 'second'),
                                          ('c', 'Guide C', 'second'), ('d', 'Other guide', None)]:
                outer[doc_id] = self.write_package_member(package, doc_id, title=title, family=family)
            kb_package.dump(package/'manifest.json', {'format': kb_package.UPDATE_FORMAT, 'complete': True,
                                                      'documents': outer})
            self.assertEqual([(doc_id, conflict) for doc_id, _, _, _, conflict in kb_package.v2_members(package)],
                             [('a', True), ('b', True), ('c', True), ('d', False)])


if __name__=='__main__':
    unittest.main()
