"""PR1 public synthetic fixtures: no private drafts, provider or daily DB.

Model quotes are requirement pointers. These tests grant no generation,
clinical correctness or runtime completion authority.
"""
import json
from copy import deepcopy
from unittest import TestCase

from pydantic import ValidationError

from app.schemas.authoring_annotations import (
    AnalysisSnapshot, AnalysisTarget, Location, ModelAnnotationOutput,
    PlatformSnapshot, RequirementSpan, RouteProvenance, RuleCheck, RuleParam,
    SourceField, content_hash,
)
from app.services.authoring_annotation_rules import (
    build_cannot_do_catalog, checks_from_validator_details,
)
from app.services.authoring_annotation_service import (
    locate_quote, merged_highlight_ranges, project_annotations, utf16_slice,
)


def loc(section='steps', field_key='steps', step_id=None):
    return Location(section=section, field_key=field_key, step_id=step_id)


def field(text, location=None):
    return SourceField(**(location or loc()).model_dump(), text=text)


def check(code='CD_UNCONNECTED_SYSTEM', text='从院内系统取数', location=None, **kw):
    values = dict(code=code, owner_ref='fixture.confirmed_operation_requirement',
                  location=location or loc(), triggered=True, proof='confirmed_requirement',
                  requirement_ref='confirmed:his:1',
                  span=RequirementSpan(start=0, end=len(text), quote=text) if text else None)
    values.update(kw)
    return RuleCheck(**values)


def snapshot(text='从院内系统取数', checks=(), location=None, context=(), **kw):
    target = AnalysisTarget(target_id='t1', fields=(field(text, location),), context=context)
    values = dict(form_draft_id='fixture_form', revision=1, mode='ability', processing_kind='general',
                  targets=(target,), dependency_hash=content_hash('fixture_dependencies'),
                  platform_snapshot=PlatformSnapshot(status='verified', catalog_revision='fixture_catalog', checks=checks))
    values.update(kw)
    return AnalysisSnapshot(**values)


def model(quote='从院内系统取数', location=None, **kw):
    values = dict(**(location or loc()).model_dump(), quote=quote, kind='must_fix',
                  category='platform_limit', problem='模型理由', advice='模型建议',
                  cannot_do_id='CD_UNCONNECTED_SYSTEM', related_locations=[])
    values.update(kw)
    return values


def output(*annotations, **kw):
    return json.dumps(dict(annotations=list(annotations), **kw), ensure_ascii=False)


def project(s=None, *annotations):
    return project_annotations(s or snapshot(), 't1', output(*annotations))


