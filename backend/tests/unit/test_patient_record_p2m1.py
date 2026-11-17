"""Phase 2 M1 contracts: no model, no production database."""
from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from app.schemas.auth import CurrentUser
from app.services import patient_record_qa_evidence as evidence
from app.services import patient_record_tools as tools
from app.services import patient_record_access as access


class EvidenceTests(unittest.TestCase):
    def test_partial_row_cannot_skip(self):
        key = ('v', 'p', 'u', 2)
        sources = [{'version_id':'v','parse_run_id':'p','unit_id':'u','row_no':2,
                    'field_spans':{'name':'某药','dose':'10mg'}}]
        self.assertFalse(evidence.table_row_covered(key, ['某药','10mg','qd','9月1日停用'], sources, context_supplied=True))

    def test_complete_row_can_skip(self):
        key = ('v', 'p', 'u', 2)
        sources = [{'version_id':'v','parse_run_id':'p','unit_id':'u','row_no':2,
                    'field_spans':{'name':'某药','dose':'10mg','frequency':'qd','stop':'9月1日停用'}}]
        self.assertTrue(evidence.table_row_covered(key, ['某药','10mg','qd','9月1日停用'], sources, context_supplied=True))
        self.assertFalse(evidence.table_row_covered(key, ['某药'], sources, context_supplied=False))
        self.assertFalse(evidence.table_row_covered(('v','p','u',3), ['某药'], sources, context_supplied=True))
        self.assertFalse(evidence.table_row_covered(('v','p','u',None), ['某药'], sources, context_supplied=True))

    def test_chunk_utf8_token_upper_bound_and_lossless(self):
        value = '中文💊 medicine ' * 4000
        pieces=[]; start=0
        while start < len(value):
            end=tools.chunk_end(value,start)
            self.assertLessEqual(len(value[start:end].encode()),8000)
            self.assertGreater(end,start)
            pieces.append(value[start:end]); start=end
        self.assertEqual(''.join(pieces),value)

    def test_citation_subset_and_run_scope(self):
        record={'source_ref':'s','qa_run_id':'r','returned_to':'a','version_id':'v','parse_run_id':'p',
                'page_no':1,'unit_id':'u','representation':'full_text','start':10,'end':14,'excerpt':'abcd',
                'content_hash':evidence.digest('abcd'),'citation_eligible':True,'returned':True}
        claim={'source_ref':'s','start':11,'end':13,'excerpt':'bc'}
        self.assertTrue(evidence.valid_subset(record,claim,qa_run_id='r',user_id='a'))
        for field, value in [('qa_run_id','other'),('user_id','b')]:
            args={'qa_run_id':'r','user_id':'a',field:value}
            self.assertFalse(evidence.valid_subset(record,claim,**args))
        for forged in [dict(claim,version_id='other'),dict(claim,page_no=2),dict(claim,excerpt='xx'),dict(claim,end=99)]:
            self.assertFalse(evidence.valid_subset(record,forged,qa_run_id='r',user_id='a'))
        self.assertFalse(evidence.valid_subset(dict(record,returned=False),claim,qa_run_id='r',user_id='a'))
        self.assertFalse(evidence.valid_subset(dict(record,citation_eligible=False),claim,qa_run_id='r',user_id='a'))


