"""Bound-session cost regressions with live PG gates and synthetic originals."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from app.services import patient_record_bound_snapshot as bound
from app.services import patient_record_run_context as contexts
from app.services import patient_record_qa_evidence as evidence
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.tool_runtime.document_delivery import DocumentDelivery
from tests.unit import test_bound_snapshot_session as existing
from tests.support.his_snapshot import SnapshotPGBase


class ReturnedPayloadCost(unittest.TestCase):
    def test_private_json_containers_reject_mutation_and_keep_json_semantics(self):
        import json
        original = dict(directory=dict(items=['甲','乙']))
        value = bound._immutable(original)
        mapping,sequence = value['directory'],value['directory']['items']
        operations = [lambda:mapping.__setitem__('new',1),lambda:mapping.__delitem__('items'),
            lambda:mapping.update(new=1),lambda:mapping.setdefault('new',1),lambda:mapping.pop('items'),
            mapping.popitem,mapping.clear,lambda:mapping.__ior__({'new':1}),
            lambda:sequence.__setitem__(0,'伪'),lambda:sequence.__setitem__(slice(None),[]),
            lambda:sequence.__delitem__(0),lambda:sequence.append('伪'),lambda:sequence.extend(['伪']),
            lambda:sequence.insert(0,'伪'),sequence.pop,lambda:sequence.remove('甲'),sequence.clear,
            sequence.reverse,sequence.sort,lambda:sequence.__iadd__(['伪']),lambda:sequence.__imul__(2)]
        for index,operation in enumerate(operations):
            with self.subTest(operation=index),self.assertRaises(TypeError):
                operation()
        self.assertEqual(json.loads(json.dumps(value,ensure_ascii=False)),original)
        self.assertIs(deepcopy(value),value)

    def test_returned_only_visits_current_payload_refs_in_first_appearance_order(self):
        class Windows(dict):
            visited = 0
            def __iter__(self):
                for key in super().__iter__():
                    self.visited += 1
                    yield key
        registry = HostReceiptRegistry(request_id='synthetic-run',run_id='synthetic-run')
        for index in range(1000):
            registry.prepare_window(f'r{index}',start=0,end=2,text='合成',
                source=dict(source_kind='record',source_ref=f'r{index}',general_run_id='synthetic-run'))
        registry.delivery_windows = Windows(registry.delivery_windows)
        delivery = DocumentDelivery(registry,None,[])
        delivery.returned('read_skill_kb_section',dict(items=[dict(source_ref='r999'),dict(source_ref='r1'),dict(source_ref='r999')]))
        self.assertLessEqual(registry.delivery_windows.visited, 3)
        self.assertEqual(delivery.steps[-1]['citation_windows'], ['r999','r1'])
        self.assertTrue(registry.delivery_windows['r999']['returned'])
        self.assertFalse(registry.delivery_windows['r2']['returned'])


class BoundSessionQACost(SnapshotPGBase):
    read,freeze,confirm = existing.BoundSnapshotPG.read,existing.BoundSnapshotPG.freeze,existing.BoundSnapshotPG.confirm
    record,bound,host_run = existing.BoundSnapshotPG.record,existing.BoundSnapshotPG.bound,existing.BoundSnapshotPG.host_run
    setup_reader = existing.BoundSnapshotPG.setup_reader

    def test_duplicate_full_and_compact_receipt_is_persisted_once(self):
        _,version,eid = self.record('合成原文😀。')
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn,bound.reading_session(context):
            qa,_,_ = contexts.new_qa_context(conn,run_id)
            source = evidence.register(conn,qa,'call',unit_id=context['directory']['items'][0]['unit_ids'][0],
                page_no=None,representation='full_text',start=0,end=2,text='合成原文😀。',
                quality='snapshot_original',citation_eligible=True)
            response = dict(qa_run_id=qa['qa_run_id'],general_run_id=run_id,tool_call_id='call',
                items=[dict(source=source)],results=[dict(source_ref=source['source_ref'])])
            with patch.object(evidence,'execute',wraps=evidence.execute) as writes:
                evidence.mark_returned(conn,qa,'call',response)
            self.assertEqual(writes.call_count,1)
            self.assertIsNotNone(evidence.lookup(conn,qa,source['source_ref']))

    def test_multiple_full_and_compact_refs_keep_call_scope_and_first_appearance(self):
        import json

        _,version,eid = self.record('合成原文😀。')
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn,bound.reading_session(context):
            qa,_,_ = contexts.new_qa_context(conn,run_id)
            args = dict(unit_id=context['directory']['items'][0]['unit_ids'][0],page_no=None,
                representation='full_text',start=0,end=2,text='合成原文😀。',quality='snapshot_original',citation_eligible=True)
            first,second,other_call = [evidence.register(conn,qa,call,**args)
                for call in ('call','call','other-call')]
            other_qa = {**qa, 'qa_run_id': qa['qa_run_id']+'-other'}
            conn.execute('''INSERT INTO patient_record_qa_runs
                (qa_run_id,general_run_id,context_json,created_at) VALUES (%s,%s,%s,%s)''',
                (other_qa['qa_run_id'],run_id,json.dumps(other_qa),'2026-01-01T00:00:00Z'))
            other_owner = evidence.register(conn,other_qa,'call',**args)
            other_actor = evidence.register(conn,qa,'call',**args)
            conn.execute('UPDATE patient_record_returned_sources SET payload_json=%s WHERE source_ref=%s',
                (json.dumps({**other_actor,'returned_to':'other-synthetic-user'}),other_actor['source_ref']))
            denied = [other_call['source_ref'], other_owner['source_ref'], other_actor['source_ref']]
            unknown = 'nonexistent-synthetic-source-ref'
            response = dict(qa_run_id=qa['qa_run_id'],general_run_id=run_id,tool_call_id='call',
                results=[dict(source_ref=second['source_ref'])],
                items=[dict(source=first), dict(source_ref=second['source_ref']),
                    *[dict(source_ref=ref) for ref in [*denied,unknown]]])
            with patch.object(evidence,'execute',wraps=evidence.execute) as writes:
                evidence.mark_returned(conn,qa,'call',response)
            self.assertEqual(writes.call_count,1)
            refs = [second['source_ref'],first['source_ref'],*denied,unknown]
            self.assertEqual(writes.call_args.args[2][1],refs)
            saved = conn.execute("""SELECT source_ref,payload_json::jsonb->'returned' AS returned
                FROM patient_record_returned_sources WHERE source_ref=ANY(%s)""",(refs,)).fetchall()
            self.assertEqual({row['source_ref']:row['returned'] for row in saved},
                {first['source_ref']:True,second['source_ref']:True,**dict.fromkeys(denied,False)})

    def test_adjacent_pre_registration_authorization_is_one_fresh_gate(self):
        _,version,eid = self.record('合成原文😀。')
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn,bound.reading_session(context):
            reader,_ = self.setup_reader(conn,context,run_id)
            with patch.object(contexts,'start_run_context',wraps=contexts.start_run_context) as gate:
                reader.read(dict(unit_id=context['directory']['items'][0]['unit_ids'][0]))
            self.assertEqual(gate.call_count,3)

    def test_pre_registration_gate_rejects_fresh_revoke_and_wrong_expected_scope(self):
        for change in ('actor','version'):
            with self.subTest(change=change):
                _,version,eid = self.record('合成原文😀。')
                run_id,context = self.bound(version,eid,source_only=True)
                with self.connection() as conn,bound.reading_session(context):
                    reader,_ = self.setup_reader(conn,context,run_id)
                    original = contexts.new_qa_context
                    def revoke_then_gate(*args,**kwargs):
                        if change == 'actor':
                            conn.execute('UPDATE users SET is_active=false WHERE user_id=%s',(self.owner,))
                        else:
                            conn.execute('UPDATE encounter_versions SET revision=revision+1 WHERE version_id=%s',(version['version_id'],))
                        return original(*args,**kwargs)
                    with patch.object(contexts,'new_qa_context',side_effect=revoke_then_gate),patch.object(evidence,'register') as mint:
                        with self.assertRaises((ValueError,HTTPException)):
                            reader.read(dict(unit_id=context['directory']['items'][0]['unit_ids'][0]))
                        mint.assert_not_called()
                    conn.rollback()
        _,version,eid = self.record('合成原文😀。')
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn,bound.reading_session(context):
            for key in ('general_run_id','user_id'):
                with self.subTest(key=key),patch.object(evidence,'register') as mint:
                    with self.assertRaises((ValueError,HTTPException)):
                        contexts.new_qa_context(conn,run_id,expected_context={**context,key:'wrong'})
                    mint.assert_not_called()

    def test_returned_sql_cannot_activate_another_calls_staged_ref(self):
        import json
        _,version,eid = self.record('合成原文😀。')
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn,bound.reading_session(context):
            qa,_,_ = contexts.new_qa_context(conn,run_id)
            args = dict(unit_id=context['directory']['items'][0]['unit_ids'][0],page_no=None,
                representation='full_text',start=0,end=2,text='合成原文😀。',quality='snapshot_original',citation_eligible=True)
            first = evidence.register(conn,qa,'first-call',**args)
            second = evidence.register(conn,qa,'second-call',**args)
            evidence.mark_returned(conn,qa,'second-call',dict(source=dict(first,tool_call_id='second-call')))
            self.assertFalse(json.loads(conn.execute('SELECT payload_json FROM patient_record_returned_sources WHERE source_ref=%s',
                (first['source_ref'],)).fetchone()['payload_json'])['returned'])
            evidence.mark_returned(conn,qa,'second-call',dict(source=second))
            self.assertIsNotNone(evidence.lookup(conn,qa,second['source_ref']))

            evidence.mark_returned(conn,qa,'first-call',dict(qa_run_id=qa['qa_run_id'],general_run_id=run_id,
                tool_call_id='first-call',results=[dict(source_ref=first['source_ref'])]))
            self.assertIsNotNone(evidence.lookup(conn,qa,first['source_ref']))
    def test_committed_reads_reuse_one_qa_row_and_keep_citation_gates(self):
        _,version,eid = self.record('合成原文😀；否定、更正。')
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn,bound.reading_session(context):
            reader,registry = self.setup_reader(conn,context,run_id)
            ids,refs,calls = [],[],[]
            for _ in range(3):
                payload = reader.read(dict(unit_id=context['directory']['items'][0]['unit_ids'][0]))
                source = payload['items'][0]['source']
                ids.append(payload['qa_run_id']);refs.append(source['source_ref']);calls.append(payload['tool_call_id'])
                self.assertIsNone(registry.resolve_window(source['source_ref'],start=source['start'],end=source['end'])[0])
                registry.return_window(source['source_ref'])
                self.assertIsNone(registry.resolve_window(source['source_ref'],start=source['start'],end=source['end'])[0])
                registry.send_window(source['source_ref'],source['start'],payload['items'][0]['text'])
                self.assertIsNotNone(registry.resolve_window(source['source_ref'],start=source['start'],end=source['end'])[0])
                conn.commit()
                qa,_,_ = contexts.start_run_context(conn,run_id,payload['qa_run_id'])
                self.assertTrue(evidence.validate_citation(conn,qa,source))
                conn.commit()
            self.assertEqual(len(set(ids)),1)
            self.assertEqual(len(set(refs)),3)
            self.assertEqual(len(set(calls)),3)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM patient_record_qa_runs WHERE general_run_id=%s',(run_id,)).fetchone()['n'],1)

    def test_creation_rollback_rejects_next_read_before_minting_or_returning(self):
        _,version,eid = self.record('合成原文😀。')
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn,bound.reading_session(context):
            reader,_ = self.setup_reader(conn,context,run_id)
            args = dict(unit_id=context['directory']['items'][0]['unit_ids'][0])
            reader.read(args)
            conn.rollback()
            with patch.object(evidence,'register',wraps=evidence.register) as mint:
                with self.assertRaises((ValueError,HTTPException)):
                    reader.read(args)
                mint.assert_not_called()

    def test_changed_or_deleted_committed_qa_rejects_before_minting(self):
        for action in ('update','delete'):
            with self.subTest(action=action):
                _,version,eid = self.record('合成原文😀。')
                run_id,context = self.bound(version,eid,source_only=True)
                with self.connection() as conn,bound.reading_session(context):
                    reader,_ = self.setup_reader(conn,context,run_id)
                    args = dict(unit_id=context['directory']['items'][0]['unit_ids'][0])
                    first = reader.read(args)
                    conn.commit()
                    if action == 'delete':
                        conn.execute('DELETE FROM patient_record_returned_sources WHERE qa_run_id=%s',(first['qa_run_id'],))
                        conn.execute('DELETE FROM patient_record_qa_runs WHERE qa_run_id=%s',(first['qa_run_id'],))
                    else:
                        conn.execute('UPDATE patient_record_qa_runs SET context_json=context_json WHERE qa_run_id=%s',(first['qa_run_id'],))
                    conn.commit()
                    with patch.object(evidence,'register',wraps=evidence.register) as mint:
                        with self.assertRaises((ValueError,HTTPException)):
                            reader.read(args)
                        mint.assert_not_called()

    def test_private_context_cannot_be_changed_and_foreign_dict_keeps_full_validation(self):
        _,version,eid = self.record('合成原文😀。')
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn,bound.reading_session(context):
            reader,_ = self.setup_reader(conn,context,run_id)
            reader.read(dict(unit_id=context['directory']['items'][0]['unit_ids'][0]))
            with self.assertRaises(TypeError):
                reader.snapshot['directory']['items'][0]['unit_ids'].append('forged-unit')
            foreign = deepcopy(context)
            foreign['directory']['items'][0]['unit_ids'].append('forged-unit')
            with self.assertRaises((ValueError,HTTPException)):
                contexts.revalidate(conn,foreign)


if __name__ == '__main__':
    unittest.main()
