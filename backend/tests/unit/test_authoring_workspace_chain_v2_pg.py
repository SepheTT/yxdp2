"""N-step chain (version 2) through the real workflow executor; only each step child's model work is synthetic."""
from tests.support import test_env  # noqa: F401

import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.core.database import dumps_json, fetch_one, loads_json, utc_now_iso
from app.schemas.auth import CurrentUser
from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_workspace_actions as actions
from app.services import authoring_workspace_service as workspace
from app.services import authoring_workspace_workflow as workflow
from app.services import general_task_service as tasks
from app.services import managed_workflow, workspace_material_binding as bindings
from app.services import workspace_workflow_chain as chains
from app.services import workspace_workflow_material as materials
from app.services import workspace_workflow_result as results
from app.services.common_result_exit_service import submit_result
from app.services.runtime_limits import freeze_version
from app.api.v1 import skill_test
from tests.unit import test_authoring_workspace_chain_pg as base

STEPS = ('先从这份说明书整理出要点。', '再据此写一段给患者的提示。', '再据此把提示改写成三句话。')
TEXT = ''.join(STEPS)


class ChainV2PG(base.ChainExecutionPG):
    """Three private steps: a reader, then two writers each citing only its predecessor's checked text."""

    def setUp(self):
        super().setUp()
        self.manual_unit = False
        self.bad_second = False

    def fake_child(self, conn, *, skill_id, version, general_input, run_id_override, parent_run_id=None,
                   run_purpose='studio_eval', options_override=None, runtime_file_ids=(), **rest):
        if parent_run_id is None or (options_override or {}).get('workflow_node_id') == chains.node(0):
            sealed = super().fake_child(conn, skill_id=skill_id, version=version, general_input=general_input,
                run_id_override=run_id_override, parent_run_id=parent_run_id, run_purpose=run_purpose,
                options_override=options_override, runtime_file_ids=runtime_file_ids, **rest)
            if parent_run_id is not None and self.manual_unit:
                # The reader left its last unit for manual checking (an unreadable part): it is never handed on.
                report = loads_json(conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',
                                                 (sealed['run_id'],)).fetchone()['output_object_json'], {})
                self.manual_cells = list(report['units'][-1]['cells'].values())
            return sealed
        node = options_override['workflow_node_id']
        self.received.append((node, dict(general_input), list(runtime_file_ids)))
        child, options = run_id_override, {}
        bindings.bind_child_material(conn, version, options, run_id=child, user_id=self.user,
            run_purpose=run_purpose, parent_run_id=parent_run_id, node_id=node, object_key='root',
            inputs=general_input, input_files=list(runtime_file_ids))
        handoff = json.loads(general_input[chains.HANDOFF_FIELD])
        basis = (next(iter(handoff['units'][0]['cells'].values())) if 'units' in handoff
                 else handoff['paragraphs'][0]['text'])
        if node == chains.node(1) and self.bad_second:
            basis = '上一步没有交出的编造依据'
        written = {'paragraphs': [{'text': f'{node} 合成段落。', 'basis': basis}]}
        sealed = submit_result(dict(output=json.dumps(written, ensure_ascii=False), output_object=written),
            version=version, original_input=general_input, sources=[], run_id=child)
        conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,status,
            input_text,created_at,parent_run_id,options_json,inputs_json,input_files_json,output,output_object_json,
            trace_json,skill_version_snapshot_json) VALUES(%s,%s,%s,%s,%s,'success','',%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (child, skill_id, version['skill_version_id'], self.user, run_purpose, utc_now_iso(), parent_run_id,
             dumps_json(options), dumps_json(general_input), dumps_json([]), sealed['output'],
             dumps_json(sealed['output_object']), dumps_json(sealed['trace']),
             dumps_json({'_runtime_limits': freeze_version(conn, version)})))
        conn.commit()  # a finished step run persists on its own, as the task runner commits it
        return dict(sealed, run_id=child, status='success', run_purpose=run_purpose)

    def freeze_v2(self, conn):
        identity = dict(user_id=self.user, is_admin=False)
        material = self.workflow_material(conn, materials.CHAIN)
        form = AuthoringFormInput(name='合成三步', authoring_entry={'original_text': TEXT})
        root = workspace.create_workspace(conn, create_request_id=str(uuid4()), adapter_key=None, form=form,
                                          **identity)['form_draft_id']
        conn.commit()

        def action(name, payload, base=None):
            _, ws, _ = workspace._owned(conn, root, self.user)
            return actions.execute_action(conn, root_id=root, action=name, request_id=str(uuid4()),
                expected_workspace_revision=ws['workspace_revision'], base=base, payload=payload, **identity)

        proposal = dict(processing='material', multi_step=True, step_chain=dict(steps=[dict(quote=q) for q in STEPS]))
        with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=proposal):
            view = action('identify', {})['draft']['workspace']
        self.assertEqual(len(view['adapter_view']['steps']), 3)
        action('confirm_workflow_requirements', {'steps': [dict(source='private', columns=['要点']),
                                                           dict(source='private'), dict(source='private')]})
        found = action('inspect_workflow_material', material)['result']
        action('confirm_workflow_material', dict(material, slot='primary', selection_digest=found['selection_digest']))
        self.action_for = action
        return root, material

    def trial(self, conn, root, request=None):
        _, ws, _ = workspace._owned(conn, root, self.user)
        request = request or dict(root_id=root, request_key=str(uuid4()), expected_workspace_revision=ws['workspace_revision'],
                                  purpose='initial')
        actor = CurrentUser(self.user, 'member', '合成作者', 'offline')
        response, run_id = asyncio.run(workspace.start_attempt(conn, actor=actor, **request))
        self.assertEqual(response.status_code, 200)
        return request, run_id

    def preview(self, conn, run_id):
        return skill_test._project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=False)


