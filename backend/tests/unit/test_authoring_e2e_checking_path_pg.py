"""Record checking: describe -> requirements -> sample scope -> trial -> final check -> publish -> formal run.

Real workspace actions, bridge scope preview, packet v2 execution, publish proof
and reader projection. Only the scope suggestion and the packet answers (model
calls) are replaced. The reference package adapter is synthetic and registered
by this test only; it marks its windows as a hospital-confirmed source.
"""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import hashlib
from io import BytesIO
from zipfile import ZipFile
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.services import authoring_light as light
from app.services import authoring_workspace_checking as checking
from app.services import authoring_workspace_service as workspace_service
from app.services import general_authoring_service as apply_owner
from app.services import packet_v2_contract as packet
from app.services import reference_lookup as lookup
from tests.support.authoring_bridge import answers
from tests.support.authoring_e2e_path import AuthoringPathPG, Responder
from tests.support.packet_v2 import CAPACITY, ROUTE, version

TEXT = '逐条检查本次住院每条用药记录的使用依据和使用时长。'
SUGGESTION = dict(processing='encounter', name='用药记录检查', multi_step=False,
                  task_intent={'kind': 'checking'}, sections={'purpose': TEXT})
OK, ISSUE = '符合本项要求', '需要处理'
RESTRICTED = '本项使用了受限资料'


class HospitalStandard:
    """A keyed standard table whose entries are hospital-confirmed sources with a library review entry."""
    key, label, version = 'e2e-standard', '合成标准表', 'v1'

    def __init__(self, entries, file_id):
        self.entries, self.file_id = entries, file_id

    def describe(self):
        return dict(label=self.label, mode_label='按名称查' + self.label,
                    parameters=[dict(key='name', label='名称', required=True)], sections=['用法'])

    def available(self, conn=None, actor=None):
        return True

    def identity(self):
        return dict(package_version=self.version, sqlite_sha256=hashlib.sha256(b'v1').hexdigest(),
                    manifest_hash=hashlib.sha256(self.key.encode()).hexdigest())

    def bindings_for(self, source_id):
        return {'name': 'drug_name'}

    def required_tools(self):
        return ()

    def normalize(self, fields, bindings):
        return lookup.normalized(fields, bindings, required=('name',))

    def reason_text(self, reasons):
        return '标准表里没有找到这一项；不能据此认定没有相关规定。' if reasons else ''

    def review_entry(self, values):
        return dict(label='去标准表核对', href=f'/library?file_id={self.file_id}&reference_source=1')

    def receipt_current(self, receipt):
        return receipt.document_id.startswith(f'refpkg:{self.key}:{self.version}:')

    def lookup(self, ctx, values, sections):
        text = self.entries.get(values['name'])
        if text is None:
            return dict(windows=[], reasons=['not_listed'], notice=self.reason_text(['not_listed']), selection={})
        receipt = ctx.registry.mint(document_id=f'refpkg:{self.key}:{self.version}:{values["name"]}',
            document_name=f'{self.label} · {values["name"]}', usage='citation', runtime_owner='tool_runtime',
            locator_kind='chunk', chunk_id=f'{values["name"]}#用法', excerpt=text,
            evidence_text_hash=hashlib.sha256(text.encode()).hexdigest(), origin_run_id=ctx.registry.run_id,
            channel=lookup.CHANNEL, delivery_window=(0, len(text)))
        return dict(windows=[dict(source_ref=receipt.source_ref, text=text, section='用法',
            title=f'{self.label} · {values["name"]}', level_text='本院已确认', provider='hospital',
            review_entry=dict(label='查看原文', href=f'/library?file_id={self.file_id}&reference_source=1'))],
            reasons=[], selection={})


