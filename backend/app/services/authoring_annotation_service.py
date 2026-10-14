"""PR1 pure projection and PR3 exact target analysis; no form API/business writes."""
from __future__ import annotations

import re

from app.schemas.authoring_annotations import (
    AnalysisSnapshot, AnalysisTarget, Anchor, Annotation, AnnotationProjection,
    Location, ModelAnnotationOutput, RuleEvidence, Utf16Range, content_hash,
)
from app.services.authoring_annotation_rules import build_cannot_do_catalog, location_of, render_rule


class AnnotationOutputError(ValueError):
    """Safe, fixed classification; never persist provider text or validation details."""

    def __init__(self, category: str):
        self.reason_code = 'analysis_' + category
        super().__init__(self.reason_code)


def parse_annotation_submission(response) -> ModelAnnotationOutput:
    import json
    from pydantic import ValidationError

    if response.get('finish_reason') not in ('tool_calls', 'stop'):
        raise AnnotationOutputError('invalid_finish_reason')
    if response.get('content'):
        raise AnnotationOutputError('non_empty_content')
    calls, raw = response.get('tool_calls'), response.get('raw_tool_calls')
    if not isinstance(calls, list) or len(calls) != 1 or not isinstance(raw, list) or len(raw) != 1:
        raise AnnotationOutputError('tool_call_count')
    if not isinstance(calls[0], dict) or calls[0].get('name') != 'submit_annotations':
        raise AnnotationOutputError('tool_call_name')
    arguments = calls[0].get('arguments')
    if not isinstance(arguments, str):
        raise AnnotationOutputError('arguments_type')
    try:
        values = json.loads(arguments)
    except (ValueError, TypeError):
        raise AnnotationOutputError('arguments_json') from None
    if not isinstance(values, dict) or set(values) != {'annotations', 'required_information'}:
        raise AnnotationOutputError('arguments_keys')
    try:
        return ModelAnnotationOutput.model_validate_json(arguments)
    except ValidationError:
        raise AnnotationOutputError('schema_error') from None


def utf16_length(text: str) -> int:
    return len(text.encode('utf-16-le', errors='surrogatepass')) // 2


def utf16_slice(text: str, start: int, end: int) -> str:
    if start < 0 or end < start or end > utf16_length(text):
        raise ValueError('invalid UTF-16 range')
    return text.encode('utf-16-le', errors='surrogatepass')[start * 2:end * 2].decode('utf-16-le', errors='surrogatepass')


def locate_quote(text: str, quote: str, *, platform: bool = False) -> Anchor:
    if not quote:
        if platform:
            return Anchor(status='field_only')
        raise ValueError('model quote must not be empty')
    matches, start = [], 0
    while (index := text.find(quote, start)) != -1:
        a, b = utf16_length(text[:index]), utf16_length(text[:index + len(quote)])
        if utf16_slice(text, a, b) != quote:
            raise ValueError('UTF-16 quote round-trip failed')
        matches.append(Utf16Range(start_utf16=a, end_utf16=b))
        start = index + 1  # Include overlapping occurrences, never select first.
    if len(matches) == 1:
        return Anchor(status='unique', **matches[0].model_dump(), matches=tuple(matches))
    return Anchor(status='ambiguous' if matches else 'missing', matches=tuple(matches))


def merged_highlight_ranges(annotations) -> tuple[Utf16Range, ...]:
    """One field at a time; merge display intervals, preserve annotation identities.

    Ambiguous matches remain in anchor.matches for explicit user navigation;
    they are never represented as a unique highlight.
    """
    locations = {Location(**a.model_dump(include={'section', 'step_id', 'field_key'})) for a in annotations}
    if len(locations) > 1:
        raise ValueError('highlight ranges must belong to one field')
    ranges = sorted((a.anchor.start_utf16, a.anchor.end_utf16) for a in annotations if a.anchor.status == 'unique')
    merged = []
    for start, end in ranges:
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return tuple(Utf16Range(start_utf16=a, end_utf16=b) for a, b in merged)