for name in [name for name in vars(base.ChainExecutionPG) if name.startswith('test_')]:
    setattr(ChainV2PG, name, None)


class ChainV2Behaviour(ChainV2PG):
    def test_three_private_steps_each_hand_on_only_checked_text(self):
        with self.connection() as conn:
            root, _ = self.freeze_v2(conn)
            request, run_id = self.trial(conn, root)
            delivered = self.deliver_workflow(conn, run_id, '')
            version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (delivered.version,))
            requirements = bindings.declaration(version)['requirements']
            self.assertTrue(chains.is_v2(requirements))
            self.assertEqual([step['node'] for step in chains.steps(requirements)], ['step_1', 'step_2', 'step_3'])
            self.assertTrue(chains.matches(loads_json(version['compiled_dsl_json'], {}), requirements))
            nodes = [node for node, _, _ in self.received]
            self.assertEqual(nodes, ['step_1', 'step_2', 'step_3'])
            step3 = json.loads(self.received[-1][1][chains.HANDOFF_FIELD])
            self.assertEqual([item['text'] for item in step3['paragraphs']], ['step_2 合成段落。'])
            report = self.preview(conn, run_id)['workspace_result']['report']
            self.assertEqual(report['kind'], chains.PROFILE_V2)
            self.assertEqual([step['state'] for step in report['steps']], ['complete', 'complete', 'complete'])
            self.assertTrue(all(':' in ref for ref in report['sources']))

    def test_a_paragraph_not_found_in_the_previous_step_stops_later_steps_with_a_reason(self):
        self.bad_second = True
        with self.connection() as conn:
            root, _ = self.freeze_v2(conn)
            _, run_id = self.trial(conn, root)
            from app.services.general_workflow_v2_runtime import WorkflowV2RunError
            try:
                self.deliver_workflow(conn, run_id, '')
            except (AssertionError, WorkflowV2RunError):
                pass
            conn.commit()
            conn.execute("UPDATE general_runs SET status='failed',error_text=%s WHERE run_id=%s",
                         ('workflow_skill_source_invalid: 该步骤的结果无法核对', run_id))
            conn.commit()
            self.assertEqual([node for node, _, _ in self.received], ['step_1', 'step_2'])
            report = self.preview(conn, run_id)['workspace_result']['report']
            states = [step['state'] for step in report['steps']]
            self.assertEqual(states[:2], ['complete', 'incomplete'])
            self.assertEqual(states[2], 'not_delivered')
            self.assertTrue(any('第二步没有可核对的结果' in gap for gap in report['steps'][2]['gaps']))

    def test_reader_units_left_for_manual_checking_are_not_handed_on(self):
        self.manual_unit = True
        real = results._first_step_view

        def last_unit_manual(first):
            report = first['output_object']
            report['units'][-1] = dict(report['units'][-1], state='manual_required')
            return real(first)

        with self.connection() as conn, patch.object(results, '_first_step_view', side_effect=last_unit_manual):
            root, _ = self.freeze_v2(conn)
            _, run_id = self.trial(conn, root)
            self.deliver_workflow(conn, run_id, '')
            handed = json.loads(next(inputs for node, inputs, _ in self.received if node == 'step_2')[chains.HANDOFF_FIELD])
            texts = json.dumps(handed, ensure_ascii=False)
            self.assertTrue(handed['units'])
            for cell in self.manual_cells:
                self.assertNotIn(cell, texts)

    def test_revision_reuses_every_step_before_the_first_changed_or_marked_one(self):
        with self.connection() as conn:
            root, _ = self.freeze_v2(conn)
            request, run_id = self.trial(conn, root)
            self.deliver_workflow(conn, run_id, '')
            preview = self.preview(conn, run_id)
            workspace._advance(conn, root, request['request_key'], preview, user_id=self.user, is_admin=False)
            conn.commit()
            _, ws, _ = workspace._owned(conn, root, self.user)
            previous = workspace._attempt_for_run(ws, run_id)
            version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (previous['version_id'],))
            requirements = bindings.declaration(version)['requirements']
            changed = json.loads(json.dumps(requirements))
            changed['steps'][2]['text'] = STEPS[2] + '要口语化。'
            plan = workflow.plan_revision(conn, ws, previous, source_fields={'workspace_material': {'requirements': changed}},
                                          user_id=self.user, is_admin=False)
            self.assertEqual(list(plan['reuse']), ['step_1', 'step_2'])
            self.assertIn('沿用第一步、第二步已核对的结果，从第三步起重新执行', workflow.project_revision_plan(plan)['message'])
            marked = workflow.plan_revision(conn, ws, previous, source_fields={
                'workspace_material': {'requirements': requirements},
                'retry_marked_units': [results.chain_unit_id('step_2')]}, user_id=self.user, is_admin=False)
            self.assertEqual(list(marked['reuse']), ['step_1'])
            whole = workflow.plan_revision(conn, ws, previous, source_fields={
                'workspace_material': {'requirements': requirements}, 'retry_all_objects': True},
                user_id=self.user, is_admin=False)
            self.assertEqual(whole['execution_scope'], 'full')

    def test_unreadable_first_step_says_why_and_a_running_chain_is_not_reported_as_failed(self):
        with self.connection() as conn:
            root, _ = self.freeze_v2(conn)
            _, run_id = self.trial(conn, root)
            conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s", (run_id,))
            conn.commit()
            report = self.preview(conn, run_id)['workspace_result']['report']
            self.assertEqual([step['state'] for step in report['steps']], ['running', 'running', 'running'])
            self.assertFalse(any(step['gaps'] for step in report['steps']))
            self.deliver_workflow(conn, run_id, '')
            child = conn.execute("""SELECT run_id FROM general_runs WHERE parent_run_id=%s
                AND NULLIF(options_json,'')::jsonb->%s->>'node_id'='step_1'""",
                (run_id, bindings.STEP_KEY)).fetchone()
            self.assertIsNotNone(child)
            conn.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s', ('{}', child['run_id']))
            conn.commit()
            report = self.preview(conn, run_id)['workspace_result']['report']
            first = report['steps'][0]
            self.assertEqual(first['state'], 'unavailable')
            self.assertTrue(any(gap.startswith('第一步结果无法核对：') and '重新试跑' in gap for gap in first['gaps']))
            self.assertEqual(report['steps'][1]['state'], 'not_delivered')
            # Each step is still a markable unit, so the author can revise from the result.
            units = workflow.project_preview(run_id, self.preview(conn, run_id))
            self.assertIn(results.chain_unit_id('step_1'), [unit['unit_id'] for unit in units])


