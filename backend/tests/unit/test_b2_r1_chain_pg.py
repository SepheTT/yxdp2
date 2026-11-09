"""Real version API -> PG -> admission -> bind -> preparation -> one repair -> history.

Only the model response boundary is replaced. No authoring schema/compiled draft
is claimed tested here; bridge B owns that upstream interface.
"""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4
from tests.unit import test_packet_v2_pg as fixture
from tests.unit import test_packet_narrative_pg as nf
from tests.unit.test_packet_narrative import column
from app.services import general_task_service as tasks, per_check_packet_service as packets
from app.services import workflow_v2_iteration_store as store
from app.services import structured_table_result_service as tables
from app.services import packet_layered_evidence as evidence
from app.services.packet_fact_preparation import FactPreparation
from app.services.packet_v2_contract import AnswerContract, JudgementPolicy
from app.services.check_items_contract import validate_saved


class R1ContractChainPG(unittest.TestCase):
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
        self.set_rows(2)
        with self.connection() as conn:
            for typ,code,text,fields in [('BACKGROUND','LONGTERM_ORDER','另一个结构原行。',dict(name='目标外原行',amount=7)),
                    ('NOTE','COURSE_RECORD','记录明确未发现甲。另记乙。',dict(content='记录明确未发现甲。另记乙。'))]:
                conn.execute('''INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content,data_json,visit_date)
                    VALUES(%s,%s,%s,%s,%s,%s::jsonb,'2026-01-01')''',(uuid4().hex,self.source,code,typ,text,json.dumps(fields,ensure_ascii=False)))
        record=self.freeze(self.read(self.source));self.vid=record['version_id'];self.eid=self.confirm(self.vid)
        cfg=self.content['skill_config'];prep=cfg['material_plan']['fact_preparation']
        prep.pop('scope_annotation',None)
        prep['source_sets']=[dict(prep['source_sets'][0],id='background_rows',data_types=['MEDICATION','BACKGROUND'],
            name_field=None,exact_names_ref=None,field_value_sets={})]
        col=column();col['reading_scope']='document_types'
        col['selector']=dict(field_key='notes',scope='context',record_source=dict(mode='all_hits',document_types=['日常病程记录'],keywords=[]))
        prep['columns']=[col]
        # Nonempty nested declarations catch serializers that preserve only the
        # headline policy fields while dropping parameters or calculations.
        from app.services.packet_v2_contract import digest_text
        note='背景原行计数；确认系数为2；计数乘系数。'
        start=len(self.content['logic_notes'])
        self.content['logic_notes']+=note
        loc=dict(path='logic_notes',start=start,end=start+len(note),text_hash=digest_text(note))
        prep['parameters']={'factor':dict(value=2,confirmed=True,source_locator=loc)}
        prep['calculations']=[dict(id='row_count',operation='count',source_set_ref='background_rows',operands=[],
            check_ids=['c1'],time_role='snapshot',source_locator=loc),
            dict(id='scaled_count',operation='multiply',source_set_ref='background_rows',
                operands=[dict(kind='host_summary',calculation_ref='row_count'),dict(kind='confirmed_parameter',parameter_ref='factor')],
                check_ids=['c1'],time_role='snapshot',source_locator=loc)]
        cfg['packet_runtime']['narrative_preparation']=dict(material_serialized_char_cap=20000)
        self.create_version()
        self.expected=dict(packet_spec=deepcopy(cfg['packet_execution']),
            answer_contract=AnswerContract.model_validate(cfg['answer_contract']).model_dump(),
            judgement_policy=JudgementPolicy.model_validate(cfg['judgement_policy']).model_dump(),
            fact_preparation=FactPreparation.model_validate(prep).model_dump(),
            output_contract='packet-answer/v2',answer_scope_policy='unique-label/v1')
        self.requests=[];self.extract_calls=[];self.extract_mode=None;self.judge_mode=None
        import threading
        self.call_lock=threading.Lock();self.seen=[];self.first_pair=None

    def assert_content(self,value,stage):
        for key,want in self.expected.items():self.assertEqual(value.get(key),want,(stage,key))
        self.seen.append(stage)

    def model(self,messages,tools,**kwargs):
        frozen=kwargs['packet_v2_snapshot'];self.assert_content(frozen,'request')
        if kwargs.get('source_context',{}).get('stage')==store.NARRATIVE_PROFILE:
            return nf.NarrativePG.model(self,messages,tools,**kwargs)
        body=json.loads(messages[1]['content'])
        self.assertTrue(body['background_do_not_answer'])
        if not self.requests:
            self.first_pair=(body['targets'][0]['object_id'],body['targets'][0]['checks'][0]['check_id'])
            self.mode='partial'
        else:self.mode=None
        return fixture.PacketV2PG.model(self,messages,tools,**kwargs)

    def test_frozen_declarations_survive_every_real_consumer_and_json_readback(self):
        cfg=json.loads(self.version['skill_config_json'])
        self.assertEqual(cfg['packet_execution'],self.expected['packet_spec'])
        for key in ('answer_contract','judgement_policy'):
            self.assertEqual(cfg[key],self.content['skill_config'][key])
        self.assertEqual(cfg['material_plan']['fact_preparation'],self.content['skill_config']['material_plan']['fact_preparation'])
        saved=self.http.get('/api/v1/skills/'+self.sid+'/versions')
        self.assertEqual(saved.status_code,200,saved.text)
        version_row=next(v for v in saved.json()['data'] if v['skill_version_id']==self.version_id)
        self.assertEqual(version_row['skill_config']['packet_execution'],self.expected['packet_spec'])
        for key in ('answer_contract','judgement_policy','material_plan','packet_runtime'):
            self.assertEqual(version_row['skill_config'][key],cfg[key],key)
        bind=tables.TableRowAccumulator.bind_items
        qualify=evidence.qualify
        def observe_bind(acc,record_input,version_id):
            self.assert_content(record_input.version['_packet_snapshot'],'admission')
            result=bind(acc,record_input,version_id)
            self.assert_content(acc.item_snapshot['packet_v2'],'bind_items')
            return result
        def observe_qualify(acc,*args,**kwargs):
            self.assert_content(acc.item_snapshot['packet_v2'],'adoption')
            return qualify(acc,*args,**kwargs)
        with patch.object(tables.TableRowAccumulator,'bind_items',observe_bind),patch.object(evidence,'qualify',observe_qualify):
            parent,report,ledger=self.exercise(resume=True)
        self.assertEqual([len(r) for r in self.requests],[6,5])
        self.assertNotIn(self.first_pair,self.requests[1])
        self.assertEqual(len(self.extract_calls),1)
        self.assertEqual(len(self.extract_calls[0]['materials']),1)
        self.assertEqual(self.extract_calls[0]['materials'][0]['text'],'记录明确未发现甲。另记乙。')
        self.assert_content(json.loads(parent['options_json'])['_packet_execution'],'saved_admission')
        self.assert_content(report['coverage_snapshot']['packet_v2'],'saved_report')
        self.assertEqual(report['completion']['expected_pairs'],6)
        self.assertEqual(report['completion']['model_pairs'],6)
        self.assertEqual(report['completion']['uncompleted_pairs'],0)
        for row in ledger:
            resource=json.loads(row['frozen_input_json'])
            self.assertEqual(len(resource['request']['manifest']['target_pairs']),6)
        result=self.http.get('/api/v1/skill-editor/previews/'+parent['run_id'])
        self.assertEqual(result.status_code,200,result.text)
        output=result.json()['output_object'];validate_saved(output)
        self.assert_content(output['coverage_snapshot']['packet_v2'],'history_json')
        self.assertEqual(output,report)
        self.assertTrue({'admission','bind_items','request','adoption','saved_admission','saved_report','history_json'}<=set(self.seen))
        if destination:=os.environ.get('B2_R1_CHAIN_EVIDENCE'):
            from app.services.per_check_packet_contract import digest
            directory=Path(destination)
            directory.mkdir(parents=True,exist_ok=True)
            (directory/'chain-report.json').write_text(json.dumps(output,ensure_ascii=False,indent=2)+'\n')
            receipt=dict(test='R1ContractChainPG',synthetic_schema=self.schema,cleanup='fixture drops private schema after test',
                run_id=parent['run_id'],skill_version_id=self.version_id,model_requests=0,
                frozen_fields=self.expected,field_hashes={k:digest(v) for k,v in self.expected.items()},
                verified_consumers=sorted(set(self.seen)),response_substitutions=dict(preparation=len(self.extract_calls),judgment_pair_counts=[len(r) for r in self.requests]),
                completion=output['completion'],report_sha256=digest(output),history_readback_equal=True)
            (directory/'chain-receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')
