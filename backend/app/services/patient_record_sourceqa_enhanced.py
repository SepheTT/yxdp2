"""Patient-only enhanced adapter; shared validators, no registry route mutation."""
import asyncio
import json
import re
import time

from app.services import document_source_limited_explanation_service as review
from app.services.patient_record_inline_images import MARKERS
from app.services.source_qa_contract import digest, parse_answer
from app.services.patient_record_models import MODEL

CONFIG_SOURCE = '病历单次调用显式 disabled（不读取全局设置）'
ANSWERABILITY_MODE_SOURCE = '沿用主系统配置（2026-09-28 核实）'
_CITATION = re.compile(r'\[(S[1-9][0-9]*)\]')


class ReviewSegmentCapacityError(ValueError):
    def __init__(self, segments):
        super().__init__('patient_record_review_segment_capacity_unavailable')
        self.segments = segments


def _handwriting_notices(segment, sources):
    notices = []
    seen = set()
    for ref in segment.get('evidence_unit_refs', []):
        unit = sources.get(ref) or {}
        raw = unit.get('evidence_text', unit.get('text', ''))
        if not isinstance(raw, str):
            continue
        for marker in unit.get('system_annotations') or []:
            if marker.get('kind') != 'handwriting_inline':
                continue
            offset = marker.get('char_offset')
            if type(offset) is not int or not 0 <= offset <= len(raw):
                continue
            excerpt = (raw[max(0, offset - 15):offset] + MARKERS['handwriting_inline']
                       + raw[offset:min(len(raw), offset + 15)]).replace('\n', ' ')
            if not isinstance(unit.get('page_no'), int):
                continue
            notice = f"引用原文含未识别的手写内容：'{excerpt}'（第 {unit['page_no']} 页），请核对原页"
            key = (unit.get('source_unit_id') or unit.get('candidate_id') or unit.get('chunk_id') or ref, offset)
            if key not in seen:
                seen.add(key)
                notices.append((key, notice, unit['page_no']))
    return notices