class ChainV2ReadGate(ChainV2PG):
    def test_a_step_that_no_longer_verifies_closes_raw_exits_and_the_projection_names_it(self):
        from app.services.workspace_material_binding import WORKSPACE_STEP_UNAVAILABLE
        with self.connection() as conn:
            root, _ = self.freeze_v2(conn)
            _, run_id = self.trial(conn, root)
            self.deliver_workflow(conn, run_id, '')
        owner = self.client()
        path = f'/api/v1/skill-runs/{run_id}'
        self.assertEqual(owner.get(path).status_code, 200)
        with self.connection() as conn:
            child = conn.execute(f"""SELECT run_id,options_json FROM general_runs WHERE parent_run_id=%s
                AND NULLIF(options_json,'')::jsonb->'{bindings.STEP_KEY}'->>'node_id'='step_2'""", (run_id,)).fetchone()
            options = loads_json(child['options_json'], {})
            options[bindings.STEP_KEY]['selection'] = dict(options[bindings.STEP_KEY]['selection'], item_hash='0' * 64)
            conn.execute('UPDATE general_runs SET options_json=%s WHERE run_id=%s', (dumps_json(options), child['run_id']))
            conn.commit()
        for suffix in ('', '/result-view', '/result-view/export', '/item-reviews'):
            with self.subTest(exit=suffix):
                response = owner.get(path + suffix)
                self.assertNotEqual(response.status_code, 200, response.text[:200])
                self.assertNotIn('step_2 合成段落', response.text)
        self.assertIn(WORKSPACE_STEP_UNAVAILABLE, owner.get(path).text)
        # Every GET route that reads one run (path or query run id, every feature on), as member and admin.
        from tests.unit import test_authoring_workspace_read_gate_pg as gate
        for who, role in ((self.user, 'member'), (getattr(self, 'admin', None) or self.user, 'admin')):
            client = gate.route_client(self, who, role)
            codes = gate.probe(client, gate.run_routes(client.app), run_id)
            for route, (code, text) in codes.items():
                with self.subTest(role=role, route=route):
                    self.assertNotEqual(code, 500, text[:200])
                    self.assertNotIn('step_2 合成段落', text)
                    self.assertNotIn('step_3 合成段落', text)
            served = gate.served_after_withdrawal(self, codes)
            self.assertEqual(served, ['/api/v1/skill-editor/previews/{run_id}'], role)
        preview = owner.get(f'/api/v1/skill-editor/previews/{run_id}')
        self.assertEqual(preview.status_code, 200, preview.text[:200])
        steps = preview.json()['workspace_result']['report']['steps']
        self.assertEqual([step['state'] for step in steps], ['complete', 'unavailable', 'not_delivered'])
        self.assertNotIn('step_2 合成段落', preview.text)