class QuoteLocationTests(TestCase):
    def test_unique_chinese_emoji_uses_utf16(self):
        a = locate_quote('甲😀乙原句', '乙原句')
        self.assertEqual((a.status, a.start_utf16, a.end_utf16), ('unique', 3, 6))
        self.assertEqual(utf16_slice('甲😀乙原句', 3, 6), '乙原句')

    def test_emoji_quote_round_trip(self):
        a = locate_quote('甲😀乙', '😀')
        self.assertEqual((a.start_utf16, a.end_utf16), (1, 3))

    def test_crlf_preserved_without_normalization(self):
        a = locate_quote('甲\r\n😀乙\r\n', '😀乙\r\n')
        self.assertEqual((a.start_utf16, a.end_utf16), (3, 8))
        self.assertEqual(locate_quote('甲\r\n乙', '甲\n乙').status, 'missing')

    def test_repeated_quote_all_matches_no_first_offset(self):
        a = locate_quote('原句😀原句', '原句')
        self.assertEqual(a.status, 'ambiguous')
        self.assertIsNone(a.start_utf16)
        self.assertIsNone(a.end_utf16)
        self.assertEqual([(m.start_utf16, m.end_utf16) for m in a.matches], [(0, 2), (4, 6)])

    def test_overlapping_occurrences_are_ambiguous(self):
        a = locate_quote('aaaa', 'aa')
        self.assertEqual(len(a.matches), 3)
        self.assertEqual(a.status, 'ambiguous')

    def test_missing_quote_preserved_as_suggestion(self):
        r = project(snapshot('原文'), model('伪造原句'))
        self.assertEqual((r.annotations[0].quote, r.annotations[0].anchor.status), ('伪造原句', 'missing'))
        self.assertEqual(r.annotations[0].kind, 'suggestion')

    def test_space_and_combining_code_points_not_rewritten(self):
        self.assertEqual(locate_quote(' e\u0301 ', 'é').status, 'missing')
        self.assertEqual(locate_quote(' e\u0301 ', ' e\u0301 ').status, 'unique')

    def test_platform_empty_quote_field_only(self):
        self.assertEqual(locate_quote('', '', platform=True).status, 'field_only')
        with self.assertRaises(ValueError):
            locate_quote('', '')

    def test_overlap_merges_display_but_keeps_annotations(self):
        r = project(snapshot('abcdef'), model('abc'), model('cde', category='other'))
        self.assertEqual(len(r.annotations), 2)
        ranges = merged_highlight_ranges(r.annotations)
        self.assertEqual([(m.start_utf16, m.end_utf16) for m in ranges], [(0, 5)])
        self.assertEqual(len({a.id for a in r.annotations}), 2)

    def test_ambiguous_quotes_not_unique_highlights(self):
        r = project(snapshot('重复重复'), model('重复'))
        self.assertEqual(merged_highlight_ranges(r.annotations), ())
        self.assertEqual(len(r.annotations[0].anchor.matches), 2)

    def test_range_merge_rejects_cross_field_coordinates(self):
        s = snapshot(targets=(AnalysisTarget(target_id='t1', fields=(field('abc', loc('steps', 'description', 's1')), field('abc', loc('steps', 'handoff_text', 's1')))),), mode='workflow')
        r = project(s, model('abc', loc('steps', 'description', 's1')), model('abc', loc('steps', 'handoff_text', 's1')))
        with self.assertRaises(ValueError):
            merged_highlight_ranges(r.annotations)

    def test_utf16_invalid_ranges_rejected(self):
        for a, b in [(-1, 2), (2, 1), (0, 99)]:
            with self.subTest(a=a, b=b), self.assertRaises(ValueError):
                utf16_slice('😀', a, b)


class ModelContractTests(TestCase):
    def test_forged_offsets_and_authority_are_forbidden(self):
        for name, value in [('start_utf16', 0), ('end_utf16', 1), ('anchor', {}),
                            ('source', 'platform'), ('rule_evidence', {}), ('replacement', '新文本'), ('id', 'fake')]:
            with self.subTest(name=name), self.assertRaises(ValidationError):
                project(None, model(**{name: value}))

    def test_unknown_envelope_field_is_rejected(self):
        with self.assertRaises(ValidationError):
            project_annotations(snapshot(), 't1', output(model(), passed=True))

    def test_invalid_kind_category_section_or_scalar_rejected(self):
        for name, value in [('kind', 'blocking'), ('category', 'medical'), ('section', 'new'), ('quote', 1), ('problem', ''), ('advice', None)]:
            with self.subTest(name=name), self.assertRaises(ValidationError):
                project(None, model(**{name: value}))

    def test_empty_model_quote_rejected(self):
        with self.assertRaises(ValidationError):
            project(None, model(''))

    def test_string_limits(self):
        for name, value in [('quote', 'x'*4001), ('problem', 'x'*2001), ('advice', 'x'*2001)]:
            with self.subTest(name=name), self.assertRaises(ValidationError):
                project(None, model(**{name: value}))

    def test_more_than_twelve_fails_whole_target_before_dedup(self):
        with self.assertRaises(ValidationError):
            project(None, *[model() for _ in range(13)])
        self.assertEqual(len(project(None, *[model() for _ in range(12)]).annotations), 1)

    def test_foreign_field_step_or_section_rejected(self):
        for l in [loc('output'), loc(field_key='invented'), loc(step_id='invented')]:
            with self.subTest(location=l), self.assertRaises(ValueError):
                project(None, model(location=l))

    def test_unknown_target_rejected(self):
        with self.assertRaises(ValueError):
            project_annotations(snapshot(), 'unknown')

    def test_related_quote_must_come_from_supplied_context(self):
        l = loc('output', 'output')
        s = snapshot(context=(field('输出Excel', l),))
        ref = dict(**l.model_dump(), quote='输出Excel')
        r = project(s, model(related_locations=[ref], category='contradiction'))
        self.assertEqual(r.annotations[0].related_locations[0].quote, '输出Excel')
        for bad in [dict(ref, quote='输出邮件'), dict(ref, field_key='unknown')]:
            with self.subTest(ref=bad), self.assertRaises(ValueError):
                project(s, model(related_locations=[bad]))

    def test_cannot_quote_another_field_as_primary(self):
        l = loc('output', 'output')
        s = snapshot(context=(field('输出Excel', l),))
        r = project(s, model('输出Excel'))
        self.assertEqual(r.annotations[0].anchor.status, 'missing')

    def test_required_information_is_proposal_not_column_fact(self):
        info = dict(**loc().model_dump(), quote='从院内系统取数', label='肝肾功能', reason='请核对材料')
        r = project_annotations(snapshot(), 't1', output(required_information=[info]))
        self.assertEqual(r.required_information[0].label, '肝肾功能')
        self.assertEqual(r.annotations, ())
        for bad in [dict(info, quote='伪造'), dict(info, present=False)]:
            with self.subTest(info=bad), self.assertRaises((ValidationError, ValueError)):
                project_annotations(snapshot(), 't1', output(required_information=[bad]))


