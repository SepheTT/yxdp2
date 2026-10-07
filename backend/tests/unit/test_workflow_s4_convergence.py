"""S4 offline: admission, compatibility, sealed result rendering and file gates."""
from tests.support import test_env  # noqa: F401
import copy
import threading
import unittest
from concurrent.futures import Future
from io import BytesIO
from unittest.mock import patch
from openpyxl import Workbook, load_workbook
from app.services.workflow_item_dispatch import ItemTask, dispatch_items
from app.services.general_workflow_v2_registry import authoring_node_issues, AUTHORABLE_NODE_TYPES, build_safe_node_catalog
from app.services.general_workflow_v2_service import validate_general_workflow_v2_definition
from app.services.user_table_review import definition
from app.services.batch_export_presentation import append_row, finish_workbook, EXCEL_CELL_LIMIT, append_audit_scope


class DispatchTests(unittest.TestCase):
    def dispatch(self, rows, **overrides):
        started, persisted = [], []
        def start(index, pool):
            started.append(index)
            future = Future()
            future.set_result('failed' if index == 1 else 'success')
            return ItemTask(index, None, future)
        def observe(task, stopping=False):
            persisted.append((task.key, task.future.result()))
            return True
        args = dict(concurrency=1, start=start, observe=observe, cancel=lambda *args: None,
                    check=lambda: None, poll_seconds=0, grace_seconds=0)
        args.update(overrides)
        dispatch_items(rows, **args)
        return started, persisted

    def test_middle_failure_does_not_stop_later_items(self):
        started, persisted = self.dispatch(range(3))
        self.assertEqual(started, [0, 1, 2])
        self.assertEqual(persisted, [(0, 'success'), (1, 'failed'), (2, 'success')])

    def test_cancel_before_admission_starts_nothing(self):
        started = []
        def check(): raise RuntimeError('cancelled')
        with self.assertRaisesRegex(RuntimeError, 'cancelled'):
            self.dispatch(range(3), check=check, start=lambda i,p: started.append(i))
        self.assertEqual(started, [])

    def test_cancel_signals_every_active_child_and_never_refills(self):
        started, signals = [], []
        def start(i,p):
            started.append(i)
            return ItemTask(i, None, Future())
        def check():
            if len(started) == 2: raise RuntimeError('cancelled')
        with self.assertRaisesRegex(RuntimeError, 'cancelled'):
            self.dispatch(range(5), concurrency=2, start=start, check=check,
                          observe=lambda *a:False, cancel=lambda t,expired:signals.append(t.key))
        self.assertEqual(started, [0,1])
        self.assertEqual(signals, [0,1])

    def test_timeout_leaves_noncooperating_child_unfinished_and_continues(self):
        child = Future(); states = {0:'running',1:'running'}; started=[]; signals=[]
        def start(i,p):
            started.append(i)
            return ItemTask(i, None, child, started_at=0)
        self.dispatch(range(2), start=start, observe=lambda *a:False,
                      cancel=lambda t,expired:signals.append((t.key,expired)), timeout_seconds=0)
        self.assertEqual(started,[0,1]);self.assertFalse(child.done())
        self.assertEqual(states,{0:'running',1:'running'})
        self.assertEqual(signals,[(0,True),(1,True)])

    def test_control_failure_stops_admission_and_cancels_siblings(self):
        started=[]; signals=[]
        def start(i,p):
            started.append(i); return ItemTask(i,None,Future())
        def observe(t,stopping=False):
            if stopping:return False
            raise RuntimeError('persistence failed')
        with self.assertRaisesRegex(RuntimeError,'persistence failed'):
            self.dispatch(range(4),concurrency=2,start=start,observe=observe,
                          cancel=lambda t,expired:signals.append(t.key))
        self.assertEqual(started,[0,1]);self.assertEqual(signals,[0,1])

    def test_successes_are_skipped_without_a_new_attempt(self):
        frozen = {0:dict(status='success',version='v1',attempt=1),1:dict(status='failed',version='v1',attempt=1)}
        def start(i,p):
            if frozen[i]['status']=='success': return None
            frozen[i]['attempt']+=1
            future=Future();future.set_result(None)
            return ItemTask(i,None,future)
        self.dispatch(range(2),start=start,observe=lambda *a:True)
        self.assertEqual(frozen[0],dict(status='success',version='v1',attempt=1))
        self.assertEqual(frozen[1]['version'],'v1');self.assertEqual(frozen[1]['attempt'],2)