def _annotation_id(snapshot, values):
    return 'ann_' + content_hash(dict(snapshot_hash=snapshot.snapshot_hash, annotation=values))[:24]


def _platform_annotation(snapshot, item, field):
    problem, advice = render_rule(item)
    quote = item.check.span.quote if item.check.span else ''
    values = dict(**item.scope.model_dump(), quote=quote, kind='must_fix', category=item.category,
        problem=problem, advice=advice, source='platform', cannot_do_id=item.id,
        anchor=locate_quote(field.text, quote, platform=True),
        rule_evidence=RuleEvidence(code=item.check.code, owner_ref=item.predicate_ref, fact_hash=item.fact_hash))
    return Annotation(id=_annotation_id(snapshot, {k: v.model_dump() if hasattr(v, 'model_dump') else v for k, v in values.items()}), **values)


# Only prose is translated. Locations, quote bytes, anchors and identities stay
# intact so exact source navigation and ignored-annotation recovery still work.
_USER_TERMS = {
    'purpose': '用途', 'input': '输入说明', 'checks': '检查项和判断规则',
    'steps': '处理步骤', 'output': '输出要求', 'basis': '依据资料说明',
    'notes': '注意事项和举例', 'assets': '随附文件', 'files': '随附文件',
    'input_sample': '输入样例', 'output_sample': '输出样例',
    'template': '模板', 'reference': '参考文件', 'script': '脚本',
    'readme': '使用说明', 'file_id': '文件编号', 'file_hash': '文件校验信息',
    'basis_file_ids': '依据资料', 'field_key': '栏目', 'processing': '处理方式',
    'context': '相关信息', 'description': '这一步做什么',
    'handoff_text': '交出什么', 'skill_ref': '所选能力版本',
    'handling': '处理方式', 'workflow_configuration': '流程接线',
}
_USER_TERM_PATTERN = re.compile(
    r'(?<![A-Za-z0-9_])(' + '|'.join(map(re.escape, _USER_TERMS)) + r')(?![A-Za-z0-9_])',
    re.IGNORECASE,
)


def _user_words(text: str | None) -> str | None:
    return _USER_TERM_PATTERN.sub(lambda match: _USER_TERMS[match[0].lower()], text) if text is not None else None


def _column_original(location) -> bool:
    # Seven textarea originals have the section itself as their field key.
    # name/processing/assets are contextual facts, never another column quote.
    return location.step_id is None and location.field_key == location.section


def _visible_original(location, mode: str) -> bool:
    return _column_original(location) or (mode == 'workflow' and location.section == 'steps'
        and location.step_id is not None and location.field_key in {'description', 'handoff_text'})


def _user_facing_projection(projection: AnnotationProjection, *, mode: str) -> AnnotationProjection:
    annotations = []
    for annotation in projection.annotations:
        changes = {}
        changes['related_locations'] = tuple(ref for ref in annotation.related_locations if _visible_original(ref, mode))
        if annotation.source == 'model':
            changes.update(problem=_user_words(annotation.problem), advice=_user_words(annotation.advice))
        annotations.append(annotation.model_copy(update=changes))
    required = tuple(info.model_copy(update=dict(label=_user_words(info.label), reason=_user_words(info.reason)))
                     for info in projection.required_information)
    return projection.model_copy(update=dict(annotations=tuple(annotations), required_information=required))


def _user_facing_dependencies(dependencies):
    # Exact-name/header matching has already finished. Translating display words
    # earlier would change a model information request's presence/missing result.
    comparisons = tuple(item.model_copy(update=dict(
        label=_user_words(item.label), message=_user_words(item.message),
        model_information=item.model_information.model_copy(update=dict(
            label=_user_words(item.model_information.label), reason=_user_words(item.model_information.reason)))
            if item.model_information else None)) if item.layer == 'model_information' else item
        for item in dependencies.comparisons)
    return dependencies.model_copy(update={'comparisons': comparisons})


