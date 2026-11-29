"""Exercise saved-workspace provenance and exact managed workflow reservations."""
from tests.support import test_env  # noqa: F401

from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app.core.config import get_settings
from app.core.database import fetch_one
from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.services import authoring_workspace_actions as actions
from app.services import authoring_workspace_service as workspace
from app.services import authoring_workspace_workflow as workflow
from app.services import managed_workflow, workspace_workflow_material as materials
from app.services.authoring_workspace_identity import version_root
from tests.unit import test_authoring_form_compile_pg as fixture


class FixedWorkflowWorkspacePG(TestCase):
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection

    def setUp(self):
        fixture.FormCompilePGTests.setUp(self)
        self.enterContext(patch.object(workspace, 'get_settings',
            return_value=replace(get_settings(), feature_authoring_workspace_writes=True)))

    def test_section_selection_creates_one_exact_private_step(self):
        selection = dict(kind=materials.SECTIONS, manifest={'file_id': str(uuid4())}, page_gaps=[],
            objects=[dict(item_key='page-one', pages=[1], section_path=[], gaps=[])])
        text = '对同一份资料逐段整理。栏目：原文、页码。'
        form = AuthoringFormInput(name='整理试跑', authoring_entry=AuthoringEntry(original_text=text))
        proposal = dict(name=form.name, processing='document', multi_step=False,
            material_organization=dict(kind='document_parts', quote='逐段整理'))
        actor = dict(user_id=self.user, is_admin=True)
        with self.connection() as conn, patch.object(materials, 'section_selection', return_value=selection):
            draft = workspace.create_workspace(conn, create_request_id=str(uuid4()), adapter_key=None, form=form, **actor)
            root = draft['form_draft_id']

            def action(name, revision, payload):
                return actions.execute_action(conn, root_id=root, action=name, request_id=str(uuid4()),
                    expected_workspace_revision=revision, base=None, payload=payload, **actor)

            with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=proposal):
                identified = action('identify', 0, {})
            self.assertEqual(identified['draft']['workspace']['adapter_key'], workflow.KEY)
            action('confirm_workflow_requirements', 1, dict(columns=['原文', '页码']))
            args = dict(file_id=selection['manifest']['file_id'])
            preview = action('inspect_workflow_material', 2, args)['result']
            action('confirm_workflow_material', 2, dict(**args, slot='primary',
                selection_digest=preview['selection_digest']))
            key = str(uuid4())
            reserved = workspace.reserve_attempt(conn, root_id=root, request_key=key,
                expected_workspace_revision=3, purpose='initial', **actor)
            applied = workspace._prepare_version(conn, root, key, reserved, **actor)
            version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (applied['version_id'],))
            graph, steps = managed_workflow.validate_frozen(conn, version, user_id=self.user)
            self.assertEqual(len(steps), 1)
            self.assertTrue(graph['frozen_dependencies']['skills']['organize']['workspace_step'])
            self.assertEqual(str(version_root(conn, version)['form_draft_id']), root)

    def test_section_subset_uses_source_order_and_rejects_stale_or_duplicate_identifiers(self):
        source = dict(manifest={'file_id': 'file'}, page_gaps=[{'page_no': 3}], objects=[
            {'item_key': 'first'}, {'item_key': 'second'}, {'item_key': 'third'}])
        with patch.object(materials.sections, 'select_document', return_value=source):
            selection = materials.section_selection(None, 'file', user_id=self.user,
                                                    item_keys=['third', 'first'])
            self.assertEqual(selection['selected_item_keys'], ['first', 'third'])
            self.assertEqual(selection['original_object_count'], 3)
            self.assertEqual(selection['page_gaps'], [{'page_no': 3}])
            self.assertEqual(materials.read_selection(None, selection, user_id=self.user), selection)
            for keys in (['first', 'first'], ['stale']):
                with self.subTest(keys=keys), self.assertRaises(ValueError):
                    materials.section_selection(None, 'file', user_id=self.user, item_keys=keys)

    def test_shared_revision_affects_every_selected_object_and_the_aggregate(self):
        for kind, steps in ((materials.SECTIONS, ['整理', '合并']), (materials.RECORDS, ['检查', '汇总'])):
            selection = dict(kind=kind, objects=[dict(item_key='first'), dict(item_key='second')])
            with self.subTest(kind=kind), patch.object(workflow, '_selection', return_value=selection):
                plan = workflow.plan_revision(None, {}, {'material': {}}, source_fields={'changed': True},
                                              user_id=self.user, is_admin=False)
                shown = workflow.project_revision_plan(plan)
                self.assertEqual(plan['execution_scope'], 'full')
                self.assertEqual(shown['object_positions'], [1, 2])
                self.assertEqual(shown['steps'], steps)
                self.assertEqual([item['key'] for item in plan['objects']], ['first', 'second'])

    def test_mark_only_reruns_one_object_and_reuses_only_verified_neighbours(self):
        from app.services import workspace_workflow_result as result

        previous = dict(run_id='previous', material={})
        receipt = dict(parent_run_id='original', child_run_id='second-run', result_hash='saved')
        for kind in (materials.SECTIONS, materials.RECORDS):
            selection = dict(kind=kind, objects=[dict(item_key='first'), dict(item_key='second'), dict(item_key='third')])
            changed = dict(retry_marked_units=[result.unit_id(kind, 'first')])
            with self.subTest(kind=kind), patch.object(workflow, '_selection', return_value=selection), \
                    patch.object(result, 'reusable_objects', return_value={'first': receipt, 'second': receipt}):
                plan = workflow.plan_revision(None, {}, previous, source_fields=changed, user_id=self.user, is_admin=False)
                self.assertEqual(plan['execution_scope'], 'partial')
                self.assertEqual(plan['reuse'], {'second': receipt})
                self.assertEqual(workflow.project_revision_plan(plan)['object_positions'], [1, 3])

    def test_standalone_legacy_section_form_is_read_only_at_each_write_entry(self):
        from app.services import authoring_form_compile_service as compile, authoring_form_service as forms
        from app.services.document_section_organize import require_legacy_creation_slot

        form = AuthoringFormInput(name='已保存的逐段草稿', processing='document', purpose='逐段整理')
        actor = dict(user_id=self.user, is_admin=False)
        with self.connection() as conn:
            historical = forms.create_form(conn, create_request_id=str(uuid4()), form=form, _workflow_child=True, **actor)
            draft_id = historical['form_draft_id']
            read = forms.get_form(conn, form_draft_id=draft_id, **actor)
            self.assertTrue(read['legacy_authoring_read_only'])
            self.assertEqual(read['form']['purpose'], '逐段整理')
            args = dict(form_draft_id=draft_id, expected_revision=read['revision'], **actor)
            for method, options in ((forms.update_form, {'form': form}),
                                    (forms.switch_creation_route, {'route': 'single'}),
                                    (compile.prepare_form, {}),
                                    (compile.generate_form, {'prepared_hash': '', 'checks_review_hash': ''})):
                with self.subTest(method=method.__name__), self.assertRaisesRegex(ValueError, 'legacy_authoring_read_only'):
                    method(conn, **args, **options)
            with self.assertRaisesRegex(ValueError, 'legacy_authoring_read_only'):
                require_legacy_creation_slot(conn, {'form_source': {'form_draft_id': draft_id}}, user_id=self.user)

    def test_batch_recognition_owns_encounter_batch_even_if_intent_is_checking_or_writing(self):
        from app.services import authoring_workspace_checking as checking
        from app.services import authoring_workspace_writing as writing

        text = '逐份读病历。汇总完成数。'
        form = AuthoringFormInput(name='病历批量', authoring_entry=AuthoringEntry(original_text=text))
        base = dict(name=form.name, processing='encounter', multi_step=False,
                    batch_plan=dict(object_kind='encounter', child_query='逐份读病历。', summary_requirement='汇总完成数。'))
        for kind in ('checking', 'writing'):
            proposal = {**base, 'task_intent': {'kind': kind}}
            with self.subTest(kind=kind):
                self.assertIsNone(checking.identify(form, proposal))
                self.assertIsNone(writing.identify(form, proposal))
                self.assertEqual(workflow.identify(form, proposal)[1]['adapter_draft']['kind'], materials.RECORDS)

    def test_record_selection_uses_the_same_structure_identity_as_queued_binding(self):
        resource = {'encounter_id': str(uuid4()), 'version_id': str(uuid4())}
        record = dict(revision=1, file_id='synthetic', file_sha256='sha')
        parse = dict(parse_run_id='parse')
        directory = dict(items=[dict(document_id='frozen-structure:item')])
        generation = dict(generation_id='generated', structure_id='frozen-structure')
        with patch.object(materials.records, 'authorized_version', return_value=(record, parse)), \
                patch.object(materials.structures, 'directory', return_value=directory), \
                patch.object(materials.facts, 'current_selection', return_value={'generation': generation}), \
                patch.object(materials.records.chat, 'page_manifest', return_value=[]):
            saved = materials._record_identity(None, resource, None)
        self.assertEqual(saved['structure_id'], generation['structure_id'])
        self.assertEqual(saved['facts_generation_id'], generation['generation_id'])