class SharedAccessTests(unittest.TestCase):
    def test_five_identities(self):
        row={'version_id':'v','uploaded_by':'a'}
        for uid,role,profile,allowed in [('a','member','standard',True),('b','member','standard',False),
                ('admin','admin','standard',True),('a','viewer','standard',True),('a','member','chat_first',False)]:
            user=CurrentUser(uid,role,uid,'test',profile)
            with self.subTest(uid=uid,role=role,profile=profile), patch.object(access,'fetch_one',return_value=row):
                if allowed: self.assertEqual(access.version(None,'v',user),row)
                else:
                    with self.assertRaises(HTTPException): access.version(None,'v',user)

    def test_search_complete_table_and_multiple_pages_with_errors(self):
        unit={'unit_id':'u','page_no':1,'unit_type':'table','full_text':'',
              'table_ref':{'raw_structure':{'html':'<table>'+''.join('<tr><td>药</td></tr>' for _ in range(601))+'</table>'}}}
        pages=[{'page_no':1,'status':'success'},{'page_no':2,'status':'failed'}, {'page_no':3,'status':'success'}]
        def read(*args,**kwargs):
            if args[3]==3: raise HTTPException(409,'corrupt')
            return {'units':[unit],'page':{'quality_grade':'high'}}
        with patch.object(access,'page_content',side_effect=read) as reader:
            result=access.scan_search(None,{}, {},pages,['药','无'])
        self.assertEqual(len(result['items']),601)
        self.assertEqual(len(result['unsearched_pages']),2)
        self.assertEqual(reader.call_count,2)
        self.assertEqual({m['representation'] for m in result['items']},{'table_text'})



class BindingTests(unittest.TestCase):
    def test_chat_shared_kernel_keeps_start_recheck_and_mark_order(self):
        from app.services.patient_record_qa_contract import ToolInput
        ctx=dict(qa_run_id='q',binding_id='b',revision=1,encounter_id='e',version_id='v',parse_run_id='p')
        order=[]
        def start(*args,**kw):order.append('start');return ctx,{},{}
        def kernel(*args):order.append('kernel');return {'status':'complete'}
        def mark(*args):order.append('returned')
        with patch.object(tools.chat,'start_context',side_effect=start) as gate, \
             patch.object(tools,'execute_context_tool',side_effect=kernel), \
             patch.object(evidence,'mark_returned',side_effect=mark):
            result=tools.execute_tool(None,'s',self.user,ToolInput(tool='patient_record_overview',binding_revision=1))
        self.assertEqual(order,['start','kernel','start','returned'])
        self.assertEqual(gate.call_args.args[-1],'q')
        self.assertEqual(result['binding_id'],'b');self.assertEqual(result['binding_revision'],1)
        self.assertNotIn('general_run_id',result)

    def setUp(self):
        from app.services import patient_record_chat
        self.chat=patient_record_chat
        self.user=CurrentUser('a','member','A','test')
        self.bound={'binding_id':'b','session_id':'s','encounter_id':'alias','version_id':'v','revision':1}
        self.version={'version_id':'v','encounter_id':'canonical','status':'active','parse_run_id':'p','revision':1}

    def test_unbound_refuses_before_record_reads(self):
        with patch.object(self.chat,'session_owner',return_value={'session_type':'patient_record'}), patch.object(self.chat,'fetch_one',return_value=None), patch.object(access,'version') as read:
            with self.assertRaises(HTTPException): self.chat.binding(None,'s',self.user)
            read.assert_not_called()

    def test_merged_alias_void_restore_and_forged_membership(self):
        with patch.object(self.chat,'session_owner',return_value={'session_type':'patient_record'}), patch.object(self.chat,'fetch_one',return_value=self.bound), patch.object(access,'encounter',return_value={'encounter_id':'alias'}), patch.object(access,'version',return_value=self.version), patch.object(self.chat.versions,'resolve',return_value='canonical') as resolve:
            self.chat.binding(None,'s',self.user,active=True)
            self.version['status']='voided'
            with self.assertRaises(HTTPException): self.chat.binding(None,'s',self.user,active=True)
            self.chat.binding(None,'s',self.user,active=False)
            self.version['status']='active'
            self.chat.binding(None,'s',self.user,active=True)
            resolve.side_effect=['other','canonical']
            with self.assertRaises(HTTPException): self.chat.binding(None,'s',self.user,active=True)

    def test_binding_only_empty_chat_and_revision(self):
        from app.services.patient_record_qa_contract import BindInput
        request=BindInput(encounter_id='e',version_id='v')
        with patch.object(self.chat,'session_owner',return_value={'session_type':'chat'}), patch.object(self.chat,'fetch_one',return_value={'message_id':'m'}), patch.object(access,'version') as read:
            with self.assertRaises(HTTPException) as error: self.chat.bind(None,'s',self.user,request)
            self.assertEqual(error.exception.detail,'PATIENT_RECORD_NEW_CHAT_REQUIRED'); read.assert_not_called()

    def test_context_rejects_parse_and_page_drift_and_other_run_user(self):
        import json
        self.enterContext(patch.object(self.chat.facts,'validate_frozen')) # tuple validation has real PG coverage
        ctx={**self.bound,'qa_run_id':'r','user_id':'a','parse_run_id':'p','page_manifest':'h','version_revision':1,'generation_id':'g1'}
        with patch.object(self.chat,'binding',return_value=(self.bound,self.version)), patch.object(self.chat.processing,'bound_run',return_value={'parse_run_id':'p'}), patch.object(self.chat,'page_manifest',return_value='h'), patch.object(self.chat,'fetch_one',side_effect=lambda *a:{'context_json':json.dumps(ctx)}):
            self.assertEqual(self.chat.start_context(None,'s',self.user,1,'r')[0]['generation_id'],'g1')
            for key,value in [('parse_run_id','p2'),('page_manifest','changed'),('user_id','b'),('version_id','v2'),('revision',2)]:
                old=ctx[key];ctx[key]=value
                with self.subTest(key=key),self.assertRaises(HTTPException): self.chat.start_context(None,'s',self.user,1,'r')
                ctx[key]=old

    def test_forged_source_and_previous_run_are_rejected(self):
        import json
        ctx={'qa_run_id':'r','version_id':'v','parse_run_id':'p','encounter_id':'e','user_id':'a'}
        with patch.object(evidence,'fetch_one',return_value=None): self.assertIsNone(evidence.lookup(None,ctx,'invented'))
        for extra in [{'qa_run_id':'older'},{'version_id':'v2'},{'returned_to':'b'}]:
            with patch.object(evidence,'fetch_one',return_value={'payload_json':json.dumps({**ctx,'returned_to':'a',**extra})}):
                self.assertIsNone(evidence.lookup(None,ctx,'s'))