class ChainV2ReadCost(ChainV2PG):
    def test_one_page_or_preview_opens_the_bound_material_once_per_file(self):
        """E3: a page re-checked the main file once per step claim and exit (24 opens); now once per file."""
        from app.services import authoring_form_service as forms, ordinary_file_material as files
        with self.connection() as conn:
            root, _ = self.freeze_v2(conn)
            request, run_id = self.trial(conn, root)
            self.deliver_workflow(conn, run_id, '')
            workspace._advance(conn, root, request['request_key'], self.preview(conn, run_id), user_id=self.user, is_admin=False)
            conn.commit()
            opened = []
            real = files.open_material

            def counted(*args, **kwargs):
                opened.append(kwargs.get('file_id'))
                return real(*args, **kwargs)

            with patch.object(files, 'open_material', side_effect=counted):
                forms.get_form(conn, form_draft_id=root, user_id=self.user, is_admin=False)
                page = len(opened)
                opened.clear()
                report = self.preview(conn, run_id)['workspace_result']['report']
            self.assertLessEqual(page, 2)
            self.assertLessEqual(len(opened), 2)
            self.assertEqual([step['state'] for step in report['steps']], ['complete', 'complete', 'complete'])


class ChainV2ObjectKinds(ChainV2PG):
    """Zero-model replay: the same three-step chain over a drug label, a charge note and a lab report."""
    FILES = {
        '用药说明书': '合成药品说明书：每日一次，每次 20mg。\n\n孕妇慎用。',
        '医保收费': '合成收费说明：检查费 120 元。\n\n材料费按次收取。',
        '检验报告': '合成检验报告：血钾 5.9 mmol/L。\n\n肌酐 88 μmol/L。',
    }

    def test_each_object_kind_runs_and_reads_back_three_checked_steps(self):
        for kind, text in self.FILES.items():
            def material(test, conn, mode, text=text):
                return {'file_id': test.asset('replay.txt', (text + uuid4().hex[:4]).encode())}

            with self.subTest(kind=kind), patch.object(type(self), 'workflow_material', material), self.connection() as conn:
                self.received = []
                root, _ = self.freeze_v2(conn)
                _, run_id = self.trial(conn, root)
                self.deliver_workflow(conn, run_id, '')
                report = self.preview(conn, run_id)['workspace_result']['report']
                self.assertEqual([step['state'] for step in report['steps']], ['complete', 'complete', 'complete'])
                handed = json.loads(next(inputs for node, inputs, _ in self.received if node == 'step_2')[chains.HANDOFF_FIELD])
                self.assertIn(text.split('：')[1][:4], json.dumps(handed, ensure_ascii=False))