def _validate_model_locations(target: AnalysisTarget, output: ModelAnnotationOutput, *, mode: str):
    fields = {location_of(f): f for f in target.fields}
    related = {location_of(f): f for f in (*target.fields, *target.context)}
    for annotation in output.annotations:
        if location_of(annotation) not in fields:
            continue  # discarded in projection; its references never reach the user
        for ref in annotation.related_locations:
            field = related.get(location_of(ref))
            if field is not None and not _visible_original(field, mode):
                continue  # reject non-column references; projection discards them
            if field is None or ref.quote not in field.text:
                raise AnnotationOutputError('envelope_quote_mismatch')
    for info in output.required_information:
        field = fields.get(location_of(info))
        if field is None or info.quote not in field.text:
            raise AnnotationOutputError('envelope_quote_mismatch')
    return fields


def _associated(item, model, field):
    # id+words are insufficient. Only the original owner requirement/span can
    # associate a model location/quote with a deterministic issue. Empty/unknown
    # spans cannot be upgraded; the independent field-only issue still survives.
    span = item.check.span
    return (model.kind == 'must_fix' and model.cannot_do_id == item.id and
            item.scope == location_of(model) and span is not None and
            model.quote == span.quote and field.text[span.start:span.end] == model.quote)


def deduplicate_annotations(annotations, *, rule_ids=None) -> tuple[Annotation, ...]:
    """Mechanical identity only; platform authority wins a same-key duplicate."""
    result = {}
    if rule_ids is None:
        rule_ids = [a.cannot_do_id for a in annotations]
    if len(rule_ids) != len(annotations):
        raise ValueError('dedup identity count mismatch')
    for annotation, rule_id in zip(annotations, rule_ids):
        key = (location_of(annotation), annotation.quote, annotation.category, rule_id)
        previous = result.get(key)
        if previous is None or (previous.source != 'platform' and annotation.source == 'platform'):
            result[key] = annotation
    return tuple(result.values())


def _project_annotations(snapshot: AnalysisSnapshot, target_id: str,
                        model_output: str | ModelAnnotationOutput | None = None) -> AnnotationProjection:
    """Validate the whole target, project independent issues, then downgrade AI.

    Schema and reference quote violations fail the target. Foreign primary
    locations are discarded; missing primary quotes stay visible suggestions.
    No result claims analysis success, lifecycle freshness or generation authority.
    """
    target = next((t for t in snapshot.targets if t.target_id == target_id), None)
    if target is None:
        raise ValueError('unknown analysis target')
    output = (ModelAnnotationOutput.model_validate_json(model_output) if isinstance(model_output, str)
              else model_output if model_output is not None else ModelAnnotationOutput())
    if not isinstance(output, ModelAnnotationOutput):
        raise TypeError('model_output must be strict JSON or ModelAnnotationOutput')
    fields = _validate_model_locations(target, output, mode=snapshot.mode)
    catalog, unknown, unavailable = build_cannot_do_catalog(snapshot)
    items = [item for item in catalog if item.scope in fields]
    annotations = [_platform_annotation(snapshot, item, fields[item.scope]) for item in items]
    rule_ids = [item.id for item in items]
    for model in output.annotations:
        if location_of(model) not in fields:
            continue
        field = fields[location_of(model)]
        associated = next((item for item in items if _associated(item, model, field)), None)
        if associated:
            # Link to the existing issue. Model reasons/categories/advice never
            # appear on platform issues, including HIS id + an email reason.
            continue
        values = model.model_dump(exclude={'kind', 'cannot_do_id'})
        values.update(kind='suggestion', cannot_do_id=None, source='model', rule_evidence=None,
                      anchor=locate_quote(field.text, model.quote))
        annotations.append(Annotation(id=_annotation_id(snapshot, model.model_dump(mode='json')), **values))
        rule_ids.append(model.cannot_do_id if model.kind == 'must_fix' else None)
    return AnnotationProjection(form_draft_id=snapshot.form_draft_id, revision=snapshot.revision,
        form_hash=snapshot.form_hash, snapshot_hash=snapshot.snapshot_hash,
        dependency_hash=snapshot.dependency_hash, target_id=target_id,
        platform_snapshot=snapshot.platform_snapshot, route_provenance=snapshot.route_provenance,
        annotations=deduplicate_annotations(annotations, rule_ids=rule_ids), required_information=output.required_information,
        unprojected_checks=tuple(c for c in unknown if c.location in fields),
        unavailable_checks=tuple(c for c in unavailable if c.location in fields))