class ToolTraversalTests(unittest.TestCase):
    def setUp(self):
        self.ctx={'qa_run_id':'r','generation_id':'g1','version_id':'v','parse_run_id':'p','directory':{'items':[]}}
        from app.services.patient_record_qa_contract import ToolInput
        self.Input=ToolInput

    def test_list_traverses_all_pages_with_one_fixed_generation(self):
        calls=[]
        def listing(conn,version,run,category,**kwargs):
            calls.append(kwargs['generation_id'])
            # The current pointer switches during the traversal.
            version['current_fact_generation_id']='g2'
            page=kwargs['page']; start=(page-1)*200
            return {'items':[{'fields':{'n':n},'sources':[]} for n in range(start,min(start+200,601))],'total':601}
        with patch.object(tools,'metadata',return_value={}),patch.object(tools.facts,'list_facts',side_effect=listing):
            result=tools._patient_record_list_records(None,self.ctx,{'current_fact_generation_id':'g1'},{},self.Input(tool='patient_record_list_records',binding_revision=1,category='diagnosis',cursor=600), 'c')
        self.assertEqual(calls,['g1']*4);self.assertEqual(result['total'],601)
        self.assertEqual(result['items'][0]['fields']['n'],600);self.assertIsNone(result['next_cursor'])

    def test_unavailable_classification_is_not_zero_facts(self):
        with patch.object(tools,'metadata',return_value={}):
            result=tools._patient_record_list_records(None,{**self.ctx,'generation_id':None},{},{},self.Input(tool='patient_record_list_records',binding_revision=1,category='diagnosis'),'c')
        self.assertEqual(result['status'],'classification_unavailable');self.assertIsNone(result['total'])

    def test_overview_uses_real_page_status_constants(self):
        from app.services import patient_record_processing as processing
        self.assertIsInstance(processing.SUCCESS, tuple)
        rows=[{'page_no':1,'status':processing.SUCCESS[0],'quality_grade':'high'},
              {'page_no':2,'status':'failed','quality_grade':'high'},
              {'page_no':3,'status':'pending','quality_grade':'high'}]
        with patch.object(processing,'page_rows',return_value=rows),patch.object(tools.chat,'binding_view',return_value={}),patch.object(tools,'metadata',return_value={}),patch.object(tools.facts,'progress',return_value={}):
            result=tools._patient_record_overview(None,{**self.ctx,'session_id':'s','_user':None},{},{'parse_run_id':'p'},self.Input(tool='patient_record_overview',binding_revision=1),'c')
        self.assertEqual(result['failed_pages'],[2]);self.assertEqual(result['unfinished_pages'],[3])

    def test_full_page_continuation_does_not_hide_other_units(self):
        units=[{'unit_id':'fact','full_text':'已有分类事实','page_no':1},{'unit_id':'rest','full_text':'同页尚未分类内容','page_no':1}]
        saved={}
        def register(conn,ctx,call_id,**fields):
            ref=str(len(saved));saved[ref]={**fields,'source_ref':ref,'excerpt':fields['text'][fields['start']:fields['end']]};return saved[ref]
        with patch.object(access,'page_content',return_value={'page':{'status':'success','quality_grade':'较可靠'},'units':units}),patch.object(evidence,'register',side_effect=register),patch.object(evidence,'lookup',side_effect=lambda conn,ctx,ref:saved.get(ref)):
            one=tools._patient_record_read_original(None,self.ctx,{},{},self.Input(tool='patient_record_read_original',binding_revision=1,page_no=1),'c')
        self.assertEqual([item['text'] for item in one['items']],['已有分类事实','同页尚未分类内容'])
        self.assertIsNone(one['continuation'])

    def test_long_original_reassembles_without_truncation(self):
        text=''.join(f'第{i}行：体温36.5℃\n' for i in range(701)); saved={}
        def register(conn,ctx,call_id,**fields):
            ref=str(len(saved));saved[ref]={**fields,'source_ref':ref};return saved[ref]
        unit={'unit_id':'table','unit_type':'table','full_text':text}
        with patch.object(access,'page_content',return_value={'page':{'status':'success','quality_grade':'较可靠'},'units':[unit]}),patch.object(evidence,'register',side_effect=register),patch.object(evidence,'lookup',side_effect=lambda conn,ctx,ref:saved.get(ref)):
            args=self.Input(tool='patient_record_read_original',binding_revision=1,page_no=1); fragments=[]
            while True:
                result=tools._patient_record_read_original(None,self.ctx,{},{},args,'c');fragments.append(result['items'][0]['text'])
                if not result['continuation']:break
                args=self.Input(tool='patient_record_read_original',binding_revision=1,continuation=result['continuation'])
        self.assertEqual(''.join(fragments),text);self.assertGreater(len(fragments),1)

    def test_read_packs_short_units_and_continues_long_unit_without_duplication(self):
        long='中'*4000
        units=[{'unit_id':'short1','full_text':'甲','page_no':1},
               {'unit_id':'short2','full_text':'乙','page_no':1},
               {'unit_id':'long','full_text':long,'page_no':1},
               {'unit_id':'tail','full_text':'终','page_no':1}]
        saved={}
        def register(conn,ctx,call_id,**fields):
            ref=str(len(saved));saved[ref]={**fields,'source_ref':ref};return saved[ref]
        with patch.object(access,'page_content',return_value={'page':{'status':'success','quality_grade':'high'},'units':units}),patch.object(evidence,'register',side_effect=register),patch.object(evidence,'lookup',side_effect=lambda conn,ctx,ref:saved.get(ref)):
            args=self.Input(tool='patient_record_read_original',binding_revision=1,page_no=1)
            batches=[]
            while True:
                result=tools._patient_record_read_original(None,self.ctx,{},{},args,'c')
                batches.append(result['items'])
                self.assertLessEqual(sum(len(i['text'].encode()) for i in result['items']),8000)
                if not result['continuation']:break
                args=self.Input(tool='patient_record_read_original',binding_revision=1,continuation=result['continuation'])
        self.assertEqual([i['text'] for i in batches[0][:2]],['甲','乙'])
        self.assertEqual(''.join(i['text'] for batch in batches for i in batch),'甲乙'+long+'终')
        self.assertEqual(len(saved),sum(len(batch) for batch in batches))

    def test_search_merges_overlapping_windows_and_counts_hits(self):
        units=[{'unit_id':'u','page_no':1,'full_text':'体温正常，体温复测。'+'x'*100+'体温稳定。','source':{'method':'text_layer'}}]
        def read(*args,**kwargs):
            return {'units':units,'page':{'quality_grade':'high'},'selected_source':'text_layer'}
        result=access.scan_search(None,{}, {},[{'page_no':1,'status':'success'}],['体温'],reader=read,physical=True,merge_windows=True)
        self.assertEqual(result['match_count'],3)
        self.assertEqual(len(result['items']),2)
        self.assertEqual(result['items'][0]['hit_count'],2)
        self.assertEqual(result['items'][0]['snippet']['match'],units[0]['full_text'][:result['items'][0]['match_end']])
        def register(conn,ctx,call_id,**fields):
            return {'source_ref':'source','excerpt':fields['text'][fields['start']-fields['text_start']:fields['end']-fields['text_start']],
                    'start':fields['start'],'end':fields['end']}
        with patch.object(access,'scan_search',return_value=result),patch.object(tools.processing,'page_rows',return_value=[]),patch.object(evidence,'register',side_effect=register):
            output=tools._patient_record_search(None,self.ctx,{}, {'parse_run_id':'p'},
                self.Input(tool='patient_record_search',binding_revision=1,keywords=['体温']),'c')
        self.assertEqual((output['total'],output['match_count']),(2,3))
        self.assertEqual(output['items'][0]['source']['excerpt'],output['items'][0]['snippet']['match'])
        self.assertEqual(output['items'][0]['source']['end'],output['items'][0]['match_end'])

    def test_search_coalesces_same_page_text_across_representations_and_keeps_sources(self):
        phrase='住院医嘱：阿莫西林 500mg 每日两次。'
        units=[{'unit_id':'body','page_no':22,'unit_type':'text','full_text':phrase,'source':{'method':'ocr'}},
               {'unit_id':'table','page_no':22,'unit_type':'table','full_text':'',
                'table_ref':{'raw_structure':{'html':'<table><tr><td>阿莫西林 500mg 每日两次。</td></tr></table>'}},
                'source':{'method':'ocr'}},
               {'unit_id':'copy','page_no':22,'unit_type':'text','full_text':phrase,'source':{'method':'ocr'}},
               {'unit_id':'other','page_no':22,'unit_type':'text','full_text':'另有阿莫西林过敏史。','source':{'method':'ocr'}}]
        def read(*args,**kwargs):
            return {'units':units,'page':{'quality_grade':'较可靠'},'selected_source':'ocr'}
        scanned=access.scan_search(None,{}, {},[{'page_no':22,'status':'success'}],['阿莫西林'],
                                   reader=read,physical=True,merge_windows=True)
        self.assertEqual(scanned['match_count'],4)
        self.assertEqual(len(scanned['items']),2)
        duplicate=next(item for item in scanned['items'] if item['unit_id']=='body')
        self.assertEqual({s['unit_id'] for s in duplicate['matches']},{'body','table','copy'})
        self.assertEqual({s['representation'] for s in duplicate['matches']},{'full_text','table_text'})
        registered=[]
        def register(conn,ctx,call_id,**fields):
            registered.append(fields)
            return {'source_ref':str(len(registered)),'page_no':fields['page_no'],
                    'unit_id':fields['unit_id'],'representation':fields['representation']}
        with patch.object(access,'scan_search',return_value=scanned), \
             patch.object(tools.processing,'page_rows',return_value=[]), \
             patch.object(evidence,'register',side_effect=register):
            output=tools._patient_record_search(None,self.ctx,{}, {'parse_run_id':'p'},
                self.Input(tool='patient_record_search',binding_revision=1,keywords=['阿莫西林']),'c')
        self.assertEqual((output['total'],output['match_count']),(2,4))
        self.assertIn({'body','table','copy'},
                      [{s['unit_id'] for s in item['sources']} for item in output['items']])

    def test_inputs_reject_arbitrary_version_or_identity(self):
        from pydantic import ValidationError
        for extra in [{'version_id':'v2'},{'user_id':'admin'},{'keywords':['x']*25},{'page_size':201}]:
            with self.assertRaises(ValidationError):self.Input(tool='patient_record_search',binding_revision=1,**extra)