class ChainV2Units(unittest.TestCase):
    """Published step admission and check_items source routing (check_items_contract.py:601-655)."""

    def test_which_published_results_a_chain_can_hand_on(self):
        def row(contract=None, declared=None):
            meta = {'form_source': {'workspace_material': declared}} if declared else {}
            return dict(output_schema_json=json.dumps({'result_contract': contract} if contract else {}),
                        authoring_meta_json=json.dumps(meta))
        self.assertEqual(workflow.chain_result_kind(row({'schema_version': 'check_items/v1', 'kind': 'text_report'})),
                         chains.CHECK_ITEMS)
        for kind in ('table_review_report', 'patient_record_report'):
            self.assertIsNone(workflow.chain_result_kind(row({'schema_version': 'check_items/v1', 'kind': kind})))
        # A plain or author-shape result cannot be re-verified now: not a chain step at all.
        self.assertIsNone(workflow.chain_result_kind(row()))
        self.assertIsNone(workflow.chain_result_kind(row({'kind': 'json'})))

    def check_items_child(self, basis):
        report = {'items': [{'check_label': '剂量', 'conclusion': '有问题', 'reason': '超量',
                             'evidence_floor_verdict': '已核对依据', 'basis': basis}]}
        return dict(run_id='child', skill_version_id='v1', output=None, output_object_json=json.dumps(report),
                    trace_json='{}', status='success')

    def view(self, basis, upstream='上一步交出：每日三次 40mg。', readable=True):
        from app.services.general_workflow_v2_service import DependencyUnavailable

        def readable_document(self, doc_id):
            if not readable:
                raise DependencyUnavailable('workflow_knowledge_unreadable', doc_id)
            return {}

        child = self.check_items_child(basis)
        with patch('app.services.common_result_exit_service.adopt_child_result',
                   side_effect=lambda result, **_: result), \
                patch('app.services.general_workflow_v2_service.DbDependencyResolver._readable_document', readable_document):
            return results._check_items_view(None, child, upstream, user_id='reader')

    def test_check_items_sources_are_routed_as_the_contract_authorizes_them(self):
        object_quote = dict(role='object_original', quote='每日三次 40mg', source_ref='o1')
        rule = dict(role='local_rule_original', quote='单次不超过 20mg', skill_version_id='v1', source_ref='r1')
        package = dict(role='reference_original', quote='说明书：一日 20mg', channel='read_drug_label', source_ref='p1')
        own_rules = dict(role='reference_original', quote='技能规则原文', document_id='skill_rule:v1', source_ref='s1')
        document = dict(role='reference_original', quote='指南原文', document_id='doc-1', source_ref='d1')
        from app.services.tool_runtime.reference_data_tools import REFERENCE_DATA_TOOLS
        if 'read_drug_label' not in REFERENCE_DATA_TOOLS:
            package['channel'] = next(iter(REFERENCE_DATA_TOOLS))
        view = self.view([object_quote, rule, package, own_rules, document])
        self.assertEqual(view['state'], 'complete')
        self.assertEqual(view['handoff']['items'][0]['quotes'],
                         ['每日三次 40mg', '单次不超过 20mg', package['quote'], '技能规则原文', '指南原文'])
        failures = {
            'workspace_chain_object_quote_missing': ([dict(object_quote, quote='上一步没有交出的原文')], True),
            'workspace_chain_source_unsupported': ([dict(rule, skill_version_id='another')], True),
            'workspace_chain_reference_unreadable': ([document], False),
            'workspace_chain_source_unsupported ': ([dict(role='reference_original', quote='无来源')], True),
        }
        for code, (basis, readable) in failures.items():
            with self.subTest(code=code.strip()), self.assertRaisesRegex(ValueError, code.strip()):
                self.view(basis, readable=readable)