class AuthoringTests(unittest.TestCase):
    def test_call_skill_table_is_authorable_legacy_execution_stays_valid(self):
        graph=definition('按用户要求处理',reviewer={'skill_id':'child','skill_version_id':'exact-v1'})
        self.assertEqual(authoring_node_issues(graph),[])
        self.assertEqual(validate_general_workflow_v2_definition(workflow_definition=graph,for_authoring=True)[0],'pass')
        legacy=definition('历史说明')
        self.assertEqual(validate_general_workflow_v2_definition(workflow_definition=legacy)[0],'pass')
        status,issues,_=validate_general_workflow_v2_definition(workflow_definition=legacy,for_authoring=True)
        self.assertEqual(status,'error')
        self.assertTrue(any(i.code=='workflow_legacy_node_read_only' for i in issues))

    def test_recursive_gate_blocks_direct_models_retrieval_and_writes(self):
        for kind in ('llm','knowledge_retrieval','grounded_structure_extract','external_action'):
            graph={'nodes':[{'id':'loop','type':'iteration','config':{'body':{'nodes':[{'id':'child','type':kind,'config':{}}]}}}]}
            self.assertEqual(authoring_node_issues(graph)[0][0],'child')

    def test_catalog_retains_render_contracts_but_disables_old_selection(self):
        catalog=build_safe_node_catalog()
        self.assertEqual({n['type'] for n in catalog['nodes'] if n['selectable']},AUTHORABLE_NODE_TYPES)
        self.assertIn('llm',{n['type'] for n in catalog['nodes']})

    def test_fixed_ppi_nodes_cannot_be_saved_as_new(self):
        from app.services.ppi_review_workflow import fixed_definition
        self.assertTrue(authoring_node_issues(fixed_definition(['doc'])))


class ExportTests(unittest.TestCase):
    def test_long_cells_have_internal_links_and_recoverable_full_content(self):
        book=Workbook(); value='长'*(EXCEL_CELL_LIMIT+100)
        append_row(book.active,['理由']);append_row(book.active,[value])
        saved=load_workbook(BytesIO(finish_workbook(book)))
        cell=saved.active['A2']
        self.assertEqual(len(cell.value),EXCEL_CELL_LIMIT)
        self.assertEqual(cell.hyperlink.target,"#'完整内容'!D2")
        self.assertEqual(''.join(r[3] for r in list(saved['完整内容'].values)[1:]),value)

    def test_scope_and_tools_are_rendered_without_changing_projection(self):
        book=Workbook();projection=dict(status='failed',unfinished=True,run_id='parent',items=[dict(item_index=0,
            execution_status='pending',unfinished_scope=['尚未读取资料'],tool_calls=[dict(tool='search_skill_kb',args={'query':'药名'},returned_hits=[dict(doc_title='指南',page_no=3)])],report_url='/skill-runs/child')])
        old=copy.deepcopy(projection)
        append_audit_scope(book,projection)
        saved=load_workbook(BytesIO(finish_workbook(book)))
        self.assertEqual(projection,old)
        self.assertEqual(saved['未完成范围']['B2'].value,'待处理')
        self.assertEqual(saved['工具与引用']['E2'].value,'《指南》第3页')
        self.assertEqual(saved['未完成范围']['E2'].hyperlink.target,'/skill-runs/child')