class HostRuleTests(TestCase):
    def test_hard_issue_exists_without_ai(self):
        r = project_annotations(snapshot(checks=(check(),)), 't1')
        self.assertEqual(len(r.annotations), 1)
        self.assertEqual((r.annotations[0].kind, r.annotations[0].source), ('must_fix', 'platform'))
        self.assertEqual(r.annotations[0].rule_evidence.fact_hash, content_hash(check()))

    def test_correct_model_link_keeps_fixed_template_only(self):
        r = project(snapshot(checks=(check(),)), model(problem='错误邮件理由', advice='自动发邮件'))
        self.assertEqual(len(r.annotations), 1)
        self.assertIn('院内取数', r.annotations[0].problem)
        self.assertNotIn('邮件', r.annotations[0].problem)
        self.assertNotIn('自动', r.annotations[0].advice)

    def test_his_id_plus_email_reason_with_his_quote(self):
        r = project(snapshot(checks=(check(),)), model(problem='未配置邮件发送操作'))
        self.assertEqual(r.annotations[0].cannot_do_id, 'CD_UNCONNECTED_SYSTEM')
        self.assertIn('院内取数', r.annotations[0].problem)
        self.assertEqual(len(r.annotations), 1)

    def test_legal_id_unrelated_email_quote_downgraded(self):
        text = '从院内系统取数；人工发邮件'
        r = project(snapshot(text, checks=(check(),)), model('人工发邮件', problem='HIS不可用'))
        self.assertEqual(len(r.annotations), 2)
        suggestion = r.annotations[1]
        self.assertEqual((suggestion.kind, suggestion.source), ('suggestion', 'model'))
        self.assertIsNone(suggestion.cannot_do_id)
        self.assertIsNone(suggestion.rule_evidence)

    def test_wrong_operation_id_cannot_link_even_same_quote(self):
        r = project(snapshot(checks=(check(),)), model(cannot_do_id='CD_EMAIL_UNBOUND'))
        self.assertEqual(len(r.annotations), 2)
        self.assertEqual(r.annotations[1].kind, 'suggestion')

    def test_suggestion_remains_suggestion_alongside_hard_issue(self):
        r = project(snapshot(checks=(check(),)), model(kind='suggestion'))
        self.assertEqual([a.kind for a in r.annotations], ['must_fix', 'suggestion'])
        self.assertIsNone(r.annotations[1].cannot_do_id)

    def test_model_unknown_id_not_new_gate(self):
        r = project(None, model(cannot_do_id='MODEL_INVENTED'))
        self.assertEqual(r.annotations[0].kind, 'suggestion')
        self.assertIsNone(r.annotations[0].rule_evidence)

    def test_free_text_operations_without_host_proof(self):
        for text in ['自动发邮件', '自动从HIS取数', '不要发送邮件', '将来接入HIS', '说明引用：“自动发邮件”']:
            with self.subTest(text=text):
                r = project(snapshot(text), model(text, cannot_do_id='CD_EMAIL_UNBOUND'))
                self.assertEqual([a.kind for a in r.annotations], ['suggestion'])
                self.assertIsNone(r.annotations[0].cannot_do_id)

    def test_no_action_and_available_action_do_not_trigger(self):
        for checks in [(), (check(triggered=False),)]:
            with self.subTest(checks=checks):
                r = project(snapshot(checks=checks), model())
                self.assertEqual([a.kind for a in r.annotations], ['suggestion'])

    def test_withdrawn_operation_no_remaining_hard_issue(self):
        r = project(snapshot(checks=(check(triggered=False),)), model())
        self.assertFalse(any(a.kind == 'must_fix' for a in r.annotations))

    def test_proven_unavailable_email_uses_email_template(self):
        c = check('CD_EMAIL_UNBOUND', '执行所选邮件操作', requirement_ref='confirmed:mail:1')
        r = project(snapshot('执行所选邮件操作', checks=(c,)), model('执行所选邮件操作', cannot_do_id='CD_EMAIL_UNBOUND'))
        self.assertEqual(len(r.annotations), 1)
        self.assertIn('邮件发送', r.annotations[0].problem)

    def test_unverified_and_unavailable_catalog_are_not_absence(self):
        for status in ['unverified', 'unavailable']:
            with self.subTest(status=status):
                s = snapshot(platform_snapshot=PlatformSnapshot(status=status, checks=(check(),)))
                r = project(s, model())
                self.assertEqual([a.kind for a in r.annotations], ['suggestion'])
                self.assertEqual(r.unavailable_checks, (check(),))

    def test_unavailable_check_keeps_retry_state_not_hard(self):
        c = check(status='unavailable')
        r = project(snapshot(checks=(c,)), model())
        self.assertEqual(r.unavailable_checks, (c,))
        self.assertEqual(r.annotations[0].kind, 'suggestion')

    def test_unknown_validator_code_preserved_not_template_guess(self):
        c = check('new_owner_error')
        r = project(snapshot(checks=(c,)), model())
        self.assertEqual(r.unprojected_checks, (c,))
        self.assertEqual(r.annotations[0].kind, 'suggestion')

    def test_operation_labels_without_requirement_ref_cannot_hard_block(self):
        c = check(proof='validator', requirement_ref=None, span=None)
        r = project(snapshot(checks=(c,)), model())
        self.assertEqual(r.unprojected_checks, (c,))
        self.assertEqual(r.annotations[0].kind, 'suggestion')

    def test_repeated_proven_quote_still_ambiguous(self):
        r = project(snapshot('从院内系统取数；从院内系统取数', checks=(check(),)), model())
        self.assertEqual(len(r.annotations), 1)
        self.assertEqual(r.annotations[0].anchor.status, 'ambiguous')

    def test_empty_required_field_platform_exception_and_optional_protection(self):
        for section in ['purpose', 'input', 'output', 'notes', 'basis', 'checks', 'steps']:
            l = loc(section, section)
            c = check('AR_REQUIRED_FIELD', '', l, proof='validator', requirement_ref=None, span=None)
            r = project_annotations(snapshot('', (c,), l), 't1')
            with self.subTest(section=section):
                if section in ['purpose', 'input', 'output']:
                    self.assertEqual(r.annotations[0].anchor.status, 'field_only')
                    self.assertIn('请填写', r.annotations[0].problem)
                else:
                    self.assertEqual(r.annotations, ())
                    self.assertEqual(r.unprojected_checks, (c,))

    def test_filled_required_field_not_blocked_by_wrong_check(self):
        l = loc('purpose', 'purpose')
        c = check('AR_REQUIRED_FIELD', '', l, proof='validator', requirement_ref=None, span=None)
        self.assertEqual(project_annotations(snapshot('已有用途', (c,), l), 't1').annotations, ())

    def test_input_contract_mismatch_fixed_reason(self):
        c = check('AR_INPUT_CONTRACT', span=None, proof='validator', requirement_ref=None,
                  params=(RuleParam(name='required_input', value='文件'),))
        r = project_annotations(snapshot(checks=(c,)), 't1')
        self.assertIn('需要「文件」', r.annotations[0].problem)
        self.assertEqual(r.annotations[0].anchor.status, 'field_only')

    def test_acl_denial_redacts_resource_name(self):
        c = check('AR_RESOURCE_NOT_READY', span=None, proof='validator', requirement_ref=None,
                  resource_access='denied', params=(RuleParam(name='resource_label', value='不可公开的文件名'),))
        r = project_annotations(snapshot(checks=(c,)), 't1')
        self.assertNotIn('不可公开', r.annotations[0].problem)
        self.assertIn('资源', r.annotations[0].problem)

    def test_resource_not_ready_preserves_allowed_business_label(self):
        c = check('AR_RESOURCE_NOT_READY', span=None, proof='validator', requirement_ref=None,
                  resource_access='allowed', params=(RuleParam(name='resource_label', value='公开样例'),))
        self.assertIn('公开样例', project_annotations(snapshot(checks=(c,)), 't1').annotations[0].problem)

    def test_incomplete_template_params_remain_unprojected(self):
        c = check('AR_CANDIDATE_INVALID', span=None, proof='validator', requirement_ref=None)
        self.assertEqual(project_annotations(snapshot(checks=(c,)), 't1').unprojected_checks, (c,))

    def test_positive_excel_grouping_markdown_network_no_false_gate(self):
        for text in ['导出Excel', '合并相同编号，按分组计处方', '输出Markdown', '使用已配置且ready的网络检索', '能力未验收仍可创建草稿']:
            with self.subTest(text=text):
                r = project(snapshot(text), model(text))
                self.assertEqual([a.kind for a in r.annotations], ['suggestion'])

    def test_mechanical_dedup_only_same_location_quote_category_rule(self):
        r = project(None, model(), model(problem='同定位另一理由'), model(category='other'))
        self.assertEqual(len(r.annotations), 2)
        self.assertEqual(r.annotations[0].problem, '模型理由')

    def test_duplicate_platform_checks_dedup_keep_evidence(self):
        r = project_annotations(snapshot(checks=(check(), check())), 't1')
        self.assertEqual(len(r.annotations), 1)
        self.assertIsNotNone(r.annotations[0].rule_evidence)

    def test_same_facts_templates_and_ids_repeat_exactly(self):
        s = snapshot(checks=(check(),))
        self.assertEqual(project(s, model()), project(s, model()))