class CheckingPathPG(AuthoringPathPG, unittest.TestCase):
    def setUp(self):
        super().setUp()
        config = packet.RuntimeConfig.model_validate(version()['skill_config']['packet_runtime']).model_dump()
        defaults = {key: config.get(key) for key in packet.GenerationDefaults.model_fields}
        defaults['narrative_preparation'] = {
            key: config['narrative_preparation'].get(key) for key in packet.NarrativeConfig.model_fields}
        route = SimpleNamespace(**ROUTE, model_capacity={**CAPACITY, 'packet_v2': {
            **CAPACITY['packet_v2'], 'authoring_defaults': defaults}})
        self.enterContext(patch('app.services.llm_registry_service.resolve_provider_for_exact_task_route', return_value=route))
        self.enterContext(patch('app.services.llm_registry_service.resolve_provider_for_model_name', return_value=route))
        self.enterContext(patch.object(apply_owner, '_runtime_model_ready', return_value=True))

    # Steps an author clicks, shared by every checking path.
    def walk_to_trial(self, standards=None, label=OK, reason='合成理由', check_material_options=None,
                      configure_report=None, recommendation='', text=TEXT, suggestion=SUGGESTION, quotes=None, columns=True):
        record = self.mda_record()
        path = self.path(text, suggestion=suggestion)
        path.identify()
        self.assertEqual(path.workspace['adapter_key'], checking.KEY)
        a = answers('medication')
        a['C8'].update(mode='independent', rule='')
        if standards:
            a['C3']['standards'] = standards(a)
        path.act('save_requirements', dict(answers=list(a.values()), confirmed=list(light.ORDER),
                                           independent=True, display_accepted=True, quotes=quotes or {}))
        options = path.act('material_options', {})
        if check_material_options:
            check_material_options(options)
        confirmation = self.scope(path, 'MEDICATION', columns=columns)
        path.act('select_sample', dict(version_id=record['version_id']))
        restored = path.reload()
        self.assertEqual(restored['adapter_view']['sample']['version_id'], record['version_id'])
        self.assertFalse(restored['adapter_view']['ready'])
        self.assertNotIn('primary', restored['materials'])
        confirmation['target']['sample_version_ids'] = [restored['adapter_view']['sample']['version_id']]
        preview = path.act('preview_scope', dict(sample_version_id=record['version_id'], confirmation=confirmation))
        self.assertEqual(preview['object_count'], 2)
        path.act('confirm_material', dict(confirmation=confirmation))
        self.assertIs(path.workspace['adapter_view'].get('ready'), True)
        self.assertNotIn('sample', path.workspace['adapter_view'])
        if configure_report:
            configure_report(path)
        trial = path.trial(Responder(self.packet_answers(label, reason, recommendation)))
        self.assertEqual(trial['status'], 'success', trial.get('error_text'))
        return path, record, trial

    def scope(self, path, source_id, *, base=None, columns=True):
        """The scope suggestion is a model call: replace it with the author's own range."""
        from app.services import authoring_runtime_bridge as bridge
        from app.services import authoring_target_scope as target_owner

        def advice(conn, checkpoint, capabilities, **kwargs):
            return target_owner.proposal(checkpoint, capabilities, dict(status='suggested', source_id=source_id,
                field_values={}, author_quote=bridge.core_answers(checkpoint)['C2']['range'], unsupported_conditions=[],
                nonmatching_policy='retain_unrecognized', nonmatching_author_quote=None))

        with patch.object(target_owner, 'make_suggestion', side_effect=advice):
            suggested = path.act('suggest_scope', {}, base=base)
        c = deepcopy(suggested['suggestions'])
        c['columns'] = (c['columns'] or [dict(id=bridge.stable_id('column', a['id']), title=a['label'] + '相关记载',
            purpose='整理与' + a['label'] + '有关的记载。', aspect_ids=[a['id']]) for a in suggested['aspects']]) if columns else []
        c.update(background_source_ids=[], background_mode='all',
                 label_categories=dict(ok='no_concern', issue='issue', manual='manual_required'), object_unit='source_row')
        return c

    def test_p0_self_edit_reads_frozen_author_text_and_real_compiled_check_instruction(self):
        from app.services import authoring_workspace_service as workspace

        old = answers('medication')['C3']['standards'][0]['method']
        new = '逐条保留所用依据的原始出处。'
        text = TEXT + '\n' + old
        name = 'P0-病历检查自写读回'
        path, record, first = self.walk_to_trial(text=text, suggestion=dict(SUGGESTION, name=name))
        base = path.workspace['current']
        view = path.workspace['views'][base['run_id']]
        with self.connection() as conn:
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                   (base['version_id'],)).fetchone()
            check_id = next(key for key, (_, instruction) in checking.self_edit_instructions(conn, version, set()).items()
                            if old in instruction)
        unit = next(item for item in view['units'] if item['unit_id'].endswith(':' + check_id))
        mark_id = str(uuid4())
        path.update(feedback_run_id=base['run_id'], marks=[dict(mark_id=mark_id, run_id=base['run_id'],
            unit_id=unit['unit_id'], unit_digest=unit['unit_digest'], text='明确保留出处')])
        target, = path.act('self_edit_options', dict(mark_id=mark_id), base=base)
        self.assertEqual(target['key'], check_id)
        anchor = next(item['id'] for item in target['anchors'] if item['text'] == old)
        path.update(feedback_run_id=base['run_id'], choices=[dict(mark_id=mark_id, choice='self',
            operation='replace', target=check_id, anchor_id=anchor, self_text=new, base_version_id=base['version_id'])])
        path.act('open_revision', {}, base=base)
        revised_answers = [q['answer'] for group in path.workspace['adapter_view']['groups'] for q in group['questions']]
        by_key = {answer['key']: answer for answer in revised_answers}
        by_key['C3']['standards'][0]['method'] = new
        path.act('save_requirements', dict(answers=revised_answers, confirmed=list(light.ORDER),
            retain_aspect_ids=[item['id'] for item in by_key['C1']['aspects']],
            independent=True, display_accepted=True), base=base)
        confirmed = self.scope(path, 'MEDICATION', base=base)
        confirmed['target']['sample_version_ids'] = [record['version_id']]
        path.act('select_sample', dict(version_id=record['version_id']), base=base)
        path.act('preview_scope', dict(sample_version_id=record['version_id'], confirmation=confirmed), base=base)
        path.act('confirm_material', dict(confirmation=confirmed), base=base)
        request = dict(request_key=str(uuid4()), expected_workspace_revision=path.workspace['workspace_revision'],
            purpose='revision', base_version_id=base['version_id'], base_run_id=base['run_id'])
        url = f'/api/v1/general-authoring/forms/{path.root}/workspace'
        receipt = path.ok(path.member.post(url + '/revision-preview', json=request))
        place, = receipt['edits']
        self.assertTrue(place['landed'], place)
        self.assertEqual(place['body']['quote'], new)
        self.assertEqual(place['instruction']['quote'], new)
        with self.connection() as conn:
            _, ws, _ = workspace._owned(conn, path.root, self.user)
            attempt = ws['attempts'][request['request_key']]
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                   (receipt['version_id'],)).fetchone()
            self.assertFalse(version['is_published'])
            form, _ = workspace._exact_source(conn, ws, attempt, user_id=self.user, is_admin=False)
            self.assertEqual(form.authoring_entry.original_text, TEXT + '\n' + new)
            self.assertGreaterEqual(version['logic_notes'].count(new), 2)
            instruction = checking.self_edit_instructions(conn, version, {check_id})[check_id][1]
            self.assertIn(new, instruction)
        responder = Responder(self.packet_answers(OK, '合成依据'))
        with path.model(responder):
            trial = path.member.post(url + '/runs', json=request)
        self.assertEqual(trial.status_code, 200, trial.text[:1000])
        self.assertEqual(trial.headers['X-Run-Id'], receipt['run_id'])
        preview = path.ok(path.member.get(f'/api/v1/skill-editor/previews/{receipt["run_id"]}'))
        self.assertEqual(preview['status'], 'success')
        if os.environ.get('YXDP2_SELF_EDIT_PRINT_RECEIPT') == '1':
            print(json.dumps(dict(name=name, root_id=path.root, check_id=check_id,
                baseline_status=first['status'], revised_status=preview['status'], external_model_calls=0,
                compiled_prompt_occurrences=version['logic_notes'].count(new), **receipt), ensure_ascii=False), flush=True)

    def revise_one_sentence(self, new='逐条保留所用依据的原始出处。', edits=((0, 'replace', None),), columns=False):
        """Trial, then edit C3 sentences through results' feedback and open the revision.

        edits: (standard index, operation, placement); the C3 quote holds both methods.
        """
        methods = [s['method'] for s in answers('medication')['C3']['standards']]
        old = methods[0]
        path, record, _ = self.walk_to_trial(text=TEXT + '\n' + '\n'.join(methods), quotes=dict(C3='\n'.join(methods)), columns=columns)
        base = path.workspace['current']
        view = path.workspace['views'][base['run_id']]
        with self.connection() as conn:
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                   (base['version_id'],)).fetchone()
            instructions = checking.self_edit_instructions(conn, version, set()).items()
        marks, choices = [], []
        for index, operation, placement in edits:
            check_id = next(key for key, (_, instruction) in instructions if methods[index] in instruction)
            unit = next(item for item in view['units'] if item['unit_id'].endswith(':' + check_id))
            mark_id = str(uuid4())
            marks.append(dict(mark_id=mark_id, run_id=base['run_id'], unit_id=unit['unit_id'],
                              unit_digest=unit['unit_digest'], text='明确保留出处'))
            path.update(feedback_run_id=base['run_id'], marks=marks)
            target = next(t for t in path.act('self_edit_options', dict(mark_id=mark_id), base=base) if t['key'] == check_id)
            anchor = next(item['id'] for item in target['anchors'] if item['text'] == methods[index])
            choices.append(dict(mark_id=mark_id, choice='self', operation=operation, target=check_id, anchor_id=anchor,
                                self_text=new if not choices else '第二条依据另行核对。', base_version_id=base['version_id'],
                                **({'placement': placement} if placement else {})))
        path.update(feedback_run_id=base['run_id'], choices=choices)
        with self.connection() as conn:
            _, ws, _ = workspace_service._owned(conn, path.root, self.user)
            source = next(a['source_draft_id'] for a in ws['attempts'].values() if a['run_id'] == base['run_id'])
            before = conn.execute('SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',
                                  (source,)).fetchone()['generation_json']['runtime_bridge']['confirmation']
        path.act('open_revision', {}, base=base)
        return path, record, base, before, old, new

    def confirm_all(self, path, base, edit=None, confirmed=light.ORDER):
        revised = [q['answer'] for q in self.questions(path.workspace['adapter_view'])]
        if edit:
            edit({a['key']: a for a in revised})
        aspects = next(a for a in revised if a['key'] == 'C1')['aspects']
        return path.act('save_requirements', dict(answers=revised, confirmed=list(confirmed),
            retain_aspect_ids=[a['id'] for a in aspects], independent=True, display_accepted=True,
            quotes={q['answer']['key']: q['original_quote'] for q in self.questions(path.workspace['adapter_view'])
                    if q.get('original_quote')}), base=base)

    @staticmethod
    def questions(view):
        return [q for group in view['groups'] for q in group['questions']]

    def test_revising_one_sentence_keeps_other_confirmations_and_trial_choices(self):
        from app.services import authoring_target_scope as target_owner
        path, record, base, before, old, new = self.revise_one_sentence()
        view = path.workspace['adapter_view']
        pending = [q['answer']['key'] for q in self.questions(view) if not q['confirmed']]
        self.assertEqual(pending, ['C3'])
        self.assertEqual(view['revision_changes'], [dict(key='C3', title='判断标准', before=old, after=new)])
        c3 = next(q['answer'] for q in self.questions(view) if q['answer']['key'] == 'C3')
        self.assertEqual(c3['standards'][0]['method'], new)
        self.assertEqual(path.reload()['adapter_view']['groups'], view['groups'])
        # One click: confirm the changed item with the answers as shown. No scope model call, no sample re-pick.
        with patch.object(target_owner, 'make_suggestion', side_effect=AssertionError('no model call')):
            self.confirm_all(path, base)
        restored = path.reload()['adapter_view']
        self.assertIs(restored['ready'], True)
        self.assertIsNone(restored.get('material_notice'))
        after = restored['material_options']['confirmation']
        for key in ('background_source_ids', 'background_mode', 'label_categories', 'columns', 'object_unit'):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual({k: v for k, v in after['target'].items() if k != 'scope_proposal_hash'},
                         {k: v for k, v in before['target'].items() if k != 'scope_proposal_hash'})
        self.assertEqual(after['target']['sample_version_ids'], [record['version_id']])
        request = dict(request_key=str(uuid4()), expected_workspace_revision=path.workspace['workspace_revision'],
            purpose='revision', base_version_id=base['version_id'], base_run_id=base['run_id'])
        url = f'/api/v1/general-authoring/forms/{path.root}/workspace'
        receipt = path.ok(path.member.post(url + '/revision-preview', json=request))
        self.assertEqual(receipt['edits'][0]['instruction']['quote'], new)
        with path.model(Responder(self.packet_answers(OK, '合成依据'))):
            trial = path.member.post(url + '/runs', json=request)
        self.assertEqual(trial.status_code, 200, trial.text[:1000])
        preview = path.ok(path.member.get(f'/api/v1/skill-editor/previews/{receipt["run_id"]}'))
        self.assertEqual(preview['status'], 'success')

    def test_revision_that_changes_material_inputs_or_sample_asks_to_check_trial_choices_again(self):
        from app.services import authoring_runtime_bridge as bridge

        def words(a):
            label = a['C10']['labels'][0]
            label.update(word='需要紧急处理', meaning='发现紧急问题')

        cases = dict(
            # Review P1-1: appending a limit keeps the old scope quote matching.
            scope=lambda a: a['C2'].update(range=a['C2']['range'] + '只检查首次记录。'),
            words=words,  # Review P1-2: same label id, different word and meaning.
            background=lambda a: a['C4'].update(facts='只使用护理记录作背景。'),  # Review P1-3.
            sample=None)
        for case, edit in cases.items():
            with self.subTest(case=case):
                path, record, base, before, _, _ = self.revise_one_sentence()
                read = bridge.read_sample

                def changed(*args, **kwargs):
                    rows = read(*args, **kwargs)
                    return dict(rows, identity='changed-' + str(rows['identity']))
                with patch.object(bridge, 'read_sample', side_effect=changed if case == 'sample' else read):
                    self.confirm_all(path, base, edit)
                view = path.reload()['adapter_view']
                self.assertFalse(view.get('ready'))
                self.assertIn('需要重新核对', view['material_notice'])
                kept = view['material_options']['confirmation']
                self.assertEqual(kept['label_categories'], before['label_categories'])
                self.assertEqual(kept['target']['sample_version_ids'], [record['version_id']])

    def test_append_or_several_edits_go_back_to_the_full_form(self):
        # Review P1-5: an append carries the original's span; two edits are a batch, not one item.
        for label, edits in (('append', ((0, 'append', 'line'),)),
                             ('two edits', ((0, 'replace', None), (1, 'replace', None)))):
            with self.subTest(label):
                path, *_ = self.revise_one_sentence(edits=edits)
                view = path.workspace['adapter_view']
                self.assertEqual([q['answer']['key'] for q in self.questions(view) if q['confirmed']], [])
                self.assertEqual(view['revision_changes'], [])

    def test_reconfirmed_choices_are_the_baseline_for_the_next_save(self):
        # Review P1-6: a later save must not restore the trial's choices over the author's new confirmation.
        path, record, base, before, _, _ = self.revise_one_sentence()
        self.confirm_all(path, base)
        confirmation = deepcopy(path.workspace['adapter_view']['material_options']['confirmation'])
        confirmation['label_categories'] = {**confirmation['label_categories'], 'ok': 'manual_required'}
        path.act('preview_scope', dict(sample_version_id=record['version_id'], confirmation=confirmation), base=base)
        path.act('confirm_material', dict(confirmation=confirmation), base=base)
        self.confirm_all(path, base, lambda a: a['C7'].update(enough=a['C7']['enough'] + '日期写法不统一时按信息不足处理。'))
        view = path.reload()['adapter_view']
        self.assertIs(view['ready'], True)
        self.assertEqual(view['material_options']['confirmation']['label_categories']['ok'], 'manual_required')

    def test_column_bound_to_the_edited_standard_goes_back_to_the_full_form_and_asks_to_recheck(self):
        # Review r2 P1-3: a course-note column bound to this aspect may read any part of its standard.
        path, record, base, before, old, new = self.revise_one_sentence(columns=True)
        view = path.workspace['adapter_view']
        self.assertEqual([q['answer']['key'] for q in self.questions(view) if q['confirmed']], [])
        self.confirm_all(path, base, lambda a: a['C3']['standards'][0].update(method=new))
        view = path.reload()['adapter_view']
        # Full-form path as before the fix: no trial choice is carried, the author confirms them again.
        self.assertFalse(view.get('ready'))
        self.assertFalse(view['material_options']['confirmation_current'])
        self.assertIsNone(view['material_options']['confirmation'])

    def test_after_a_recheck_request_the_trial_choices_are_not_carried_back(self):
        # Review r2 P1-6: change C2 (re-check asked), then restore it; the trial's mapping must not return.
        path, record, base, before, _, _ = self.revise_one_sentence()
        self.confirm_all(path, base)
        confirmation = deepcopy(path.workspace['adapter_view']['material_options']['confirmation'])
        confirmation['label_categories'] = {**confirmation['label_categories'], 'ok': 'manual_required'}
        path.act('preview_scope', dict(sample_version_id=record['version_id'], confirmation=confirmation), base=base)
        path.act('confirm_material', dict(confirmation=confirmation), base=base)
        scope = next(q['answer'] for q in self.questions(path.workspace['adapter_view']) if q['answer']['key'] == 'C2')
        original_range = scope['range']
        self.confirm_all(path, base, lambda a: a['C2'].update(range=original_range + '只检查首次记录。'))
        self.assertFalse(path.reload()['adapter_view'].get('ready'))
        self.confirm_all(path, base, lambda a: a['C2'].update(range=original_range))
        view = path.reload()['adapter_view']
        self.assertFalse(view.get('ready'))
        self.assertIn('需要重新核对', view['material_notice'])
        self.assertEqual(view['material_options']['confirmation']['label_categories']['ok'], 'manual_required')

    def test_unticking_and_reticking_does_not_bring_back_the_trial_choices(self):
        # Review r3 P1-6: a save with an item unticked drops the checkpoint; ticking it again must not
        # re-read the trial's choices. They are carried once per revision, on its first save only.
        path, record, base, before, _, _ = self.revise_one_sentence()
        self.confirm_all(path, base)
        confirmation = deepcopy(path.workspace['adapter_view']['material_options']['confirmation'])
        confirmation['label_categories'] = {**confirmation['label_categories'], 'ok': 'manual_required'}
        path.act('preview_scope', dict(sample_version_id=record['version_id'], confirmation=confirmation), base=base)
        path.act('confirm_material', dict(confirmation=confirmation), base=base)
        self.confirm_all(path, base, confirmed=[key for key in light.ORDER if key != 'C2'])
        self.confirm_all(path, base)
        view = path.reload()['adapter_view']
        self.assertFalse(view.get('ready'))
        kept = view['material_options']['confirmation']
        self.assertTrue(kept is None or kept['label_categories']['ok'] == 'manual_required')

    def packet_answers(self, label=OK, reason='合成理由', recommendation=''):
        """A packet model answering every requested pair, citing the target original and any standard window."""
        def reply(messages, tools, **kwargs):
            from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
            budget = ACTIVE_TOOL_LOOP_BUDGET.get()
            if budget is not None:
                budget.reserve_attempt(budget.payload(messages, tools, kwargs))
                budget.input_sent(messages)
            body = json.loads(messages[1]['content'])
            standards = [m for m in body.get('materials', []) if m.get('kind') == 'reference']
            items = []
            for target in body['targets']:
                material = next(m for m in body['target_materials'] if target['object_id'] in m['object_ids'])
                for check in target['checks']:
                    basis = [dict(ref=material['ref'], role='object_original', quote=material['text'])]
                    basis += [dict(ref=m['ref'], role='reference_original', quote=m['text']) for m in standards
                              if target['object_id'] in (m.get('object_ids') or [])
                              and check['check_id'] in (m.get('check_ids') or [])]
                    items.append(dict(object_id=target['object_id'], check_id=check['check_id'], label=label,
                        scope_code='applicable', reason=reason if not standards or len(basis) > 1 else '合成理由',
                        recommendation=recommendation, basis=basis))
            return dict(content=json.dumps({'items': items}, ensure_ascii=False), finish_reason='stop',
                        usage=dict(prompt_tokens=100, completion_tokens=100))
        return reply

    def record_field(self, path):
        with self.connection() as conn:
            schema = conn.execute('SELECT input_schema_json FROM skill_versions WHERE skill_version_id=%s',
                                  (path.version_id,)).fetchone()['input_schema_json']
        return next(f['key'] for f in json.loads(schema)['fields'] if f['type'] == 'encounter')

    def package_standards(self, entries, adapter_type=HospitalStandard):
        """Register the hospital standard table and declare it as the standard of the first aspect."""
        with self.connection() as conn:
            file_id, doc_id = self.reference_file(conn)
        adapter = adapter_type(entries, file_id)
        self.standard_file_id = file_id
        self.standard_doc_id = doc_id
        lookup.register(adapter)
        self.addCleanup(lookup.unregister, adapter.key)

        def standards(a):
            first, second = a['C3']['standards']
            return [dict(first, mode='package', parts=[], file_ids=[], note='', method='与查到的用法不符算问题',
                         package=dict(adapter=adapter.key, sections=['用法'])), second]
        return standards

    def test_own_standard_main_path_reaches_publish_formal_run_and_export(self):
        path, record, trial = self.walk_to_trial()
        self.assertEqual(trial['result_completion']['state'], 'complete')
        self.assertTrue(trial['model_usage']['tokens'] > 0)
        self.assert_reader_clean(trial['workspace_result'], where='checking trial result')
        ws = path.reload()
        self.assertEqual(ws['current']['run_id'], trial['run_id'])
        self.assertTrue(ws['review_eligible'])
        self.assertIsNone(ws['review_blocked_reason'])
        mark_id = str(uuid4())
        unit = ws['views'][trial['run_id']]['units'][0]
        ws = path.update(feedback_run_id=trial['run_id'], marks=[dict(
            mark_id=mark_id, run_id=trial['run_id'], unit_id=unit['unit_id'],
            unit_digest=unit['unit_digest'], text='B1-作者待核')])
        fact = ws['feedback'][trial['run_id']]['facts'][mark_id]
        item = fact['items'][0]
        ws = path.update(feedback_run_id=trial['run_id'], review_choice=dict(
            mark_id=mark_id, route='materials', item_key=item['key'],
            material_note=dict(action='scope', text=' B1-核对合成材料第2页 ')))
        saved_note = path.reload()['feedback'][trial['run_id']]['review_choices'][mark_id]['material_note']
        self.assertEqual(saved_note, dict(action='scope', text='B1-核对合成材料第2页'))
        feedback, = [entry for row in ws['review_loop']['review_items']
                     for entry in row['feedback'] if entry['mark_id'] == mark_id]
        self.assertEqual(feedback['material_note'], saved_note)
        self.assertNotIn('states', ws['review_loop'])
        repeated = path.trial(Responder(self.packet_answers()), purpose='repeat', base=trial)
        ws = path.reload()
        repeat_id = repeated['run_id']
        repeat_mark = str(uuid4())
        unit = ws['views'][repeat_id]['units'][0]
        ws = path.update(feedback_run_id=repeat_id, marks=[dict(
            mark_id=repeat_mark, run_id=repeat_id, unit_id=unit['unit_id'],
            unit_digest=unit['unit_digest'], text='B1-复跑独有待人工')])
        item = ws['feedback'][repeat_id]['facts'][repeat_mark]['items'][0]
        ws = path.update(feedback_run_id=repeat_id, review_choice=dict(
            mark_id=repeat_mark, route='execution', item_key=item['key']))
        manual, = [row for row in ws['review_loop']['review_items'] if 'execution' in row['review_reasons']]
        origin, = [origin for origin in manual['feedback'] if origin['mark_id'] == repeat_mark]
        self.assertEqual(origin['run_id'], repeat_id)
        self.assertEqual(origin['trial_purpose'], 'repeat')
        self.assertEqual(origin['version_number'], 1)
        self.assertEqual(origin['text'], 'B1-复跑独有待人工')
        submitted = ws['review_loop']['review_items']
        path.update(review_run_id=repeat_id)
        version = trial['skill_version_id']
        readiness_path = f'/api/v1/skills/{trial["skill_id"]}/versions/{version}/workspace-review-readiness'

        def readiness():
            return path.ok(path.admin.get(readiness_path))

        ready = readiness()
        self.assertTrue(ready['ready'], ready)
        self.assertEqual(ready['run_id'], repeat_id)
        self.assertIn(manual, ready['review_items'])
        self.assertEqual(ready['review_items'], submitted)
        self.assertEqual(ready['limits'], [])
        self.assertEqual(ready['limits'], ws['review_loop']['limits'])

        ws = path.update(feedback_run_id=repeat_id, review_choice=dict(
            mark_id=repeat_mark, route='saved', item_key=item['key']))
        self.assertEqual(ws['review_target']['status'], 'needs_update')
        self.assertFalse(readiness()['ready'])
        self.assertEqual(readiness()['review_items'], submitted)
        self.assertFalse(any('execution' in row['review_reasons'] for row in ws['review_loop']['review_items']))
        path.update(review_run_id=repeat_id)

        # Keep the saved proof intact and exercise the later incomplete projection.
        late = path.trial(Responder(self.packet_answers()), purpose='repeat', base=trial)
        preview = workspace_service._preview

        def incomplete_late(conn, attempt, **kwargs):
            result = preview(conn, attempt, **kwargs)
            if attempt['run_id'] == late['run_id']:
                return dict(result, result_completion=dict(state='incomplete',
                    parts=[dict(title='B1-未交付部分', state='incomplete')]))
            return result

        with patch.object(workspace_service, '_preview', side_effect=incomplete_late):
            ws = path.reload()
            self.assertEqual(ws['review_target']['status'], 'needs_update')
            self.assertIn('B1-未交付部分', ws['review_target']['message'])
            self.assertIn('补跑', ws['review_loop']['next_step'])
            read = readiness()
            self.assertFalse(read['ready'])
            self.assertEqual(read['message'], ws['review_target']['message'])
            late_try = path.member.put(f'/api/v1/general-authoring/forms/{path.root}/workspace', json=dict(
                expected_workspace_revision=ws['workspace_revision'], review_run_id=late['run_id']))
            self.assertEqual(late_try.status_code, 409)
        path.update(review_run_id=repeat_id)
        path.admin_publish_record_trial()

        run = path.formal_run(Responder(self.packet_answers()), general_input={self.record_field(path): record})
        self.assertEqual(run['status'], 'success', run.get('error_text'))
        self.assertEqual(run['result_status_facts']['state'], run['result_completion']['state'])
        self.assertTrue(run['model_usage']['tokens'] > 0)
        self.assert_reader_clean(run, where='checking formal run detail')
        exported = path.member.get(f'/api/v1/skill-runs/{run["run_id"]}/result-view/export')
        self.assertEqual(exported.status_code, 200, exported.text[:500])

    def test_report_outline_trial_publish_and_download_follow_saved_record(self):
        from app.core.database import loads_json
        from app.services import general_task_service as tasks
        from backend.tests.unit.test_report_blueprint import template_fixture
        reason = '【问题提示】发现合成差异，依据E0919需人工核对。'
        recommendation = '有问题'

        def answer(messages, tools, **kwargs):
            payload = json.loads(messages[1]['content'])
            if 'parts' not in payload:
                return self.packet_answers(ISSUE, reason, recommendation)(messages, tools, **kwargs)
            self.assertEqual([part['id'] for part in payload['parts']], ['overview', 'details'])
            return dict(content=json.dumps({
                'overview': [dict(text='这句话待核对。', refs=['B999'])],
                'details': [dict(text='这是另一段。', refs=[])],
            }, ensure_ascii=False))

        def prose_calls(responder):
            return [request for request in responder.calls if 'parts' in json.loads(request['messages'][1]['content'])]

        def configure(path):
            available = {group['key']: {column['key'] for column in group['columns']}
                         for group in path.workspace['report_sources']}
            self.assertIn('dose', available['MEDICATION'])
            self.assertIn('item_value', available['LAB_ITEM'])
            url = f'/api/v1/general-authoring/forms/{path.root}/workspace/report-template'
            path.draft = path.ok(path.member.post(url, params=dict(outline='single',
                expected_workspace_revision=path.workspace['workspace_revision']),
                files={'file': ('合成样式.docx', template_fixture())}))
            blueprint = deepcopy(path.workspace['report_blueprint'])
            blueprint['single']['parts'].insert(0, dict(kind='source_table', id='original', title='原始资料',
                source='structured', row_type='MEDICATION', columns=[dict(key='drug_name', title='记录字段')]))
            blueprint['batch']['parts'].append(dict(kind='text', id='batch-note', title='批量说明', text='仅保存'))
            path.update(report_blueprint=blueprint)

        with patch.object(tasks, '_author_result_json', side_effect=AssertionError('旧整理器')) as old:
            path, record, trial = self.walk_to_trial(label=ISSUE, reason=reason, configure_report=configure,
                                                     recommendation=recommendation)
            trial_items = trial['workspace_result']['items']
            self.assertTrue(trial_items)
            self.assertTrue(all(item['recommendation'] == recommendation for item in trial_items))
            self.assertEqual(trial['packet_presentation']['recommendations'], [''] * len(trial_items))
            self.assertEqual(trial['packet_presentation']['labels']['issue'], '需要处理')
            url = f'/api/v1/general-authoring/forms/{path.root}/workspace/report/{trial["run_id"]}'
            with patch.object(tasks, '_call_llm_with_tools', side_effect=AssertionError('预览调用模型')) as model:
                first = path.ok(path.member.get(url))
                self.assertEqual(first['blocks'][0]['columns'], ['记录字段'])
                self.assertIn('合成品种', [row[0] for row in first['blocks'][0]['rows']])
                findings = next(block for block in first['blocks'] if block['id'] == 'findings')
                self.assertTrue(findings['rows'])
                for row in findings['rows']:
                    self.assertEqual(row[findings['columns'].index('建议')], '')
                    self.assertIn('出处待核对', row[findings['columns'].index('原因')])
                    for forbidden in ('E0919', '其他材料需人工核对', '【问题提示】', '对象 1'):
                        self.assertNotIn(forbidden, ' '.join(row))
                blueprint = deepcopy(path.workspace['report_blueprint'])
                blueprint['single']['parts'].insert(0, dict(kind='text', id='note', title='本次报告', text='排版修改'))
                blueprint['single']['parts'].extend([
                    dict(kind='prose', id='overview', title='简述', requirement='复述现有结果。'),
                    dict(kind='prose', id='details', title='另述', requirement='复述另一个结果。'),
                ])
                path.update(report_blueprint=blueprint)
                blueprint = path.workspace['report_blueprint']
                current = path.ok(path.member.get(url))
                self.assertEqual(current['blocks'][0]['text'], '排版修改')
                word = path.member.get(url + '/word')
                self.assertEqual(word.status_code, 200, word.text[:300])
                with ZipFile(BytesIO(word.content)) as archive:
                    self.assertIn('排版修改'.encode(), archive.read('word/document.xml'))
                    self.assertIn('合成页眉'.encode(), archive.read('word/header1.xml'))
                    self.assertNotIn('旧正文'.encode(), archive.read('word/document.xml'))
                model.assert_not_called()
            regeneration = Responder(answer)
            with path.model(regeneration):
                current = path.ok(path.member.post(url + '/prose',
                    params=dict(expected_workspace_revision=path.workspace['workspace_revision'])))
            self.assertEqual(len(regeneration.calls), 1)
            self.assertTrue(current['blocks'][-2]['sentences'][0]['note'])
            with patch.object(tasks, '_call_llm_with_tools', side_effect=AssertionError('重读调用模型')) as model:
                self.assertEqual(path.ok(path.member.get(url)), current)
                self.assertEqual(path.member.get(url + '/word').status_code, 200)
                model.assert_not_called()
            path.hand_to_admin(trial)
            path.admin_publish_record_trial()
            with self.connection() as conn:
                version = conn.execute('SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s',
                                       (path.version_id,)).fetchone()
                self.assertEqual(loads_json(version['output_schema_json'], {})['report_blueprint'], blueprint)
            formal_responder = Responder(answer)
            run = path.formal_run(formal_responder, general_input={self.record_field(path): record})
            self.assertEqual(len(prose_calls(formal_responder)), 1)
            background_responder = Responder(answer)
            with patch.object(tasks, '_EXECUTOR') as executor, path.model(background_responder):
                queued = path.ok(path.member.post('/api/v1/skill-runs', json=dict(
                    skill_id=path.skill_id, skill_version_id=path.version_id,
                    general_input={self.record_field(path): record}, runtime_options={'stream': False})))
                self.assertEqual(queued['status'], 'queued')
                executor.submit.assert_called_once()
                callback, *args = executor.submit.call_args.args
                self.assertIs(callback, tasks._run_task)
                callback(*args)
            background = path.ok(path.member.get(f'/api/v1/skill-runs/{queued["run_id"]}'))
            self.assertEqual(background['status'], 'success', background.get('error'))
            self.assertEqual(background['report_blueprint_view'], current)
            self.assertEqual(len(prose_calls(background_responder)), 1)
            old.assert_not_called()
        self.assertEqual(run['report_blueprint_view'], current)
        result_url = f'/api/v1/skill-runs/{run["run_id"]}'
        delivered = path.ok(path.member.get(result_url))
        with self.connection() as conn:
            row = conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s', (run['run_id'],)).fetchone()
        ledger = json.loads(row['output_object_json'])
        delivered_ledger = delivered['analysis_result']['patient_record_report_view']
        # Member readback limits technical source fields, while retaining the original judgments and advice.
        item_fields = ('object_id', 'check_id', 'conclusion_code', 'recommendation')
        self.assertEqual([tuple(item.get(key) for key in item_fields) for item in delivered_ledger['items']],
                         [tuple(item.get(key) for key in item_fields) for item in ledger['items']])
        for key in ('labels', 'recommendations'):
            self.assertEqual(delivered['packet_presentation'][key], trial['packet_presentation'][key])
        self.assertIn('合成品种', delivered['packet_presentation']['object_names'].values())
        for value in (ledger, delivered_ledger, trial['workspace_result']):
            self.assertNotIn('packet_presentation', value)
            self.assertTrue(all(not {'reader_name', 'reader_recommendation'} & item.keys() for item in value['items']))
        downloaded = path.member.get(result_url + '/report-word')
        self.assertEqual(downloaded.status_code, 200, downloaded.text[:300])
        from docx import Document
        advice_tables = [table for table in Document(BytesIO(downloaded.content)).tables
                         if '建议' in [cell.text for cell in table.rows[0].cells]]
        self.assertTrue(advice_tables)
        for table in advice_tables:
            advice_index = [cell.text for cell in table.rows[0].cells].index('建议')
            self.assertTrue(all(not row.cells[advice_index].text.strip('— ') for row in table.rows[1:]))
        with ZipFile(BytesIO(downloaded.content)) as archive:
            self.assertIn('排版修改'.encode(), archive.read('word/document.xml'))
            self.assertNotIn('其他材料需人工核对'.encode(), archive.read('word/document.xml'))
            self.assertIn('合成页眉'.encode(), archive.read('word/header1.xml'))
            self.assertIn('合成模板样式'.encode(), archive.read('word/styles.xml'))
            self.assertIn(b'PAGE', archive.read('word/footer1.xml'))
            self.assertNotIn('旧正文'.encode(), archive.read('word/document.xml'))
            self.assertNotIn('word/comments.xml', archive.namelist())
            self.assertNotIn('word/embeddings/old.bin', archive.namelist())
        with self.connection() as conn:
            conn.execute("UPDATE users SET department='独立合成部门' WHERE user_id=%s", (self.other,))
            conn.commit()
        for denied in (url, url + '/word', result_url, result_url + '/report-word'):
            self.assertIn(self.client(self.other).get(denied).status_code, (403, 404), denied)

        # An outline changed after publication still takes the ordinary revision route.
        updated = deepcopy(blueprint)
        updated['single']['parts'][0]['text'] = '下一版排版'
        path.update(report_blueprint=updated)
        self.assertTrue(path.workspace['report_requires_revision'])
        revised = path.trial(Responder(answer), purpose='revision', base=trial)
        self.assertEqual(revised['status'], 'success', revised.get('error_text'))
        self.assertNotEqual(revised['skill_version_id'], path.version_id)
        old_view = path.ok(path.member.get(result_url))['report_blueprint_view']
        self.assertEqual(old_view['blocks'][0]['text'], '排版修改')

        with self.connection() as conn:
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s',
                         (self.other, record['encounter_id']))
            conn.execute('UPDATE encounter_versions SET uploaded_by=%s WHERE version_id=%s',
                         (self.other, record['version_id']))
            conn.commit()
        self.assertIn(path.member.get(result_url + '/report-word').status_code, (403, 404, 409))

    def test_hospital_standard_issue_keeps_reason_and_quote_for_a_reader_who_may_open_the_source(self):
        standards = self.package_standards({'合成品种': '一次一份，每日一次。', '合成别名': '一次两份，每日一次。'})
        path, record, trial = self.walk_to_trial(standards, label=ISSUE, reason='记录剂量与标准用法不符')
        items = trial['workspace_result']['items']
        flagged = [item for item in items if any(b.get('reference_lookup') for b in item['basis'])]
        self.assertTrue(flagged, json.dumps(items, ensure_ascii=False)[:3000])
        for item in flagged:
            self.assertNotIn(RESTRICTED, item['reason'])
            self.assertIn('记录剂量与标准用法不符', item['reason'])
            standard = next(b for b in item['basis'] if b.get('reference_lookup'))
            self.assertTrue(standard['quote'].startswith('一次'))
        # A reader without access to that library file still sees only the review entry.
        from app.services.skill_result_view_service import member_result_view
        with self.connection() as conn:
            report = json.loads(conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',
                                             (trial['run_id'],)).fetchone()['output_object_json'])
            with lookup.reference_viewer(conn, user_id=self.other, is_admin=False):
                hidden = member_result_view(report)
        hidden_items = [item for item in hidden['items'] if any(b.get('reference_lookup') for b in item['basis'])]
        self.assertTrue(hidden_items)
        self.assertTrue(all(RESTRICTED in item['reason'] for item in hidden_items))
        self.assertTrue(all(b['quote'] == '' for item in hidden_items for b in item['basis'] if b.get('reference_lookup')))

        with self.connection() as conn:
            conn.execute("UPDATE kb_documents SET kb_tier='system' WHERE doc_id=%s", (self.standard_doc_id,))
            conn.execute("UPDATE files SET visibility_scope='user', owner_user_id=%s WHERE file_id=%s",
                         (self.other, self.standard_file_id))
            conn.commit()
            from app.services.library_access_service import resolve_readable_doc_ids
            doc_id = conn.execute('SELECT doc_id FROM kb_documents WHERE source_file_id=%s',
                                  (self.standard_file_id,)).fetchone()['doc_id']
            self.assertEqual(resolve_readable_doc_ids(conn, user_id=self.owner, requested_doc_ids=[doc_id]), [doc_id])
        response = path.member.get(f'/api/v1/library/files/{self.standard_file_id}', params={'reference_source': 'true'})
        self.assertEqual(response.status_code, 404)
        revoked = path.ok(path.member.get(f'/api/v1/skill-editor/previews/{trial["run_id"]}'))
        for secret in ('记录剂量与标准用法不符', '一次一份，每日一次。', '一次两份，每日一次。'):
            self.assertNotIn(secret, json.dumps(revoked, ensure_ascii=False))

    def test_standard_missing_for_one_object_allows_review_and_publish(self):
        standards = self.package_standards({'合成品种': '一次一份，每日一次。'})
        path, _, trial = self.walk_to_trial(standards, label=ISSUE, reason='记录剂量与标准用法不符')
        report = trial['workspace_result']
        self.assertEqual(trial['result_completion']['state'], 'complete')
        self.assertEqual(report['completion']['counts']['issue'], 3)
        self.assertEqual(report['completion']['resolved_pairs'], 4)
        self.assertEqual(report['completion']['host_missing_pairs'], 0)
        manual, = [item for item in report['items'] if item['conclusion_code'] == 'manual_required']
        self.assertIn('没有取得可作标准的参考原文', manual['reason'])
        self.assertTrue(manual['recommendation'])
        self.assertFalse(manual['basis'])
        note, = lookup.gap_notes(report['preparation_coverage']['reference_lookups'])[
            manual['object_id'], manual['check_id']]
        self.assertEqual(note['review_entry']['label'], '去标准表核对')
        path.hand_to_admin(trial)
        path.admin_publish_record_trial()

    def test_missing_model_item_still_blocks_review_with_a_reference_gap(self):
        standards = self.package_standards({'合成品种': '一次一份，每日一次。'})
        path, _, trial = self.walk_to_trial(standards)
        answer = self.packet_answers(label=ISSUE)
        omitted = None

        def omit_one(messages, tools, **kwargs):
            nonlocal omitted
            response = answer(messages, tools, **kwargs)
            items = json.loads(response['content'])['items']
            if omitted is None:
                omitted = items[0]['object_id'], items[0]['check_id']
            response['content'] = json.dumps({'items': [item for item in items
                if (item['object_id'], item['check_id']) != omitted]}, ensure_ascii=False)
            return response

        repeated = path.trial(Responder(omit_one), purpose='repeat', base=trial)
        report = repeated['workspace_result']
        self.assertEqual(report['completion']['counts']['manual_required'], 1)
        self.assertEqual(report['completion']['counts']['not_checked'], 1)
        self.assertNotEqual(repeated['result_completion']['state'], 'complete')
        attempt = next(a for a in path.workspace['attempts'] if a['run_id'] == repeated['run_id'])
        self.assertFalse(attempt['review_eligible'])
        path.ok(path.member.put(f'/api/v1/general-authoring/forms/{path.root}/workspace', json=dict(
            review_run_id=repeated['run_id'], expected_workspace_revision=path.workspace['workspace_revision'])),
            status=409)
        base = f'/api/v1/skills/{attempt["skill_id"]}/versions/{attempt["version_id"]}'
        readiness = path.ok(path.admin.get(base + '/encounter-trial-readiness', params={'run_id': repeated['run_id']}))
        self.assertFalse(readiness['trial_valid'])
        self.assertFalse(readiness['can_approve'])

    def test_unbound_package_only_leaves_its_aspect_unjudged(self):
        class UnboundStandard(HospitalStandard):
            def bindings_for(self, source_id):
                return None

            def lookup(self, *args):
                raise AssertionError('Unbound packages must never be queried')

        def check_warning(options):
            source = next(source for source in options['sources'] if source['id'] == 'MEDICATION')
            self.assertEqual(source['reference_package_warnings'][UnboundStandard.key],
                             lookup.UNBOUND_NOTICE + '。' + lookup.UNBOUND_ADVICE)

        path, _, trial = self.walk_to_trial(self.package_standards({}, UnboundStandard),
                                           check_material_options=check_warning)
        self.assertEqual(path.workspace['current']['run_id'], trial['run_id'])
        self.assertEqual(trial['result_completion']['state'], 'complete')
        items = trial['workspace_result']['items']
        blocked = [item for item in items if lookup.UNBOUND in item['gap_reasons']]
        judged = [item for item in items if item['conclusion_code'] == 'no_concern' and item['adoption_status'] == 'adopted']
        self.assertEqual((len(blocked), len(judged), len(items)), (2, 2, 4))
        self.assertEqual({item['object_id'] for item in blocked}, {item['object_id'] for item in judged})
        self.assertEqual(len({item['check_id'] for item in blocked}), 1)
        self.assertTrue(all(item['conclusion_code'] == 'manual_required' and item['reason'] == lookup.UNBOUND_NOTICE
                            and item['recommendation'] == lookup.UNBOUND_ADVICE and not item['basis']
                            for item in blocked))
        result_units = checking.project_preview(trial['run_id'], trial)
        self.assertEqual(sum(unit['reader_parts']['advice'] == lookup.UNBOUND_ADVICE for unit in result_units), 2)
        path.hand_to_admin(trial)


if __name__ == '__main__':
    unittest.main()