class IngressTests(unittest.IsolatedAsyncioTestCase):
    async def test_patient_message_before_pi_and_ordinary_still_checks_pi(self):
        from contextlib import contextmanager
        from app.api.v1 import chat
        from app.schemas.chat import SendMessageRequest
        from app.services.agent_runtime_chat_adapter import AgentChatAdapterError
        from unittest.mock import MagicMock
        user=CurrentUser('a','member','A','test'); conn=MagicMock()
        @contextmanager
        def connection():yield conn
        with patch.object(chat,'get_conn',connection),patch.object(chat,'_require_session_owner',return_value={'session_type':'patient_record'}),patch('app.services.auth_service.get_user_by_id',return_value={'role':'member'}),patch('app.services.patient_record_chat.direct_message',return_value={'message_id':'m','content':'原始记录','result':{'qa_run_id':'r'}}) as direct,patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready',side_effect=AssertionError('pi must not be called')) as pi:
            result=await chat.api_send_message('s',SendMessageRequest(content='概况',client_message_id='x',patient_record_operation={'tool':'patient_record_overview','binding_revision':1}),MagicMock(),user)
            output=''.join([part async for part in result.body_iterator]);self.assertIn('patient_record_result',output);pi.assert_not_called();direct.assert_called_once()
        with patch.object(chat,'get_conn',connection),patch.object(chat,'_require_session_owner',return_value={'session_type':'chat','runtime_kind':'pi_v1'}),patch('app.services.auth_service.get_user_by_id',return_value={'role':'member'}),patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready',side_effect=HTTPException(503,'pi closed')) as pi:
            with self.assertRaises(HTTPException):await chat.api_send_message('s',SendMessageRequest(content='ordinary',client_message_id='y'),MagicMock(),user)
            pi.assert_called_once()

    async def test_patient_session_creation_does_not_use_pi(self):
        from contextlib import contextmanager
        from unittest.mock import MagicMock
        from app.api.v1 import chat
        from app.schemas.chat import CreateSessionRequest
        @contextmanager
        def connection():yield MagicMock()
        with patch.object(chat,'get_conn',connection),patch.object(chat,'create_session',return_value={'session_type':'patient_record'}) as create,patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready',side_effect=AssertionError('pi')):
            result=chat.api_create_session(CreateSessionRequest(session_type='patient_record'),CurrentUser('a','viewer','A','test'))
            self.assertEqual(result['session_type'],'patient_record');self.assertEqual(create.call_args.kwargs['runtime_kind'],'legacy')