class SnapshotTests(TestCase):
    def test_snapshot_is_deeply_immutable(self):
        s = snapshot(checks=(check(),))
        with self.assertRaises(ValidationError):
            s.revision = 2
        with self.assertRaises(ValidationError):
            s.targets[0].fields[0].text = '修改'
        with self.assertRaises(ValidationError):
            s.platform_snapshot.checks[0].triggered = False

    def test_hashes_preserve_original_crlf_emoji_and_dependencies(self):
        s = snapshot(' 😀\r\n原文 ')
        self.assertEqual(s.targets[0].fields[0].text, ' 😀\r\n原文 ')
        changed = snapshot(' 😀\n原文 ')
        self.assertNotEqual(s.form_hash, changed.form_hash)
        other = snapshot(' 😀\r\n原文 ', dependency_hash=content_hash('other'))
        self.assertEqual(s.form_hash, other.form_hash)
        self.assertNotEqual(s.snapshot_hash, other.snapshot_hash)

    def test_envelope_binds_revision_target_platform_and_route(self):
        route = RouteProvenance(provider_id='fixture_provider', model_id='fixture_model', config_version=1, api_base_fingerprint='fixture')
        s = snapshot(route_provenance=route)
        r = project_annotations(s, 't1')
        self.assertEqual((r.form_draft_id, r.revision, r.form_hash, r.snapshot_hash), ('fixture_form', 1, s.form_hash, s.snapshot_hash))
        self.assertEqual(r.dependency_hash, s.dependency_hash)
        self.assertEqual(r.platform_snapshot, s.platform_snapshot)
        self.assertEqual(r.route_provenance, route)

    def test_forged_host_span_rejected(self):
        for span in [RequirementSpan(start=1, end=7, quote='从院内系统取数'), RequirementSpan(start=0, end=999, quote='从院内系统取数')]:
            with self.subTest(span=span), self.assertRaises(ValidationError):
                snapshot(checks=(check(span=span),))

    def test_conflicting_context_and_foreign_rule_rejected(self):
        with self.assertRaises(ValidationError):
            snapshot(context=(field('不同原文'),))
        with self.assertRaises(ValidationError):
            snapshot(checks=(check(location=loc('output')),))

    def test_duplicate_target_or_owned_location_rejected(self):
        t = snapshot().targets[0]
        with self.assertRaises(ValidationError):
            snapshot(targets=(t, t))
        with self.assertRaises(ValidationError):
            snapshot(targets=(t, AnalysisTarget(target_id='t2', fields=t.fields)))

    def test_workflow_stable_step_identity_rejects_another_step(self):
        l = loc('steps', 'description', 'stable_step_1')
        s = snapshot(location=l, mode='workflow')
        self.assertEqual(project(s, model(location=l)).annotations[0].step_id, 'stable_step_1')
        with self.assertRaises(ValueError):
            project(s, model(location=loc('steps', 'description', 'stable_step_2')))
        with self.assertRaises(ValidationError):
            snapshot(location=l)


