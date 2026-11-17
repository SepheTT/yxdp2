"""Real bound reader, private synthetic PG schema, simulated provider only."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from unittest.mock import patch

from tests.unit import test_packet_v2_pg as fixture
from app.services import packet_v2_input as inputs


class SourceFieldsPG(unittest.TestCase):
    setUpClass = classmethod(fixture.PacketV2PG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PacketV2PG.tearDownClass.__func__)
    setUp = fixture.PacketV2PG.setUp
    connection = fixture.PacketV2PG.connection
    client = fixture.PacketV2PG.client
    upload = fixture.PacketV2PG.upload
    encounter = fixture.PacketV2PG.encounter
    readable = fixture.PacketV2PG.readable
    install_original = fixture.PacketV2PG.install_original
    preview = fixture.PacketV2PG.preview
    create_version = fixture.PacketV2PG.create_version
    seed = fixture.PacketV2PG.seed
    read = fixture.PacketV2PG.read
    freeze = fixture.PacketV2PG.freeze
    confirm = fixture.PacketV2PG.confirm
    set_rows = fixture.PacketV2PG.set_rows
    model = fixture.PacketV2PG.model
    exercise = fixture.PacketV2PG.exercise

    def test_real_snapshot_bound_input_provider_request_ledger_and_saved_get(self):
        self.set_rows(2, data_type='TREATMENT')
        self.content['output_schema']['result_contract']['source_rows']['selections'][0]['data_types'] = ['TREATMENT']
        self.content['skill_config']['material_plan']['fact_preparation']['source_sets'][0]['data_types'] = ['TREATMENT']
        self.create_version()
        original = self.model
        observed = []
        def model(messages, *args, **kwargs):
            body = json.loads(messages[1]['content'])
            for kind in ('target_materials', 'background_do_not_answer'):
                self.assertTrue(body[kind])
                for material in body[kind]:
                    fields = material['source_fields']
                    self.assertEqual(fields['data_type'], 'TREATMENT')
                    self.assertEqual(fields['fields']['data_source'], dict(container='envelope', field='data_source',
                        present=True, value='LONGTERM_ORDER'))
                    self.assertNotIn('source_row_identity', material)
                    self.assertNotIn('LONGTERM_ORDER', material['text'])
            observed.append(body)
            return original(messages, *args, **kwargs)
        with patch.object(self, 'model', side_effect=model), patch.object(inputs, 'MAX_PAIRS', 3):
            parent, report, ledger = self.exercise(resume=True)
        self.assertEqual(len(observed), 2)
        self.assertEqual(report['completion']['model_pairs'], 6)
        self.assertEqual(len(ledger), 2)
        for page in ledger:
            resource = json.loads(page['frozen_input_json'])
            frozen = resource['frozen']
            self.assertEqual(set(frozen['source_field_projection']['bindings']), {'TREATMENT'})
            self.assertTrue(resource['preparation']['source_field_rows'])
            inputs.validate_manifest(resource['request']['manifest'])
        detail = self.http.get('/api/v1/skill-editor/previews/' + parent['run_id'])
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()['output_object']['completion'], report['completion'])


if __name__ == '__main__':
    unittest.main()
