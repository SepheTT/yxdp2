"""Offline SQL execution against fictional FK graphs; never connects to PostgreSQL."""
import sqlite3
import unittest
from unittest.mock import MagicMock, patch
from app.services import foreign_key_delete as fk
from app.services import library_file_service as library
from app.services import skill_service


def edge(child, parent, child_columns, parent_columns, nullable=False, owner=False):
    return dict(child_schema='public', parent_schema='public', child_table=child, parent_table=parent,
                child_columns=child_columns, parent_columns=parent_columns, nullable=nullable, has_skill_id=owner)


class ForeignKeyDeletionTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.conn.execute('PRAGMA foreign_keys=ON')
        self.addCleanup(self.conn.close)
        self.edges = []
        def sql(query):
            return query.replace('"public".', '').replace('%s', '?')
        def one(conn, query, params=()):
            row = conn.execute(sql(query), params).fetchone()
            return dict(row) if row else None
        def execute(conn, query, params=()):
            return conn.execute(sql(query), params)
        for name, value in [('fetch_all', lambda *a: self.edges), ('fetch_one', one), ('execute', execute)]:
            p = patch.object(fk, name, value); p.start(); self.addCleanup(p.stop)

    def test_composite_fk_transitive_children_and_other_skill_are_preserved(self):
        self.conn.executescript('''CREATE TABLE skills(skill_id TEXT PRIMARY KEY);
        CREATE TABLE versions(skill_id TEXT, revision INT, PRIMARY KEY(skill_id,revision), FOREIGN KEY(skill_id) REFERENCES skills);
        CREATE TABLE items(skill_id TEXT, revision INT, item INT, FOREIGN KEY(skill_id,revision) REFERENCES versions);
        INSERT INTO skills VALUES('remove'),('keep'); INSERT INTO versions VALUES('remove',1),('remove',2),('keep',1);
        INSERT INTO items VALUES('remove',1,1),('remove',2,2),('keep',1,3);''')
        self.edges[:] = [edge('versions','skills',['skill_id'],['skill_id'],owner=True),
                         edge('items','versions',['skill_id','revision'],['skill_id','revision'],owner=True)]
        fk.delete_owned_rows(self.conn,'skills','skill_id','remove',skill_id='remove')
        self.assertEqual([tuple(r) for r in self.conn.execute('SELECT * FROM skills')], [('keep',)])
        self.assertEqual([tuple(r) for r in self.conn.execute('SELECT * FROM versions')], [('keep',1)])
        self.assertEqual([tuple(r) for r in self.conn.execute('SELECT * FROM items')], [('keep',1,3)])

    def test_self_reference_detaches_other_skill_and_other_run(self):
        self.conn.executescript('''CREATE TABLE skills(skill_id TEXT PRIMARY KEY, replaced_by TEXT REFERENCES skills);
        CREATE TABLE runs(run_id TEXT PRIMARY KEY, skill_id TEXT REFERENCES skills, parent_id TEXT REFERENCES runs);
        INSERT INTO skills VALUES('remove',NULL),('keep','remove');
        INSERT INTO runs VALUES('r','remove',NULL),('k','keep','r');''')
        self.edges[:] = [edge('skills','skills',['replaced_by'],['skill_id'],True,True),
            edge('runs','skills',['skill_id'],['skill_id'],False,True), edge('runs','runs',['parent_id'],['run_id'],True,True)]
        fk.delete_owned_rows(self.conn,'skills','skill_id','remove',skill_id='remove')
        self.assertEqual([tuple(r) for r in self.conn.execute('SELECT * FROM skills')], [('keep',None)])
        self.assertEqual([tuple(r) for r in self.conn.execute('SELECT * FROM runs')], [('k','keep',None)])

    def test_nullable_cross_skill_reference_is_preserved_and_blocks_deletion(self):
        self.conn.executescript('''CREATE TABLE skills(skill_id TEXT PRIMARY KEY);
        CREATE TABLE imports(skill_id TEXT, source_skill TEXT REFERENCES skills);
        INSERT INTO skills VALUES('remove'),('keep'); INSERT INTO imports VALUES('keep','remove');''')
        self.edges[:] = [edge('imports','skills',['source_skill'],['skill_id'],True,True)]
        with self.assertRaisesRegex(ValueError,'其他能力'):
            fk.delete_owned_rows(self.conn,'skills','skill_id','remove',skill_id='remove')
        self.assertEqual([tuple(r) for r in self.conn.execute('SELECT * FROM imports')], [('keep','remove')])

    def test_nonnullable_cross_skill_reference_fails_without_deleting_it(self):
        self.conn.executescript('''CREATE TABLE skills(skill_id TEXT PRIMARY KEY);
        CREATE TABLE imports(skill_id TEXT, source_skill TEXT NOT NULL REFERENCES skills);
        INSERT INTO skills VALUES('remove'),('keep'); INSERT INTO imports VALUES('keep','remove');''')
        self.edges[:] = [edge('imports','skills',['source_skill'],['skill_id'],False,True)]
        with self.assertRaisesRegex(ValueError,'其他能力'):
            fk.delete_owned_rows(self.conn,'skills','skill_id','remove',skill_id='remove')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM imports').fetchone()[0],1)

    def test_composite_self_reference_only_nulls_nullable_parent_column(self):
        self.conn.executescript("""CREATE TABLE nodes(skill_id TEXT NOT NULL, node_id TEXT NOT NULL, parent_id TEXT,
            PRIMARY KEY(skill_id,node_id), FOREIGN KEY(skill_id,parent_id) REFERENCES nodes(skill_id,node_id));
            INSERT INTO nodes VALUES('target','root',NULL),('target','child','root'),('keep','root',NULL);""")
        e=edge('nodes','nodes',['skill_id','parent_id'],['skill_id','node_id'],False,True)
        e['nullable_columns']=['parent_id']; e['match_type']='s'; self.edges[:]=[e]
        # Deleting this aggregate selects only target rows; the other owner's
        # identical local node id is unaffected by the composite reference.
        fk.delete_owned_rows(self.conn,'nodes','skill_id','target',skill_id='target')
        self.assertEqual([tuple(r) for r in self.conn.execute('SELECT * FROM nodes')],[('keep','root',None)])

    def test_identifier_quoting(self):
        self.assertEqual(fk._ident('a"b'), '"a""b"')