class ExistingValidatorProjectionTests(TestCase):
    def test_catalog_diagnostics_keep_original_errors_and_no_fake_email_semantics(self):
        from app.services.runtime_capability_catalog_service import validate_catalog_selection
        candidate = dict(skill_spec=dict(external_operations=[dict(connection_id='c1', operation_id='mail_label')]))
        cat = dict(entries=[])
        details = []
        original = validate_catalog_selection(deepcopy(candidate), cat)
        self.assertEqual(validate_catalog_selection(deepcopy(candidate), cat, issue_details=details), original)
        self.assertEqual(original, ['external_operation_unavailable:mail_label'])
        self.assertEqual(details[0]['location'], 'skill_spec.external_operations.0')
        checks = checks_from_validator_details(details, owner_ref='runtime_capability_catalog_service.validate_catalog_selection', location=loc())
        r = project(snapshot(checks=checks), model(cannot_do_id='CD_EMAIL_UNBOUND'))
        self.assertEqual(r.annotations[0].source, 'platform')
        self.assertNotIn('邮件', r.annotations[0].problem)
        self.assertEqual(r.annotations[1].kind, 'suggestion')

    def test_nested_workflow_diagnostics_precise_locations_and_same_error_dedup(self):
        from app.services.runtime_capability_catalog_service import validate_catalog_selection
        candidate = dict(workflow_spec=dict(workflow_definition=dict(format='general_workflow_v2', nodes=[dict(type='iteration', config=dict(body=dict(nodes=[dict(type='skill', config=dict(skill_id='s1'))])))])))
        details = []
        original = validate_catalog_selection(candidate, dict(entries=[]))
        self.assertEqual(validate_catalog_selection(candidate, dict(entries=[]), issue_details=details), original)
        paths = [d['location'] for d in details]
        self.assertIn('workflow_spec.workflow_definition.nodes.0.config.body.nodes.0.config.skill_id', paths)

    def test_candidate_structural_errors_use_owner_pydantic_location(self):
        from app.services.general_authoring_session_service import validate_skill_candidate
        candidate = dict(skill_spec=dict(runtime_mode='default', input_schema=dict(fields=[])))
        details = []
        original = validate_skill_candidate(deepcopy(candidate))
        self.assertTrue(original)
        self.assertEqual(validate_skill_candidate(deepcopy(candidate), issue_details=details), original)
        self.assertTrue(details)
        self.assertIn('display_name', [d['location'] for d in details])
        checks = checks_from_validator_details(details, owner_ref='general_authoring_session_service.validate_skill_candidate', location=loc())
        r = project_annotations(snapshot(checks=checks), 't1')
        self.assertTrue(r.annotations)
        self.assertTrue(all(a.kind == 'must_fix' and a.source == 'platform' for a in r.annotations))

    def test_brief_stable_codes_project_without_guessing_messages(self):
        from app.services.skill_brief import choice_errors
        from tests.unit.test_skill_brief import catalog, choices
        from app.services.skill_brief import make_brief
        from tests.unit.test_general_authoring_session import _skill_snapshot
        b = make_brief('要求', choices(), catalog())
        candidate = _skill_snapshot()
        candidate['skill_spec']['input_schema']['fields'] = []
        codes = choice_errors(b, candidate)
        self.assertIn('brief_input_not_connected', codes)
        checks = tuple(check(code, proof='validator', requirement_ref=None, span=None, owner_ref='skill_brief.choice_errors') for code in codes)
        r = project_annotations(snapshot(checks=checks), 't1')
        self.assertTrue(any(a.rule_evidence.code == 'brief_input_not_connected' for a in r.annotations))

    def test_unknown_owner_code_not_guessed_from_error_text(self):
        details = [dict(code='future_error', location='input', rule_label='邮件不可用')]
        checks = checks_from_validator_details(details, owner_ref='future.validator', location=loc())
        r = project_annotations(snapshot(checks=checks), 't1')
        self.assertEqual(r.annotations, ())
        self.assertEqual(r.unprojected_checks, checks)

    def test_projection_does_not_mutate_snapshot_or_model_json(self):
        s = snapshot(checks=(check(),))
        raw = output(model())
        before = s.model_dump_json()
        project_annotations(s, 't1', raw)
        self.assertEqual(s.model_dump_json(), before)
        self.assertEqual(raw, output(model()))