class PublicToolGateTests(unittest.TestCase):
    def test_all_four_public_tools_enforce_binding(self):
        from app.services import patient_record_chat
        for name in ('overview','list_records','search','read_original'):
            with self.subTest(tool=name),patch.object(patient_record_chat,'start_context',side_effect=HTTPException(409,'unbound')) as gate:
                with self.assertRaises(HTTPException):getattr(tools,'patient_record_'+name)(None,'s',CurrentUser('a','member','A','test'),binding_revision=1)
                gate.assert_called_once()

    def test_shared_parse_binding_uses_authorized_version(self):
        from app.services import patient_record_processing
        with patch.object(access,'version',return_value={'version_id':'v'}) as authorized,patch.object(patient_record_processing,'bound_run',return_value={'parse_run_id':'p'}) as run:
            self.assertEqual(access.parse_binding(None,'v',CurrentUser('a','member','A','test'),'p'),({'version_id':'v'},{'parse_run_id':'p'}))
            authorized.assert_called_once();run.assert_called_once_with(None,{'version_id':'v'},'p')


class AdditionalSourceTests(unittest.TestCase):
    def test_only_returned_sources_are_activated(self):
        source={'source_ref':'s','tool_call_id':'c','qa_run_id':'r','returned_to':'a','returned':False}
        excluded={'source_ref':'old','tool_call_id':'other','qa_run_id':'r','returned_to':'a','returned':False}
        with patch.object(evidence,'execute') as db:
            evidence.mark_returned(None,{'qa_run_id':'r','user_id':'a'},'c',{'items':[{'source':source},excluded]})
            self.assertEqual(db.call_args.args[2],('r','s','c','a'))
            self.assertIn("payload_json::jsonb->>'tool_call_id'=%s",db.call_args.args[1])
            self.assertIn("payload_json::jsonb->>'returned_to'=%s",db.call_args.args[1])
        self.assertTrue(source['returned']);self.assertFalse(excluded['returned'])

    def test_table_header_is_exact_not_inferred(self):
        unit={'table_ref':{'raw_structure':{'html':'<table><tr><th>项目</th><th>时间</th></tr><tr><td>药</td><td>9月1日</td></tr></table>'}}}
        self.assertEqual(tools.table_header(unit,'项目 时间\n药 9月1日','table_text'),'项目 时间')
        self.assertEqual(tools.table_header(unit,'项目 时间\n药 9月1日','full_text'),'')
        self.assertEqual(tools.table_header({**unit,'structure_defect':True},'项目 时间','table_text'),'')


