"""Private-schema PG: actual reversible transport proof, evidence and resume."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from tests.unit import test_packet_v2_pg as fixture
from tests.support.packet_v2 import LOC
from app.services import packet_v2_input as inputs
from app.services.packet_v2_background import publics


class BackgroundPG(unittest.TestCase):
    setUpClass=classmethod(fixture.PacketV2PG.setUpClass.__func__)
    tearDownClass=classmethod(fixture.PacketV2PG.tearDownClass.__func__)
    connection=fixture.PacketV2PG.connection
    client=fixture.PacketV2PG.client
    upload=fixture.PacketV2PG.upload
    encounter=fixture.PacketV2PG.encounter
    readable=fixture.PacketV2PG.readable
    install_original=fixture.PacketV2PG.install_original
    preview=fixture.PacketV2PG.preview
    create_version=fixture.PacketV2PG.create_version
    seed=fixture.PacketV2PG.seed
    read=fixture.PacketV2PG.read
    freeze=fixture.PacketV2PG.freeze
    confirm=fixture.PacketV2PG.confirm
    set_rows=fixture.PacketV2PG.set_rows
    exercise=fixture.PacketV2PG.exercise

    def setUp(self):
        fixture.PacketV2PG.setUp(self)
        patcher = patch.object(inputs, 'plain_fits', return_value=False)
        patcher.start(); self.addCleanup(patcher.stop)
        self.set_rows(32)
        with self.connection() as conn:
            for row in conn.execute('SELECT id,data_json FROM mda_medcase_data WHERE mcid=%s',(self.source,)).fetchall():
                fields=row['data_json'];fields['name']='甲' if fields['amount']<=2 else '乙'
                text='合成共同标题\n'+'\n'.join(f'合成字段{k}：000{fields["amount"]}' for k in range(16))+'\n空字段：\n说明：保留\n续行\n'
                conn.execute('UPDATE mda_medcase_data SET data_json=%s::jsonb,data_content=%s WHERE id=%s',
                    (json.dumps(fields),text,row['id']))
        record=self.freeze(self.read(self.source));self.vid=record['version_id'];self.eid=self.confirm(self.vid)
        selection=self.content['output_schema']['result_contract']['source_rows']['selections'][0]
        selection['exact_names']=dict(values=['甲'],aliases={},confirmed=True,source_locator=LOC)
        self.content['skill_config']['material_plan']['fact_preparation'].pop('scope_annotation',None)
        self.create_version()

    def model(self,messages,tools,**kwargs):
        body=json.loads(messages[1]['content'])
        self.assertIsInstance(body['background_do_not_answer'],dict)
        decoded=[m for m,_ in publics(body)]
        background=next(m for m in decoded if m['kind']=='background_row')
        response=fixture.PacketV2PG.model(self,messages,tools,**kwargs)
        data=json.loads(response['content'])
        for item in data['items']:
            item['basis'].append(dict(ref=background['ref'],role='background',quote=background['text']))
        response['content']=json.dumps(data,ensure_ascii=False)
        return response

    def test_encoded_delivery_evidence_and_saved_resume(self):
        parent,report,ledger=self.exercise(resume=True)
        self.assertEqual(report['completion']['expected_pairs'],6)
        self.assertEqual(report['completion']['model_pairs'],6)
        self.assertEqual(len(ledger),1)
        resource=json.loads(ledger[0]['frozen_input_json']);req=resource['request']
        self.assertEqual(req['manifest']['schema_version'],'sent_manifest/v2')
        self.assertEqual(inputs.validate_manifest(req['manifest']),req['messages'])
        self.assertEqual(sum(m['kind']=='source_row' for m in req['manifest']['host_map'].values()),32)
        self.assertTrue(all(any(b['role']=='background' and b['wire_ref'].startswith('E') for b in item['basis']) for item in report['items']))
        self.assertEqual(report['coverage_snapshot']['packet_v2']['background_encoding'],'background-rows/v2')

    def test_unrelated_detail_read_gap_blocks_all_dependent_objects(self):
        from tests.support.packet_v2 import version
        prep=self.content['skill_config']['material_plan']['fact_preparation']
        prep['source_sets'][0]['association_fields']=['amount']
        prep['scope_annotation']=version()['skill_config']['material_plan']['fact_preparation']['scope_annotation']
        self.create_version()
        original=inputs.read_source_rows
        def fail_one(host,rows,authority):
            materials,gaps=original(host,rows,authority)
            missing=next(m['object_ids'][0] for m in materials if '00032' in m['text'])
            return [m for m in materials if missing not in m['object_ids']], gaps+[dict(row_id=missing,code='packet_source_read_failed')]
        with patch.object(inputs,'read_source_rows',side_effect=fail_one):
            _,report,ledger=self.exercise()
        self.assertEqual(self.requests,[])
        self.assertEqual(ledger,[])
        self.assertEqual(report['completion']['expected_pairs'],6)
        self.assertEqual(report['completion']['model_pairs'],0)
        self.assertEqual(report['completion']['uncompleted_pairs'],6)
        self.assertEqual(len(report['blocked_pairs']),6)
        self.assertTrue(all(b['code']=='material_preparation_incomplete' for b in report['blocked_pairs']))


if __name__=='__main__':unittest.main()