class ProjectionBoundaryRegressionTests(TestCase):
    def test_different_downgraded_rule_ids_not_semantically_merged(self):
        r = project(None, model(cannot_do_id='CD_EMAIL_UNBOUND'), model(cannot_do_id='CD_UNCONNECTED_SYSTEM'))
        self.assertEqual(len(r.annotations), 2)
        self.assertTrue(all(a.cannot_do_id is None for a in r.annotations))

    def test_distinct_owner_errors_in_same_form_field_not_swallowed(self):
        details = [dict(code='runtime_tool_unavailable', location=f'skill_spec.tool_runtime_tools.{i}', rule_label='目录选择约束') for i in range(2)]
        checks = checks_from_validator_details(details, owner_ref='runtime_capability_catalog_service.validate_catalog_selection', location=loc())
        r = project_annotations(snapshot(checks=checks), 't1')
        self.assertEqual(len(r.annotations), 2)
        self.assertEqual(len({a.cannot_do_id for a in r.annotations}), 2)

    def test_denied_label_redacted_from_entire_public_envelope(self):
        c = check('AR_RESOURCE_NOT_READY', span=None, proof='validator', requirement_ref=None,
                  resource_access='denied', params=(RuleParam(name='resource_label', value='不应透露的名称'),))
        r = project_annotations(snapshot(checks=(c,)), 't1')
        self.assertNotIn('不应透露', r.model_dump_json())

    def test_negative_future_and_quoted_other_requirements_cannot_link_real_issue(self):
        for tail in ['不要发送邮件', '将来接入HIS', '说明引用：“从院内系统取数”']:
            text = '从院内系统取数；' + tail
            with self.subTest(tail=tail):
                r = project(snapshot(text, checks=(check(),)), model(tail))
                self.assertEqual([a.kind for a in r.annotations], ['must_fix', 'suggestion'])
                self.assertIsNone(r.annotations[1].cannot_do_id)

    def test_bad_ai_contract_does_not_remove_independent_gate(self):
        s = snapshot(checks=(check(),))
        with self.assertRaises(ValidationError):
            project_annotations(s, 't1', output(model(source='platform')))
        self.assertEqual(len(build_cannot_do_catalog(s)[0]), 1)
        self.assertEqual(project_annotations(s, 't1').annotations[0].kind, 'must_fix')

    def test_context_original_change_updates_form_hash(self):
        l = loc('output', 'output')
        s1 = snapshot(context=(field('输出Excel', l),))
        s2 = snapshot(context=(field('输出Markdown', l),))
        self.assertNotEqual(s1.form_hash, s2.form_hash)
        self.assertNotEqual(s1.snapshot_hash, s2.snapshot_hash)

    def test_twelve_related_and_information_limit_rejected_before_dropping(self):
        ref = dict(**loc().model_dump(), quote='从院内系统取数')
        with self.assertRaises(ValidationError):
            project(None, model(related_locations=[ref] * 13))
        with self.assertRaises(ValidationError):
            project_annotations(snapshot(), 't1', output(required_information=[dict(ref, label='年龄')]*13))

    def test_seven_sections_each_own_target_without_whole_form_bucketing(self):
        sections = ['purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes']
        targets = tuple(AnalysisTarget(target_id=s, fields=(field(s, loc(s, s)),)) for s in sections)
        s = snapshot(targets=targets)
        for section in sections:
            with self.subTest(section=section):
                r = project_annotations(s, section, output(model(section, loc(section, section))))
                self.assertEqual(r.target_id, section)
                self.assertEqual(r.annotations[0].section, section)
                with self.assertRaises(ValueError):
                    project_annotations(s, section, output(model('elsewhere', loc('input' if section != 'input' else 'output'))))

    def test_field_only_proven_issue_not_lost_when_model_quote_missing(self):
        c = check('AR_INPUT_CONTRACT', span=None, proof='validator', requirement_ref=None,
                  params=(RuleParam(name='required_input', value='文件'),))
        r = project(snapshot(checks=(c,)), model('不存在', cannot_do_id='AR_INPUT_CONTRACT'))
        self.assertEqual([a.anchor.status for a in r.annotations], ['field_only', 'missing'])
        self.assertEqual([a.kind for a in r.annotations], ['must_fix', 'suggestion'])

    def test_duplicate_quote_in_different_fields_is_not_deduped(self):
        a, b = loc('steps', 'description', 's1'), loc('steps', 'handoff_text', 's1')
        s = snapshot(mode='workflow', targets=(AnalysisTarget(target_id='t1', fields=(field('原句', a), field('原句', b))),))
        r = project(s, model('原句', a), model('原句', b))
        self.assertEqual(len(r.annotations), 2)

    def test_catalog_diagnostic_locations_follow_real_declaration_container(self):
        from app.services.runtime_capability_catalog_service import validate_catalog_selection
        candidates = [
            (dict(tool_runtime_tools=dict(enabled_tools=['unknown'])), 'tool_runtime_tools.enabled_tools.0'),
            (dict(skill_spec=dict(skill_config=dict(external_operations=[dict(connection_id='c', operation_id='o')]))), 'skill_spec.skill_config.external_operations.0'),
            (dict(workflow_definition=dict(format='unknown', nodes=[])), 'workflow_definition.format'),
        ]
        for candidate, path in candidates:
            with self.subTest(path=path):
                details = []
                self.assertEqual(validate_catalog_selection(candidate, dict(entries=[]), issue_details=details), validate_catalog_selection(candidate, dict(entries=[])))
                self.assertEqual(details[0]['location'], path)

    def test_template_resolution_error_remains_original_unprojected(self):
        from app.services.runtime_capability_catalog_service import validate_catalog_selection
        candidate = dict(skill_spec=dict(template=dict(id='unknown', version=999, variant='unknown')))
        details = []
        original = validate_catalog_selection(candidate, dict(entries=[]), issue_details=details)
        self.assertTrue(original)
        self.assertEqual(details[0]['message'], original[0])
        checks = checks_from_validator_details(details, owner_ref='runtime_capability_catalog_service.validate_catalog_selection', location=loc())
        r = project_annotations(snapshot(checks=checks), 't1')
        self.assertEqual(r.annotations, ())
        self.assertEqual(r.unprojected_checks, checks)
