import json
import unittest
from unittest.mock import patch

from app.services import agent_runtime_chat_adapter as runtime
from app.services.chat_message_adapter import core_to_ui_messages


class ComposerRecordCarryTests(unittest.TestCase):
    def test_accepted_user_message_keeps_record_and_exact_source_turn_through_history_projection(self):
        record = dict(encounter_id='encounter', version_id='fixed-version', label='发送时的病历')
        inserted = []

        def insert(conn, **row):
            inserted.append(row)
            return {**row, 'seq': len(inserted), 'created_at': '2026-11-07T00:00:00Z'}

        with patch.object(runtime, 'fetch_one', side_effect=[
            dict(runtime_kind='pi_v1', runtime_lifecycle_state='open', message_count=2),
            {'turn_id': 'accepted'},
        ]), patch.object(runtime, 'replay_accepted_turn', return_value=None), patch.object(
            runtime, '_insert_message', side_effect=insert,
        ):
            runtime.accept_turn(object(), chat_session_id='session', runtime_session_id='runtime',
                client_message_id='client', content='请推荐技能', dispatch_context={},
                request_identity={'composer_record': record},
                message_meta={'tool_args_json': json.dumps({'composer_record': record})})

        meta = json.loads(inserted[0]['tool_args_json'])
        self.assertEqual(meta['composer_record'], record)
        self.assertTrue(meta['composer_record_turn_id'].startswith('chat_turn_'))
        history = core_to_ui_messages(inserted)
        self.assertEqual(history[0]['composerRecord'], {**record, 'source_turn_id': meta['composer_record_turn_id']})
        self.assertEqual(history[0]['content'], '请推荐技能')
        self.assertEqual(history[1]['role'], 'assistant')
        self.assertNotIn('composerRecord', history[1])

    def test_record_metadata_keeps_adjacent_user_turns_separate(self):
        record = dict(encounter_id='e', version_id='v', label='病历')
        rows = [dict(message_id=str(i), role='user', message_type='text', content=str(i),
                     tool_args_json=json.dumps({'composer_record': record, 'composer_record_turn_id': f'turn-{i}'}) if i == 1 else None)
                for i in range(3)]
        history = core_to_ui_messages(rows)
        self.assertEqual([m['id'] for m in history], ['0', '1', '2'])
        self.assertEqual(history[1]['composerRecord']['source_turn_id'], 'turn-1')
        self.assertNotIn('composerRecord', history[0])
        self.assertNotIn('composerRecord', history[2])

    def test_old_or_malformed_metadata_does_not_invent_a_record(self):
        for meta in ('{}', 'invalid', 'null', json.dumps({'composer_record': {'encounter_id': 'e'}})):
            with self.subTest(meta=meta):
                message = core_to_ui_messages([dict(message_id='u', role='user', message_type='text', content='旧消息', tool_args_json=meta)])[0]
                self.assertNotIn('composerRecord', message)

    def test_replay_identity_binds_the_fixed_record_version(self):
        record = dict(encounter_id='e', version_id='v1', label='病历')
        first = runtime._turn_request_hash('推荐技能', {'composer_record': record})
        second = runtime._turn_request_hash('推荐技能', {'composer_record': {**record, 'version_id': 'v2'}})
        self.assertNotEqual(first, second)