def _candidate_from_answer_body(body):
    """Partition losslessly into bounded, citation-local review segments."""
    def row(text, refs):
        return {'text': text, 'evidence_unit_refs': refs}

    def refs(text):
        return list(dict.fromkeys(_CITATION.findall(text)))

    def fits(text):
        return len(text) <= review.MAX_SEGMENT_CHARS and len(refs(text)) <= review.MAX_EVIDENCE_REFS_PER_SEGMENT

    def split_after(text, pattern):
        start, pieces = 0, []
        for match in re.finditer(pattern, text):
            pieces.append(text[start:match.end()])
            start = match.end()
        if start < len(text):
            pieces.append(text[start:])
        return [piece for piece in pieces if piece]

    def split_at_citations(text):
        pieces, start, seen = [], 0, set()
        for match in _CITATION.finditer(text):
            ref = match.group(1)
            if ref not in seen and len(seen) == review.MAX_EVIDENCE_REFS_PER_SEGMENT:
                pieces.append(text[start:match.start()])
                start, seen = match.start(), set()
            seen.add(ref)
        pieces.append(text[start:])
        return [piece for piece in pieces if piece]

    def split_hard(text):
        pieces = []
        while len(text) > review.MAX_SEGMENT_CHARS:
            limit = review.MAX_SEGMENT_CHARS
            punctuation = list(re.finditer(r'[。；，;,\n]', text[:limit]))
            cut = punctuation[-1].end() if punctuation else limit
            # Never cut through a citation token.
            for match in _CITATION.finditer(text):
                if match.start() < cut < match.end():
                    cut = match.start()
                    break
            if not cut:
                cut = limit
            pieces.append(text[:cut])
            text = text[cut:]
        if text:
            pieces.append(text)
        return pieces

    def bounded_pieces(text, level=0):
        if fits(text):
            return [text]
        # Prefer structural boundaries; preserve every delimiter with its text.
        boundaries = (r'\n[ \t]*\n', r'\n', r'[。！？!?；;]')
        if level < len(boundaries):
            pieces = split_after(text, boundaries[level])
            if len(pieces) > 1:
                return [part for piece in pieces for part in bounded_pieces(piece, level + 1)]
            return bounded_pieces(text, level + 1)
        return [part for piece in split_at_citations(text) for part in split_hard(piece)]

    # A heading starts a section; two empty lines end the previous section.
    boundaries = {0, len(body)}
    boundaries.update(m.start() for m in re.finditer(r'(?m)^ {0,3}#{1,6}[ \t]+', body))
    boundaries.update(m.end() for m in re.finditer(r'\n[ \t]*\n[ \t]*\n+', body))
    # Setext Markdown headings start at their title, too.
    boundaries.update(m.start() for m in re.finditer(r'(?m)^[^\n]+\n {0,3}(?:=+|-+)[ \t]*(?:\n|$)', body))
    positions = sorted(boundaries)
    segments = []
    for start, end in zip(positions, positions[1:]):
        section = body[start:end]
        chunks, offset = [], 0
        for match in re.finditer(r'\n[ \t]*\n', section):
            chunks.append(section[offset:match.end()])
            offset = match.end()
        if offset < len(section):
            chunks.append(section[offset:])
        groups, pending = [], ''
        for chunk in chunks:
            local_refs = refs(chunk)
            if local_refs:
                groups.append(row(pending + chunk, local_refs))
                pending = ''
            elif groups:
                groups[-1]['text'] += chunk
            else:
                pending += chunk
        if pending:
            groups.append(row(pending, []))
        for group in groups:
            segments.extend(row(piece, refs(piece)) for piece in bounded_pieces(group['text']))

    # An uncited heading introduces the following claim; an uncited tail uses
    # the nearest preceding cited introduction. Keep text and citation tokens
    # untouched, and never attach refs from outside a cited segment.
    index = 0
    while index < len(segments):
        segment = segments[index]
        if segment['evidence_unit_refs']:
            index += 1
            continue
        if index + 1 < len(segments) and fits(segment['text'] + segments[index + 1]['text']):
            segments[index + 1]['text'] = segment['text'] + segments[index + 1]['text']
            segments[index + 1]['evidence_unit_refs'] = refs(segments[index + 1]['text'])
            segments.pop(index)
            continue
        prior = next((s['evidence_unit_refs'] for s in reversed(segments[:index]) if s['evidence_unit_refs']), None)
        following = next((s['evidence_unit_refs'] for s in segments[index + 1:] if s['evidence_unit_refs']), None)
        segment['evidence_unit_refs'] = list(prior or following or [])
        index += 1

    if len(segments) > review.MAX_SEGMENTS:
        merged = []
        for segment in segments:
            if merged and fits(merged[-1]['text'] + segment['text']):
                merged[-1]['text'] += segment['text']
                merged[-1]['evidence_unit_refs'] = refs(merged[-1]['text']) or merged[-1]['evidence_unit_refs']
            else:
                merged.append(segment)
        segments = merged
    if not segments or any(not segment['evidence_unit_refs'] for segment in segments):
        raise ValueError('patient_record_review_reference_capacity_unavailable')
    for index, segment in enumerate(segments, 1):
        segment['segment_id'] = f'segment-{index}'
    if len(segments) > review.MAX_SEGMENTS:
        raise ReviewSegmentCapacityError(segments)
    return {'segments': segments, 'untrusted_draft_remarks': []}


def _publication_outcome(checked):
    rows = checked['segment_reviews']
    if (checked['support_assessment'] in {'unsupported', 'conflict'}
            or checked['applicability_boundary'] == 'overreaches_source_scope'
            or rows and all(row['verdict'] == 'conflict' for row in rows)):
        return 'withheld'
    if review.review_publication_outcome(checked) == 'verified':
        return 'verified'
    return 'published_with_notice'


def _failure_reason(exc):
    detail = getattr(exc, 'invalid_reason', getattr(exc, 'diagnostic', {}).get('kind', str(exc)))
    return f'{type(exc).__name__}:{detail}'[:300]