class DeleteServiceTests(unittest.TestCase):
    def test_every_upload_channel_unindexes_and_marks_without_row_cascade(self):
        # 10-22 middle machine: the row cascade hit kb_documents <-> projections
        # after the index had already been cleared ("存在不能解除的循环引用").
        for channel in ('library','chat_upload','import','document_upload'):
            with self.subTest(channel=channel), patch.object(library,'check_file_delete',return_value={'source_channel':channel}), \
                patch.object(library,'fetch_all',return_value=[{'doc_id':'doc'}]), \
                patch.object(library,'_delete_remote_doc_indexes') as remote, \
                patch('app.retrieval.pg_fts.delete_retrieval_chunks_by_doc') as chunks, \
                patch.object(library,'execute') as write, patch.object(fk,'delete_owned_rows') as delete:
                conn=MagicMock()
                conn.commit.side_effect=lambda: remote.assert_not_called()
                result=library.soft_delete_file(conn,file_id='file',user_id='owner')
                chunks.assert_called_once_with('doc',conn=conn)
                remote.assert_called_once_with('doc')
                delete.assert_not_called()
                self.assertIn("lifecycle_status = 'deleted'",write.call_args.args[1])
                mark_sql = library.fetch_all.call_args.args[1]
                self.assertIn('SET is_searchable = FALSE', mark_sql)
                self.assertIn("f.lifecycle_status = 'deleted'", mark_sql)
                conn.commit.assert_called_once()
                self.assertEqual(result['vector_cleanup'],'done')

    def test_shared_mark_is_deleted_only_and_does_not_commit_or_remove_rows(self):
        with patch.object(library, 'fetch_all', return_value=[{'doc_id': 'd'}]) as query:
            conn = MagicMock()
            self.assertEqual(library.mark_deleted_file_documents_unsearchable(conn, file_id='f'), ['d'])
            statement = query.call_args.args[1]
            self.assertIn("f.lifecycle_status = 'deleted'", statement)
            self.assertIn('d.is_searchable IS TRUE', statement)
            self.assertEqual(query.call_args.args[2], ('f',))
            self.assertNotIn('DELETE ', statement)
            conn.commit.assert_not_called()

    def test_failed_mark_leaves_index_untouched(self):
        with patch.object(library,'check_file_delete',return_value={'source_channel':'library'}), \
             patch.object(library,'fetch_all',return_value=[{'doc_id':'doc'}]), \
             patch('app.retrieval.pg_fts.delete_retrieval_chunks_by_doc'), \
             patch.object(library,'_delete_remote_doc_indexes') as remote, \
             patch.object(library,'execute',side_effect=RuntimeError('db down')):
            conn=MagicMock()
            with self.assertRaisesRegex(RuntimeError,'db down'):
                library.soft_delete_file(conn,file_id='file',user_id='owner')
            remote.assert_not_called(); conn.commit.assert_not_called()

    def test_vector_cleanup_failure_after_commit_does_not_fail_the_delete(self):
        with patch.object(library,'check_file_delete',return_value={'source_channel':'library'}), \
             patch.object(library,'fetch_all',return_value=[{'doc_id':'doc'}]), \
             patch('app.retrieval.pg_fts.delete_retrieval_chunks_by_doc'), patch.object(library,'execute'), \
             patch.object(library,'_delete_remote_doc_indexes',side_effect=TimeoutError('qdrant')):
            conn=MagicMock()
            result=library.soft_delete_file(conn,file_id='file',user_id='owner')
            conn.commit.assert_called_once()
            self.assertEqual(result['lifecycle_status'],'deleted')
            self.assertEqual(result['vector_cleanup'],'pending')

    def test_file_binding_blocker_precedes_remote_and_database_deletion(self):
        with patch.object(library,'check_file_delete',side_effect=ValueError('FILE_REFERENCED')), \
             patch.object(library,'_delete_remote_doc_indexes') as remote, patch.object(fk,'delete_owned_rows') as delete:
            with self.assertRaisesRegex(ValueError,'FILE_REFERENCED'):
                library.soft_delete_file(MagicMock(),file_id='file',user_id='owner')
            remote.assert_not_called(); delete.assert_not_called()

    def test_skill_delete_uses_catalog_and_only_target_skill(self):
        with patch.object(skill_service,'fetch_one',return_value={'skill_id':'remove'}), \
             patch.object(skill_service,'delete_skill_data_tables') as tables, patch.object(fk,'delete_owned_rows') as delete:
            conn=MagicMock(); skill_service.delete_skill(conn,'remove')
            tables.assert_called_once_with(conn,'remove')
            delete.assert_called_once_with(conn,'skills','skill_id','remove',skill_id='remove')