def project_annotations(snapshot: AnalysisSnapshot, target_id: str,
                        model_output: str | ModelAnnotationOutput | None = None) -> AnnotationProjection:
    return _user_facing_projection(_project_annotations(snapshot, target_id, model_output), mode=snapshot.mode)


# PR3: target-level exact calls. These methods accept trusted offline snapshots;
# the persisted form adapter and HTTP surface are deliberately left to PR4.
ABILITY_CONTEXT_DEPENDENCIES = {
    'purpose': ('input', 'checks', 'steps', 'output'),
    'input': ('purpose', 'checks', 'steps', 'output'),
    'checks': ('purpose', 'input', 'steps', 'output', 'basis', 'notes'),
    'steps': ('purpose', 'input', 'checks', 'output', 'notes'),
    'output': ('purpose', 'checks', 'steps', 'notes'),
    'basis': ('purpose', 'checks'),
    'notes': ('purpose', 'checks', 'steps', 'output'),
}


class AuthoringAnnotationAnalysisService:
    def __init__(self, *, store=None, llm_client=None, clock=None):
        import time
        from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore
        from app.llm.client import LLMClient
        self.store = store if store is not None else GeneralAuthoringDraftStore()
        self.llm = llm_client if llm_client is not None else LLMClient()
        self.clock = clock if clock is not None else time.time

    @staticmethod
    def dependency_hash(dependencies):
        return content_hash([d.model_dump(mode='json') for d in dependencies])

    @staticmethod
    def _route(conn):
        from app.services.authoring_model_governance import resolve_authoring_route, route_provenance
        from app.core.forbidden_models import assert_model_allowed, assert_api_base_allowed
        resolved = resolve_authoring_route(conn)
        assert_model_allowed(resolved.model_id, resolved.model_name, where='authoring annotations')
        assert_api_base_allowed(resolved.api_base, where='authoring annotations')
        return resolved, route_provenance(conn, resolved)

    @staticmethod
    def _bind(snapshot, provenance):
        from app.schemas.authoring_annotations import RouteProvenance
        from app.services.general_authoring_draft_store import DraftConflict
        route = RouteProvenance.model_validate({k: provenance[k] for k in RouteProvenance.model_fields})
        if snapshot.route_provenance is not None and snapshot.route_provenance != route:
            raise DraftConflict('analysis_route_conflict')
        return snapshot.model_copy(update={'route_provenance': route})

    @staticmethod
    def _inputs(snapshot, dependencies):
        from app.services.general_authoring_draft_store import DraftConflict
        if (len({d.target_id for d in dependencies}) != len(dependencies) or
                {d.target_id for d in dependencies} != {t.target_id for t in snapshot.targets} or
                AuthoringAnnotationAnalysisService.dependency_hash(dependencies) != snapshot.dependency_hash):
            raise DraftConflict('analysis_dependency_conflict')
        identities = [(t.fields[0].section, t.fields[0].step_id) for t in snapshot.targets]
        if len(set(identities)) != len(identities):
            raise DraftConflict('analysis_target_split')
        if snapshot.mode == 'ability':
            originals = {location_of(f): f for t in snapshot.targets for f in (*t.fields, *t.context)}
            for target in snapshot.targets:
                if len(target.fields) != 1:
                    raise DraftConflict('analysis_target_split')
                section = target.fields[0].section
                supplied = {location_of(f) for f in target.context}
                required = {loc for loc in originals if loc.section in ABILITY_CONTEXT_DEPENDENCIES[section]}
                if not required <= supplied:
                    raise DraftConflict('analysis_context_incomplete')
        # PR2 contract diagnostics must be present in the same immutable rule
        # snapshot; silently dropping these would hide a real platform issue.
        for dependency in dependencies:
            if dependency.contract.status == 'verified' and any(
                    c not in snapshot.platform_snapshot.checks for c in dependency.contract.validator_checks):
                raise DraftConflict('analysis_contract_checks_missing')
        return {d.target_id: d for d in dependencies}

    @staticmethod
    def _envelope(snapshot, target_id, dependency, output=None, usage=None):
        from app.schemas.authoring_analysis import TargetAnalysisEnvelope
        from app.services.authoring_dependency_service import compare_dependencies
        projection = _project_annotations(snapshot, target_id, output)
        comparison = compare_dependencies(dependency.contract, dependency.sample,
            mapping=dependency.mapping, required_information=projection.required_information)
        return TargetAnalysisEnvelope(projection=_user_facing_projection(projection, mode=snapshot.mode),
            dependencies=_user_facing_dependencies(comparison), usage=usage)

    @staticmethod
    def _state(payload):
        import json
        from app.schemas.authoring_analysis import AnalysisState, TargetAnalysisState, TargetAnalysisEnvelope
        def public_envelope(values):
            envelope = TargetAnalysisEnvelope.model_validate_json(json.dumps(values))
            # Redis may still contain projections generated before this policy.
            # Normalize on read without rewriting the frozen snapshot or state.
            projection = _user_facing_projection(envelope.projection, mode=payload['frozen_snapshot']['mode'])
            return envelope.model_copy(update={'projection': projection,
                'dependencies': _user_facing_dependencies(envelope.dependencies)})

        targets = tuple(TargetAnalysisState(**{k: t[k] for k in (
            'target_id', 'status', 'reason_code', 'attempt_id', 'attempt_count', 'model_analyzed')},
            attempts_json=json.dumps(t['attempts'], ensure_ascii=False, sort_keys=True),
            envelope=public_envelope(t['envelope']))
            for t in payload['targets'])
        no_issues = all(not t.envelope.projection.annotations and
                        not t.envelope.projection.unprojected_checks and
                        not t.envelope.projection.unavailable_checks and
                        all(c.status in ('present', 'not_applicable')
                            for c in t.envelope.dependencies.comparisons) for t in targets)
        complete = payload['status'] == 'completed' and any(t.model_analyzed for t in targets)
        message = ('没发现明显问题' if payload['full_scope'] else '仅分析所选栏目，没发现明显问题') if complete and no_issues else None
        return AnalysisState(**{k: payload[k] for k in ('analysis_id', 'form_draft_id', 'revision',
            'form_hash', 'snapshot_hash', 'dependency_hash', 'status', 'full_scope', 'started_at', 'deadline')},
            scope=tuple(payload['scope']), targets=targets, message=message)

    def begin(self, conn, *, user_id, request_id, snapshot, dependencies, targets=None, form_metadata=None):
        from app.core.config import get_settings
        from app.services.general_authoring_draft_store import DraftConflict
        dependency_map = self._inputs(snapshot, dependencies)
        _, provenance = self._route(conn)
        snapshot = self._bind(snapshot, provenance)
        scope = tuple(t.target_id for t in snapshot.targets) if targets is None else tuple(targets)
        if not request_id or not scope or len(set(scope)) != len(scope) or not set(scope) <= set(dependency_map):
            raise DraftConflict('analysis_scope_invalid')
        analysis_id = 'ana_' + content_hash(dict(owner=user_id, form=snapshot.form_draft_id,
                                                  request=request_id))[:32]
        now = self.clock()
        target_states = []
        for target_id in scope:
            target = next(t for t in snapshot.targets if t.target_id == target_id)
            nonempty = any(f.text.strip() for f in target.fields)
            target_states.append(dict(target_id=target_id, status='pending' if nonempty else 'completed',
                reason_code=None if nonempty else 'empty_target', attempt_id=None, attempt_count=0,
                attempts={}, model_analyzed=False,
                envelope=self._envelope(snapshot, target_id, dependency_map[target_id]).model_dump(mode='json')))
        payload = dict(analysis_id=analysis_id, form_draft_id=snapshot.form_draft_id, revision=snapshot.revision,
            form_hash=snapshot.form_hash, snapshot_hash=snapshot.snapshot_hash, dependency_hash=snapshot.dependency_hash,
            status='ready' if any(t['status'] == 'pending' for t in target_states) else 'completed',
            scope=list(scope), full_scope=set(scope) == set(dependency_map), started_at=now,
            deadline=now + get_settings().general_authoring_turn_budget_seconds, targets=target_states,
            request_hash=content_hash(dict(snapshot=snapshot.snapshot_hash, scope=scope)), route=provenance,
            frozen_snapshot=snapshot.model_dump(mode='json'),
            frozen_dependencies=[d.model_dump(mode='json') for d in dependencies])
        if form_metadata is not None:
            payload.update(form_metadata)
        return self._state(self.store.create_analysis(user_id=user_id, payload=payload))

    def get(self, *, user_id, form_id, analysis_id):
        return self._state(self.store.get_analysis(user_id=user_id, form_id=form_id,
                            analysis_id=analysis_id, now=self.clock()))

    def cancel(self, *, user_id, form_id, analysis_id):
        return self._state(self.store.cancel_analysis(user_id=user_id, form_id=form_id,
                               analysis_id=analysis_id, now=self.clock()))

    def stale(self, *, user_id, form_id, analysis_id):
        return self._state(self.store.stale_analysis(user_id=user_id, form_id=form_id,
                              analysis_id=analysis_id, now=self.clock()))

    def analyze_target(self, conn, *, user_id, analysis_id, snapshot, dependencies, target_id, attempt_id, should_continue=None):
        import json
        import httpx
        from app.core.general_authoring_limits import AUTHORING_MAX_MESSAGE_CHARS
        from app.core.forbidden_models import ForbiddenModelError
        from app.llm.client import LLMCallCancelled
        from app.llm.prompt_loader import load_prompt
        from app.schemas.authoring_analysis import AnalysisUsage
        from app.schemas.authoring_annotations import ModelAnnotationOutput
        from app.services.authoring_model_governance import legacy_or_current_route_matches
        from app.services.general_authoring_draft_store import DraftConflict, DraftNotFound
        dependency_map = self._inputs(snapshot, dependencies)
        current = self.store.get_analysis(user_id=user_id, form_id=snapshot.form_draft_id,
                                         analysis_id=analysis_id, now=self.clock())
        snapshot = self._bind(snapshot, current['route'])
        if not attempt_id or len(attempt_id) > 128:
            raise DraftConflict('analysis_attempt_invalid')
        current, claimed = self.store.claim_analysis_target(user_id=user_id, form_id=snapshot.form_draft_id,
            analysis_id=analysis_id, target_id=target_id, attempt_id=attempt_id,
            snapshot_hash=snapshot.snapshot_hash, now=self.clock())
        if not claimed:
            return self._state(current)
        target = next(t for t in snapshot.targets if t.target_id == target_id)
        source_id = f'general_authoring_analysis:{analysis_id}:{target_id}:{attempt_id}'
        status, reason, envelope, usage = 'failed', 'analysis_failed', None, None
        out_of_target_dropped = 0

        def continuing():
            if should_continue is not None and not should_continue():
                return False
            try:
                value = self.store.get_analysis(user_id=user_id, form_id=snapshot.form_draft_id,
                                                analysis_id=analysis_id, now=self.clock())
            except DraftNotFound:
                return False
            t = next(t for t in value['targets'] if t['target_id'] == target_id)
            return (value['snapshot_hash'] == snapshot.snapshot_hash and t['status'] == 'running'
                    and t['attempt_id'] == attempt_id and self.clock() < value['deadline'])

        def exact_route():
            resolved, provenance = self._route(conn)
            if not legacy_or_current_route_matches(current['route'], provenance):
                raise DraftConflict('analysis_route_changed')
            return resolved

        try:
            resolved = exact_route()
            context = dict(target=target.model_dump(mode='json'), mode=snapshot.mode,
                processing_kind=snapshot.processing_kind,
                platform_snapshot=snapshot.platform_snapshot.model_dump(mode='json'),
                cannot_do_catalog=[item.model_dump(mode='json') for item in build_cannot_do_catalog(snapshot)[0]],
                dependency=dependency_map[target_id].model_dump(mode='json'))
            text = json.dumps(context, ensure_ascii=False, sort_keys=True)
            if len(text) > AUTHORING_MAX_MESSAGE_CHARS:
                raise DraftConflict('analysis_input_too_long')
            prompt = load_prompt('tasks', 'authoring_annotations_v1')
            if not prompt:
                raise DraftConflict('analysis_prompt_unavailable')
            schema = ModelAnnotationOutput.model_json_schema()
            schema['required'] = ['annotations', 'required_information']
            if not continuing():
                raise LLMCallCancelled('analysis_not_active')
            response = self.llm.chat_tools_exact(task_name='general_capability_authoring_v1', resolved=resolved,
                messages=[{'role': 'system', 'content': prompt}, {'role': 'user', 'content': text}],
                tools=[{'type': 'function', 'function': {'name': 'submit_annotations',
                        'description': '提交当前目标的批注和信息需求；不执行任何业务操作。',
                        'parameters': schema}}],
                source_context={'source_kind': 'sandbox', 'source_id': source_id, 'user_id': user_id},
                budget_seconds=max(0.0, current['deadline'] - self.clock()), should_continue=continuing)
            usage = AnalysisUsage(logical_call_id=response['logical_call_id'], request_hash=response['request_hash'],
                finish_reason=response.get('finish_reason') or 'missing',
                final_usage_json=json.dumps(response['usage'], ensure_ascii=False, sort_keys=True),
                audit_source_id=source_id, prompt_hash=content_hash(prompt), input_hash=content_hash(context))
            if not continuing():
                raise LLMCallCancelled('analysis_not_active')
            exact_route()
            output = parse_annotation_submission(response)
            fields = {location_of(f) for f in target.fields}
            out_of_target_dropped = sum(location_of(a) not in fields for a in output.annotations)
            try:
                envelope = self._envelope(snapshot, target_id, dependency_map[target_id], output, usage)
            except AnnotationOutputError:
                raise
            except (ValueError, TypeError, KeyError):
                raise AnnotationOutputError('envelope_error') from None
            status, reason = 'completed', None
        except httpx.TimeoutException:
            reason = 'analysis_timeout'
        except LLMCallCancelled:
            reason = 'analysis_cancelled_or_expired'
        except (DraftConflict, ForbiddenModelError) as exc:
            reason = str(exc) if isinstance(exc, DraftConflict) else 'analysis_forbidden_route'
        except AnnotationOutputError as exc:
            reason = exc.reason_code
        except (ValueError, TypeError, KeyError):
            reason = 'analysis_invalid_output'
        except Exception:
            # Provider/qualification failures cannot become a "no issues" result.
            # Deliberately retain no raw exception text or provider secrets.
            reason = 'analysis_route_or_provider_unavailable'
        if should_continue is not None:
            should_continue()  # Recheck PG immediately before the Redis commit CAS.
        value = self.store.finish_analysis_target(user_id=user_id, form_id=snapshot.form_draft_id,
            analysis_id=analysis_id, target_id=target_id, attempt_id=attempt_id, status=status, reason_code=reason,
            envelope=envelope.model_dump(mode='json') if envelope else None,
            usage=usage.model_dump(mode='json') if usage else None,
            out_of_target_dropped=out_of_target_dropped,
            model_analyzed=status == 'completed', now=self.clock())
        return self._state(value)