def _degradable(exc):
    messages, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        messages.append(str(exc).lower())
        exc = exc.__cause__ or exc.__context__
    message = ' '.join(messages)
    return not any(word in message for word in (
        'cancel', 'expired', 'consent', 'binding', 'forbidden', 'model_mismatch',
        'model_route', 'unauthorized', 'not_authorized', 'citation_changed', 'permission', 'offline_blocked', 'transmission',
        'patient_record_skill_route',
    ))


def _output_tool(role):
    if role in {'semantic_review', 'semantic_recheck'}:
        properties = {
            'candidate_hash': {'type': 'string'}, 'evidence_hash': {'type': 'string'},
            'support_assessment': {'type': 'string', 'enum': ['complete','partial','unsupported','conflict','unknown']},
            'answer_support': {'type': 'string', 'enum': ['direct','partial','none','unknown']},
            'task_completeness': {'type': 'string', 'enum': ['complete','partial','not_answered','unknown']},
            'applicability_boundary': {'type': 'string', 'enum': ['within_source_scope','overreaches_source_scope','not_applicable','unknown']},
            'segment_reviews': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False,
                'required': ['segment_id','verdict','evidence_refs'], 'properties': {
                    'segment_id': {'type': 'string'},
                    'verdict': {'type': 'string', 'enum': ['supported','unsupported','conflict','unknown']},
                    'evidence_refs': {'type': 'array', 'items': {'type': 'string'}}}}},
        }
        properties['issues'] = {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False,
            'required': ['segment_id', 'reason', 'missing_evidence'], 'properties': {
                'segment_id': {'type': ['string', 'null']}, 'reason': {'type': 'string', 'minLength': 1},
                'missing_evidence': {'type': 'string', 'minLength': 1}}}}
    elif role == 'revision':
        properties = {'kind': {'type': 'string', 'enum': ['answer']},
                      'body': {'type': 'string'},
                      'completeness': {'type': 'string', 'enum': ['answered','partial','insufficient']}}
    else:
        raise ValueError('source_qa_unknown_enhanced_role')
    return [{'type': 'function', 'function': {
        'name': f'submit_patient_sourceqa_{role}',
        'description': 'Submit the complete structured result.',
        'parameters': {'type': 'object', 'additionalProperties': False,
                       'required': [key for key in properties if key not in {'issues', 'candidate_hash', 'evidence_hash'}], 'properties': properties},
    }}]