class GuardedDeletionTests(unittest.TestCase):
    def test_force_delete_keeps_publish_audit_guard_and_delegates_the_rest_in_fk_order(self):
        from app.services import skill_lifecycle_service as lifecycle
        skill = {'skill_id':'target','status':'archived'}
        # A skill with a publication audit is never deleted, even with force: archive instead.
        with patch.object(lifecycle,'fetch_one',side_effect=[skill, {'present':1}]), \
             patch.object(lifecycle,'fetch_all',return_value=[]), patch.object(skill_service,'delete_skill') as delete:
            refused=lifecycle.guarded_delete_skill(MagicMock(),'target',force=True)
        self.assertFalse(refused['deleted'])
        self.assertEqual(refused['error'],'SKILL_DELETE_PUBLISH_AUDIT_RETAINED')
        delete.assert_not_called()
        conn=MagicMock()
        with patch.object(lifecycle,'fetch_one',side_effect=[skill, None]), \
             patch.object(lifecycle,'fetch_all',return_value=[]), patch.object(lifecycle,'compute_lifecycle_impact',return_value={}), \
             patch.object(lifecycle,'execute') as write, patch.object(skill_service,'delete_skill') as delete:
            result=lifecycle.guarded_delete_skill(conn,'target',force=True)
        self.assertTrue(result['deleted'])
        delete.assert_called_once_with(conn,'target')
        self.assertFalse(any('DELETE FROM qc_run' in c.args[1] for c in write.call_args_list))
        self.assertTrue(any('UPDATE skill_packages SET materialized_skill_id = NULL' in c.args[1] for c in write.call_args_list))
        conn.commit.assert_called_once()

    def test_shared_dynamic_table_aborts_without_dropping_other_skill_data(self):
        from app.services import data_table_service as tables
        conn=MagicMock()
        with patch.object(tables,'fetch_all',return_value=[{'table_id':'t','pg_table_name':'sdt_shared'}]), \
             patch.object(tables,'fetch_one',return_value={'table_id':'other'}):
            with self.assertRaisesRegex(ValueError,'其他能力'):
                tables.delete_skill_data_tables(conn,'target')
        self.assertFalse(any('DROP TABLE' in c.args[0] for c in conn.execute.call_args_list))

    def test_dynamic_table_drop_failure_propagates(self):
        from app.services import data_table_service as tables
        conn=MagicMock()
        def execute(sql,*args):
            if 'DROP TABLE' in sql: raise RuntimeError('drop failed')
        conn.execute.side_effect=execute
        with patch.object(tables,'fetch_all',return_value=[{'table_id':'t','pg_table_name':'sdt_target'}]), \
             patch.object(tables,'fetch_one',return_value=None):
            with self.assertRaisesRegex(RuntimeError,'drop failed'):
                tables.delete_skill_data_tables(conn,'target')