class ChainClarification(base.ChainExecutionPG):
    """B2: an answer to the host's own question is context, never a new uncovered requirement."""

    def test_answering_the_hosts_question_identifies_the_same_chain(self):
        """The walkthrough case: the host asked, the author appended the answer, the answer was then refused."""
        first = '先从这份说明书整理出用法要点。再据此写一段给患者的提示。'
        answer = '材料就是上面选的这份说明书，提示写给住院患者。'
        quotes = ['先从这份说明书整理出用法要点。', '再据此写一段给患者的提示。']
        identity = dict(user_id=self.user, is_admin=False)
        with self.connection() as conn:
            form = AuthoringFormInput(name='合成串联', authoring_entry={'original_text': first})
            root = workspace.create_workspace(conn, create_request_id=str(uuid4()), adapter_key=None, form=form,
                                              **identity)['form_draft_id']
            conn.commit()

            def identify(proposal):
                _, ws, _ = workspace._owned(conn, root, self.user)
                with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=proposal):
                    return actions.execute_action(conn, root_id=root, action='identify', request_id=str(uuid4()),
                        expected_workspace_revision=ws['workspace_revision'], base=None, payload={}, **identity)['draft']['workspace']

            chain = dict(processing='material', multi_step=True, step_chain=dict(steps=[dict(quote=q) for q in quotes]))
            # The understanding call was unsure about the material and the host asked.
            asked = identify(dict(chain, step_chain=dict(steps=[], unsupported_reason='要读哪一份资料？')))
            self.assertEqual(asked['identification']['question'], '要读哪一份资料？')
            # The page appends the answer after a blank line, exactly as NewAuthoringWorkspace.prepare does.
            edited = first + '\n\n' + answer
            _, ws, _ = workspace._owned(conn, root, self.user)
            workspace.update_workspace(conn, root_id=root, expected_workspace_revision=ws['workspace_revision'],
                                       form=AuthoringFormInput(name='合成串联', authoring_entry={'original_text': edited}), **identity)
            conn.commit()
            done = identify(chain)
            self.assertEqual(done['adapter_key'], workflow.KEY, done.get('identification'))
            self.assertEqual(len(done['adapter_view']['steps']), 2)
            # Stable: the answer stays with the last step's words; nothing was dropped.
            self.assertIn(answer, done['adapter_view']['steps'][1]['text'])

    def test_an_appended_answer_is_not_an_uncovered_action(self):
        first = '先从这份说明书整理出用法要点。再据此写一段给患者的提示。'
        identity = dict(user_id=self.user, is_admin=False)
        with self.connection() as conn:
            form = AuthoringFormInput(name='合成串联', authoring_entry={'original_text': first})
            root = workspace.create_workspace(conn, create_request_id=str(uuid4()), adapter_key=None, form=form,
                                              **identity)['form_draft_id']
            conn.commit()

            def identify(quotes, chain_extra=None):
                proposal = dict(processing='material', multi_step=True,
                                step_chain=dict(steps=[dict(quote=q) for q in quotes]))
                _, ws, _ = workspace._owned(conn, root, self.user)
                with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=proposal):
                    return actions.execute_action(conn, root_id=root, action='identify', request_id=str(uuid4()),
                        expected_workspace_revision=ws['workspace_revision'], base=None, payload={}, **identity)['draft']['workspace']

            # The host asks (the model gave only one step).
            asked = identify(['先从这份说明书整理出用法要点。'])
            self.assertIsNotNone(asked.get('identification'))
            answer = '然后第二步就是写给患者的提示。材料就是上面选的这份说明书。'
            edited = first + '\n\n' + answer
            _, ws, _ = workspace._owned(conn, root, self.user)
            workspace.update_workspace(conn, root_id=root, expected_workspace_revision=ws['workspace_revision'],
                                       form=AuthoringFormInput(name='合成串联', authoring_entry={'original_text': edited}), **identity)
            conn.commit()
            # Without the answer marker its "然后…" sentence would be read as an action no step arranges;
            # a model that also quotes the answer as a step does not add a step either.
            for quotes in (['先从这份说明书整理出用法要点。', '再据此写一段给患者的提示。'],
                           ['先从这份说明书整理出用法要点。', '再据此写一段给患者的提示。', '然后第二步就是写给患者的提示。']):
                with self.subTest(quotes=len(quotes)):
                    done = identify(quotes)
                    self.assertEqual(done['adapter_key'], workflow.KEY, done.get('identification'))
                    self.assertEqual(len(done['adapter_view']['steps']), 2)
                    _, ws, _ = workspace._owned(conn, root, self.user)
                    ws.update(adapter_key=None, identification=dict(asked['identification'],
                        answers_from=len(first), asked_digest_from=__import__(
                            'app.services.skill_reference_scope_service', fromlist=['digest']).digest(first)))
                    row = workspace.forms._owned(conn, root, self.user, for_update=True)
                    workspace._write(conn, row, ws)
                    conn.commit()


for name in [name for name in vars(base.ChainExecutionPG) if name.startswith('test_')]:
    setattr(ChainClarification, name, None)
del ChainV2PG


if __name__ == '__main__':
    unittest.main()