class Enhanced:
    def __init__(self, *, frozen, resolve_target, checkpoint):
        self.frozen = frozen
        self.resolve_target = resolve_target
        self.checkpoint = checkpoint
        self.receipt = dict(answerability_runtime_mode='legacy',
                            answerability_runtime_mode_source=ANSWERABILITY_MODE_SOURCE,
                            semantic_review='not_performed', reviews=[], steps=[], revision_reason='',
                            publication_outcome='withheld', publication_issues=[], answer_segments=[])

    def save(self):
        self.checkpoint(enhanced=self.receipt)

    async def call(self, role, task, messages, deadline):
        from app.llm.chat_stream import stream_chat_completion_to_target
        from app.llm.client import _loads_jsonish_object
        if time.monotonic() >= deadline:
            raise TimeoutError('patient_record_enhanced_deadline')
        target = self.resolve_target(task_name=task, source_context={
            'run_id':self.frozen.get('patient_record_context',{}).get('qa_run_id'), 'role':role})
        if target.model_name != MODEL or target.qwen36_thinking_mode != 'disabled':
            raise ValueError('patient_record_enhanced_model_mismatch')
        route_task = target.task_name if self.frozen.get('patient_record_context', {}).get('general_run_id') else task
        step = dict(role=role, task_name=route_task, model=target.model_name,
                    model_source='病历专用精确 resolver，无回退', thinking='disabled',
                    thinking_source=target.qwen36_thinking_source, started_epoch=time.time(), elapsed_seconds=0, status='running')
        self.receipt['steps'].append(step)
        self.save()  # reserve before outbound, including failed attempts
        started = time.monotonic()
        raw, tool_raw, terminal = '', '', {}
        tool_result = None
        last_check = 0.0
        try:
            if len(json.dumps(messages, ensure_ascii=False).encode()) > self.frozen['max_input_bytes']:
                raise ValueError('source_qa_input_capacity_exceeded')
            async with asyncio.timeout(max(0.001, deadline-time.monotonic())):
                async for event in stream_chat_completion_to_target(target, messages=messages,
                        tools=_output_tool(role), tool_choice={'type':'function',
                            'function':{'name':f'submit_patient_sourceqa_{role}'}},
                        temperature=0, max_tokens=review.REVIEW_MAX_OUTPUT_TOKENS,
                        logical_call_id=f"patient-enhanced:{self.frozen.get('chat_session_id')}:{role}:{len(self.receipt['steps'])}",
                        emit_terminal_receipt=True):
                    if time.monotonic() - last_check > 0.25:
                        self.checkpoint()  # cancellation, binding; consent at resolver
                        last_check = time.monotonic()
                    if event.type == 'text': raw += str(event.data or '')
                    elif event.type == 'tool_call_delta': tool_raw += str(event.data.get('delta') or '')
                    elif event.type == 'tool_call_done':
                        if tool_result is not None or event.data.get('name') != f'submit_patient_sourceqa_{role}':
                            raise ValueError('source_qa_unexpected_tool_result')
                        tool_result = event.data.get('args')
                    elif event.type == 'terminal_receipt': terminal = dict(event.data or {})
            if terminal.get('stop_reason') not in {'stop','end_turn','toolUse'} or terminal.get('error_code'):
                raise ValueError('source_qa_transport_incomplete')
            try:
                result = tool_result if tool_result is not None else _loads_jsonish_object(raw)
            except (ValueError, json.JSONDecodeError) as exc:
                step['raw_excerpt'] = raw[:2000]
                raise ValueError('source_qa_invalid_json') from exc
            if role in {'semantic_review', 'semantic_recheck'}:
                self._last_review_raw = tool_raw or raw or json.dumps(result, ensure_ascii=False)
            step['status'] = 'completed'
            return result
        except Exception as exc:
            step.update(status='failed', error=f'{type(exc).__name__}:{exc}'[:240])
            if isinstance(exc, (ValueError, json.JSONDecodeError)) and (raw or tool_raw):
                step.setdefault('raw_excerpt', (tool_raw or raw)[:2000])
            raise
        finally:
            step.update(elapsed_seconds=time.monotonic()-started, terminal=terminal)
            self.save()

    async def before_generate(self, sources, deadline):
        from app.llm.client import get_llm_client
        from app.services.document_dual_layer_rag_service import (
            _assess_answerability_legacy, ANSWERABILITY_TASK, DocumentRagAnswerabilityResult,
        )
        def legacy_call(context, schema):
            if time.monotonic() >= deadline:
                raise TimeoutError('patient_record_enhanced_deadline')
            if len(json.dumps(context, ensure_ascii=False).encode()) > self.frozen['max_input_bytes']:
                raise ValueError('source_qa_input_capacity_exceeded')
            target = self.resolve_target(task_name=ANSWERABILITY_TASK, source_context={
                'run_id': self.frozen.get('patient_record_context', {}).get('qa_run_id'),
                'role': 'answerability',
            })
            if target.model_name != MODEL or target.qwen36_thinking_mode != 'disabled':
                raise ValueError('patient_record_enhanced_model_mismatch')
            route_kwargs = ({'route_task_name': target.task_name}
                            if self.frozen.get('patient_record_context', {}).get('general_run_id') else {})
            step = dict(role='answerability', task_name=route_kwargs.get('route_task_name', ANSWERABILITY_TASK), model=target.model_name,
                        model_source='病历专用精确 resolver，无回退', thinking='disabled',
                        thinking_source=target.qwen36_thinking_source, started_epoch=time.time(),
                        elapsed_seconds=0, status='running')
            self.receipt['steps'].append(step)
            self.save()
            started = time.monotonic()
            try:
                self.checkpoint()
                result, meta = get_llm_client().call_structured(
                    task_name=ANSWERABILITY_TASK, context=context,
                    output_model=DocumentRagAnswerabilityResult,
                    model_override=target.model_name, deterministic=True,
                    response_json_schema=schema, exact_resolved=target.resolved,
                    thinking_mode_override='disabled', source_context_override=target.source_context,
                    **route_kwargs,
                )
                self.checkpoint()
                if time.monotonic() >= deadline:
                    raise TimeoutError('patient_record_enhanced_deadline')
                step['status'] = 'completed'
                return result, meta
            except Exception as exc:
                step.update(status='failed', error=f'{type(exc).__name__}:{exc}'[:240])
                if hasattr(exc, 'raw_excerpt'):
                    step['raw_excerpt'] = exc.raw_excerpt[:2000]
                raise
            finally:
                step['elapsed_seconds'] = time.monotonic() - started
                self.save()
        candidates = [dict(unit, candidate_id=sid, evidence_tier='source_document') for sid,unit in sources.items()]
        try:
            result, meta = await asyncio.to_thread(_assess_answerability_legacy,
                question=self.frozen['question'], candidates=candidates,
                call_fn=lambda context: legacy_call(context, DocumentRagAnswerabilityResult.model_json_schema()),
                retry_call_fn=lambda context: legacy_call(context, None))
        except Exception as exc:
            self.checkpoint()  # Cancellation, consent/binding and run expiry remain authoritative.
            if not _degradable(exc):
                raise
            self.receipt.update(answerability={'status': 'skipped', 'reason': _failure_reason(exc)},
                                answerability_meta={'status': 'skipped'})
            self.save()
            # Omit advisory input entirely: no invented support, disposition or clarification.
            return None
        self.receipt.update(answerability=result, answerability_meta=meta)
        self.save()
        return result

    async def assess(self, answer, sources, deadline, role):
        from app.services.source_qa_service import model_sources, compact_model_payload
        try:
            candidate = _candidate_from_answer_body(answer['body'])
        except ReviewSegmentCapacityError as exc:
            # Keep the bounded pieces for the existing full-text publication
            # path, but never send an over-count candidate to the reviewer.
            self._candidate_segments = exc.segments
            self._review_sources = sources
            raise
        self._candidate_segments = candidate['segments']
        self._review_sources = sources
        if any(not s['evidence_unit_refs'] or len(s['evidence_unit_refs']) > review.MAX_EVIDENCE_REFS_PER_SEGMENT
               for s in candidate['segments']):
            raise ValueError('patient_record_review_reference_capacity_unavailable')
        candidate['candidate_hash'] = 'sha256:' + digest(candidate)
        # Mainline workset review includes every complete unit delivered to the
        # generator, including uncited read_context that may contradict it.
        cited = set(answer['source_ids'])
        evidence = [{**unit, 'usage': 'candidate_cited' if unit['citation'] in cited else 'read_context'}
                    for unit in model_sources(sources, self.frozen['version'])]
        system = review.WORKSET_REVIEWER_SYSTEM_PROMPT.replace(
            'Call document_source_quote exactly once with action=review or action=stop.',
            'Call the required structured review function exactly once.')
        projected = compact_model_payload(self.frozen, {'sources': evidence}, system)
        evidence = projected['sources']
        evidence_hash = 'sha256:' + digest(evidence)
        payload = {'question':self.frozen['question'], 'candidate':candidate,
                   'evidence':evidence, 'evidence_hash':evidence_hash}
        from app.services.patient_record_sourceqa_facts import model_materials
        if any('_record_fact_packet' in u for u in sources.values()):
            payload['record_materials'] = model_materials(sources)
            system += ('\n核验时可使用record_materials.platform_calculations中的平台确定性结果；'
                       '须逐字核对display、time_basis及其citations全部原文输入。整理字段仍只是候选，不能替代原文。')
        if 'recognition_policy' in projected:
            payload['recognition_policy'] = projected['recognition_policy']
        contract = ('通过 submit_patient_sourceqa_'+role+' 函数参数提交 JSON：'
                    'support_assessment（complete/partial/unsupported/conflict/unknown），'
                    'answer_support（direct/partial/none/unknown），'
                    'task_completeness（必须分别对应 complete/partial/not_answered/unknown），'
                    'applicability_boundary（within_source_scope/overreaches_source_scope/not_applicable/unknown），'
                    'segment_reviews（按 candidate 顺序逐段，保留 segment_id）:[{segment_id:"segment-1",verdict:"supported/unsupported/conflict/unknown",evidence_refs:[引用编号]}]。'
                    '只核验 candidate.segments；untrusted_draft_remarks 是不发布的无引用草稿，不要返回对应的 segment_review。'
                    '整段全部事实均有其标注的来源支持才可 supported；不要因整段内其他引用存在而替某个事实补证据。'
                    '若 partial 或存在非 supported 段落，请在 issues 中逐项说明 segment_id（整体缺口用 null）、reason、missing_evidence；具体指出原因和缺什么依据，不得编造。')
        self._last_review_raw = ''
        raw = await self.call(role, 'default_agent_turn_v1', [
            {'role':'system','content':system+'\n'+contract},
            {'role':'user','content':json.dumps(payload,ensure_ascii=False)}], deadline)
        try:
            if not isinstance(raw, dict):
                raise review.ReviewInvalidError('review_not_object')
            raw = dict(raw)
            diagnostics = raw.pop('issues', [])
            # This synchronous call has one server-frozen candidate and evidence
            # workset. Model echoing their hashes adds no security; bind the
            # server's values before the unchanged mainline validator runs.
            raw['candidate_hash'] = candidate['candidate_hash']
            raw['evidence_hash'] = evidence_hash
            # task_completeness is fully determined by answer_support in the
            # mainline contract; derive it instead of rejecting a redundant
            # mismatch (qwen often pairs answer_support=partial with complete).
            derived = {'direct': 'complete', 'partial': 'partial', 'none': 'not_answered',
                       'unknown': 'unknown'}.get(raw.get('answer_support'))
            if derived and raw.get('task_completeness') != derived:
                self.receipt.setdefault('verdict_normalizations', []).append(
                    {'role': role, 'task_completeness': [raw.get('task_completeness'), derived]})
                raw['task_completeness'] = derived
            # The provider does not enforce the schema enum. A per-segment
            # "partial" means "not fully verified": map it to the conservative
            # "unknown" (published only with an inline notice, never as verified).
            rows = raw.get('segment_reviews')
            if isinstance(rows, list):
                mapped = [row.get('segment_id') for row in rows if isinstance(row, dict) and row.get('verdict') == 'partial']
                raw['segment_reviews'] = [{**row, 'verdict': 'unknown'} if isinstance(row, dict) and row.get('verdict') == 'partial' else row
                                          for row in rows]
                if mapped:
                    self.receipt.setdefault('verdict_normalizations', []).append({'role': role, 'partial_to_unknown': mapped})
            checked = review._validated_review(candidate, raw, workset_refs=set(sources), answer_support_boundary=True)
            if checked.get('evidence_hash') != evidence_hash:
                raise ValueError('limited_explanation_review_evidence_mismatch')
            verdicts = {row['segment_id']: row['verdict'] for row in checked['segment_reviews']}
            valid_issues, dropped, seen = [], [], set()
            if not isinstance(diagnostics, list):
                dropped.append({'segment_id': None, 'reason': 'issues_not_list'})
                diagnostics = []
            for item in diagnostics:
                if not isinstance(item, dict) or set(item) != {'segment_id', 'reason', 'missing_evidence'}:
                    dropped.append({'segment_id': None, 'reason': 'issue_fields_invalid'})
                    continue
                segment_id = item['segment_id']
                if not (segment_id is None or isinstance(segment_id, str)):
                    reason = 'issue_segment_id_invalid'
                elif segment_id in seen:
                    reason = 'issue_segment_duplicate'
                elif segment_id is not None and segment_id not in verdicts:
                    reason = 'issue_segment_unknown'
                elif segment_id is not None and verdicts[segment_id] == 'supported':
                    reason = 'issue_targets_supported_segment'
                else:
                    reason = None
                for key in ('reason', 'missing_evidence'):
                    if not isinstance(item[key], str) or not item[key].strip() or len(item[key]) > 1000:
                        reason = reason or f'issue_{key}_invalid'
                if reason:
                    dropped.append({'segment_id': segment_id if isinstance(segment_id, str) else None,
                                    'reason': reason})
                    continue
                valid_issues.append(item)
                seen.add(segment_id)
        except ValueError as exc:
            step = next((step for step in reversed(self.receipt['steps']) if step.get('role') == role), None)
            if step is not None:
                step.update(status='failed', error=f'{type(exc).__name__}:{exc}'[:240],
                            invalid_reason=getattr(exc, 'invalid_reason',
                                                   getattr(exc, 'diagnostic', {}).get('kind', str(exc))),
                            raw_excerpt=(self._last_review_raw or json.dumps(raw, ensure_ascii=False))[:3000])
                self.save()
            raise
        self._review_diagnostics = [{**item, 'message': item['reason']} for item in valid_issues]
        self.receipt.setdefault('review_issues', []).append(valid_issues)
        if dropped:
            self.receipt.setdefault('review_issue_diagnostics', []).append({'role': role, 'dropped': dropped})
        self.receipt['reviews'].append(checked)
        self.save()
        return review.review_publication_outcome(checked) == "verified"

    async def assess_with_retry(self, answer, sources, deadline, role):
        for attempt in range(2):
            try:
                return await self.assess(answer, sources, deadline, role)
            except Exception as exc:
                self.checkpoint()
                if not _degradable(exc):
                    raise
                self.receipt.setdefault('review_failures', []).append(
                    {'role': role, 'attempt': attempt + 1, 'reason': _failure_reason(exc)})
                self.save()
                if isinstance(exc, ReviewSegmentCapacityError):
                    return None  # Retrying cannot reduce a frozen answer's segment count.
        return None

    async def finalize(self, answer, sources, deadline):
        from copy import deepcopy
        from app.services.source_qa_service import generation_system, model_sources, compact_model_payload, name_citation_outcome
        first = await self.assess_with_retry(answer, sources, deadline, 'semantic_review')
        if first is None:
            capacity = self.receipt.get('review_failures', [{}])[-1].get('reason', '').endswith(
                'patient_record_review_segment_capacity_unavailable')
            reason = ('候选段数超过核验上限，合并后仍超限；未发起核验，标注发布。' if capacity
                      else '独立核验不可用，重试一次后标注发布。')
            self.receipt.update(semantic_review='error', revision_reason=reason)
            result = self.publish(answer, unverified=True)
            self.save()
            return result
        if first:
            self.receipt['semantic_review'] = 'passed'
            result = self.publish(answer)
            self.save()
            return result
        original = (deepcopy(self._candidate_segments), deepcopy(self._review_diagnostics),
                    deepcopy(self.receipt['reviews'][-1]))
        self.receipt.update(semantic_review='rejected', revision_reason='首次语义核验未通过，执行一次修订。')
        self.save()
        try:
            system = generation_system(self.frozen['version'], self.frozen.get('operation_notice_policy'), self.frozen.get('evidence_policy'), self.frozen.get('answer_fidelity_policy'))+'\n仅修订回答，通过 submit_patient_sourceqa_revision 函数提交 answer JSON；不允许 lookup 或 table。'
            revision_payload = compact_model_payload(self.frozen, {'question':self.frozen['question'],
                    'candidate':answer, 'review':self.receipt['reviews'][-1],
                    'review_issues':self.receipt['review_issues'][-1],
                    'sources':model_sources(sources, self.frozen['version'])}, system)
            from app.services.patient_record_sourceqa_facts import model_materials
            if any('_record_fact_packet' in u for u in sources.values()):
                revision_payload['record_materials'] = model_materials(sources)
            raw = await self.call('revision', 'default_agent_turn_v1', [
                {'role':'system','content':system},
                {'role':'user','content':json.dumps(revision_payload,ensure_ascii=False)}], deadline)
            revised = parse_answer(json.dumps(raw,ensure_ascii=False),sources,transport_complete=True)
            if revised['kind'] != 'answer':
                raise ValueError('revision_must_be_answer')
            revised, _ = name_citation_outcome(revised,self.frozen,sources,can_correct=False)
            rechecked = await self.assess_with_retry(revised, sources, deadline, 'semantic_recheck')
            if rechecked is None:
                raise ValueError('semantic_recheck_unavailable_after_retry')
            self.receipt.update(semantic_review='revised' if rechecked else 'partial',
                                revision_reason='已修订一次，按重新核验结论处理。')
            result = self.publish(revised)
            if result is None:
                self.receipt.update(semantic_review='rejected', revision_reason='修订后核验明确否决，未发布正文。')
            return result
        except Exception as exc:
            self.checkpoint()
            if not _degradable(exc):
                raise
            self.receipt.update(semantic_review='revision_failed',
                                revision_reason=f'修订或重新核验失败，沿用修订前版本及核验结论：{_failure_reason(exc)}')
            self._candidate_segments, self._review_diagnostics, checked = original
            return self.publish(answer, checked=checked)
        finally:
            self.save()

    def publish(self, answer, *, unverified=False, checked=None):
        checked = checked or (self.receipt['reviews'][-1] if self.receipt['reviews'] else None)
        outcome = 'unverified_with_notice' if unverified else _publication_outcome(checked)
        if outcome == 'withheld':
            self.receipt.update(publication_outcome='withheld', publication_issues=[], answer_segments=[])
            return None
        segments = self._candidate_segments
        issues = [] if unverified else review.publication_issues(checked, self._review_diagnostics)
        if outcome == 'published_with_notice' and not issues:
            issues = [{'segment_id': None, 'verdict': 'unknown', 'reason': '核验未确认全部内容',
                       'missing_evidence': '请对照原文与原页'}]
        seen_markers = set()
        pages = set()
        notices = {}
        for segment in segments:
            local, repeated = [], False
            for key, notice, page in _handwriting_notices(segment, getattr(self, '_review_sources', {})):
                if key in seen_markers:
                    repeated = True
                else:
                    seen_markers.add(key)
                    pages.add(page)
                    local.append(notice)
            if repeated:
                local.append('含手写，见上')
            notices[segment['segment_id']] = local
        summary = (f"本答案引用的原文中有 {len(seen_markers)} 处未识别的手写内容"
                   f"（{'、'.join('第 ' + str(page) + ' 页' for page in sorted(pages))}），请核对原页") if seen_markers else ''
        self.receipt.update(publication_outcome=outcome,
                            publication_issues=issues,
                            handwriting_summary=summary,
                            answer_segments=[{'segment_id': s['segment_id'], 'text': s['text'],
                                              'handwriting_notices': notices[s['segment_id']]}
                                             for s in segments])
        def rendered_segment(segment):
            text = segment['text']
            notice = (review.publication_notice_text(
                [{**issue, 'verdict': 'unknown', 'reason': '与原文矛盾：' + issue['reason']}
                 if issue['verdict'] == 'conflict' else issue for issue in issues], segment['segment_id'])
                      if outcome == 'published_with_notice' else '')
            handwritten = ''.join('\n\n' + item for item in notices[segment['segment_id']])
            notice += handwritten
            if not notice:
                return text
            core = text.rstrip('\n')
            return core + notice + text[len(core):]
        body = (summary + '\n\n' if summary else '') + ''.join(rendered_segment(segment) for segment in segments)
        published = {**answer, 'body': body}
        return {**published, 'completeness': 'partial'} if outcome in {'published_with_notice', 'unverified_with_notice'} else published