class PaginationTests(unittest.TestCase):
    def test_search_all_cursors_cover_601_matches(self):
        from app.services.patient_record_qa_contract import ToolInput
        matches=[{'unit_id':'u','page_no':n//300+1,'representation':'full_text',
                  'match_start':n,'match_end':n+1,'snippet':{'before':'','match':'药','after':''},
                  'quality_grade':'较可靠','keyword':'药'} for n in range(601)]
        ctx={'directory':{'items':[]}}
        with patch.object(access,'scan_search',return_value={'items':matches,'match_count':601,'unsearched_pages':[]}),patch.object(tools.processing,'page_rows',return_value=[]),patch.object(evidence,'register',return_value={'source_ref':'s'}):
            cursor=0;seen=[]
            while True:
                result=tools._patient_record_search(None,ctx,{}, {'parse_run_id':'p'},ToolInput(tool='patient_record_search',binding_revision=1,keywords=['药'],cursor=cursor),'c')
                self.assertLessEqual(len(result['items']),100);self.assertEqual(result['total'],601)
                seen.extend(item['match_start'] for item in result['items'])
                cursor=result['next_cursor']
                if cursor is None:break
        self.assertEqual(seen,list(range(601)))

    def test_unbind_keeps_row_and_increments_revision(self):
        from app.services import patient_record_chat
        user=CurrentUser('a','member','A','test')
        with patch.object(patient_record_chat,'session_owner'),patch.object(patient_record_chat,'binding',return_value=({'binding_id':'b','revision':1},{})),patch.object(patient_record_chat,'fetch_one',return_value=None),patch.object(patient_record_chat,'execute') as execute:
            self.assertEqual(patient_record_chat.unbind(None,'s',user,1),{'unbound':True,'revision':2})
            self.assertIn('revision=revision+1',execute.call_args.args[1])


class PhysicalRepresentationTests(unittest.TestCase):
    def test_native_table_search_does_not_search_structural_coordinates(self):
        import json
        from app.services import patient_record_search
        raw={'bbox':[99999,0,1,2],'rows':[['名称','时间']]+[['药',str(i)] for i in range(701)]}
        unit={'unit_type':'table','unit_id':'u','page_no':1,'full_text':json.dumps(raw),'table_ref':{'raw_structure':raw}}
        self.assertEqual(patient_record_search.find_matches([unit],'99999',physical=True),[])
        self.assertEqual(len(patient_record_search.find_matches([unit],'药',physical=True)),701)
        self.assertIn('药 700',patient_record_search.physical_text(unit,'table_text'))


if __name__=='__main__':unittest.main()
