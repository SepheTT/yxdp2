"""Bound record input preparation on the generic delivery/budget lifecycle.

Only navigation and old report projection are record-specific. No DeliverySet,
material-plan execution or record model-attempt envelope is installed here.
"""
import re
from copy import deepcopy
from types import SimpleNamespace

from fastapi import HTTPException
from app.services.material_blocks.skill_input import RecordSkillInput, config, default_plan, CATALOGUE_INPUT_RATIO, medication_summary
from app.services.material_blocks.transaction import material_connection_scope
from app.services.material_blocks.assembly import MATERIAL_FETCH, MATERIAL_CACHE
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.tool_runtime.document_delivery import DocumentDelivery, encoded
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB


DIRECTORY_INSTRUCTION = ('本次病历较大，首条只交付{directory}计数（material_summary）；用药清单未随本消息交付。'
    'patient_record_medication_list 按 cursor 分页读取用药清单（page_size 不超过100，has_more=true 时用 next_cursor 继续）；'
    '目录其他页与章节用 read_skill_kb_section（source_kind=record, operation=directory, level, cursor）翻页；'
    '原文用通用读节/续读工具按需读取。导航不能引用，原文只有实际交付后可引用；没取到清单或原文的对象写未检查，不得推测。')


def correctable_record_error(adapter, name, args, exc):
    """A record tool's argument error the model can fix, as its tool result; None when fatal.

    The single record tool boundary for every record input adapter. Authority
    is rechecked first, so a scope or identity failure still ends the run.
    """
    from app.services.check_items_contract import ItemIdentityError
    from app.services.patient_record_run_context import revalidate
    from app.services.tool_runtime.registry import ToolDispatchResult
    record_tool = name.startswith('patient_record_') or (
        name in ('read_skill_kb_section', 'search_skill_kb') and args.get('source_kind') == 'record')
    correctable = (isinstance(exc, (ValueError, TypeError)) and not isinstance(exc, ItemIdentityError)
        or isinstance(exc, HTTPException) and (exc.status_code == 422
            or exc.detail == 'PATIENT_RECORD_SOURCE_INVALID'))
    if not record_tool or not correctable:
        return None
    revalidate(adapter.conn, adapter.context)
    reason = _argument_error_reason(exc)
    # Without the actual reason the model retries the same call until the
    # repeat guard stops the run.
    key = reason.upper()
    if args.get('continuation') and 'CURSOR' in key:
        key += ' CONTINUATION'  # continuation tokens are resolved as stored cursors
    if adapter.context.get('source_kind') == 'mda_medcase':
        if args.get('continuation') and 'SOURCE_INVALID' in key:
            key += ' CONTINUATION'
        hint = next((text for code, text in SNAPSHOT_ARGUMENT_HINTS if code in key), SNAPSHOT_READ_HINT)
    else:
        hint = next((text for code, text in ARGUMENT_HINTS if code in key), GENERIC_ARGUMENT_HINT)
    return ToolDispatchResult(dict(ok=False, error='record_tool_arguments_invalid',
        error_code='record_tool_arguments_invalid', reason=reason, retryable=True, citation_eligible=False,
        notice='请修正参数后重试：' + hint))


KEYWORDS_HINT = ('KEYWORDS', 'keywords 须为非空词语列表，每个词不超过 100 字。')
ARGUMENT_HINTS = (
    ('CONTINUATION', 'continuation 只能使用本运行最近返回的有效值，未知或失效时去掉 continuation 并按页码重新读取。'),
    ('CURSOR', 'cursor 只能填同一工具上一次返回的 next_cursor，且其余参数（keywords、include_other_text、category、page_size 等）'
        '必须与上一次完全相同；要换关键词或每页条数，就去掉 cursor 从第一页重新查。'),
    KEYWORDS_HINT,
)
GENERIC_ARGUMENT_HINT = ('先查目录确认物理页码和单元ID；非表格单元使用 representation=full_text；'
    'continuation 只能使用本运行最近返回的有效值，未知或失效时去掉 continuation 并按页码重新读取；'
    '分页范围和数值须符合工具参数约束。')
SNAPSHOT_READ_HINT = ('用 patient_record_read_original 按目录用 unit_id 读单个单元、unit_ids 读多个单元、'
    'start_unit_id/end_unit_id 读同文书内的连续范围，或用 record_document_id 读文书。'
    '用本运行最近返回的有效 continuation 续读。')
SNAPSHOT_ARGUMENT_HINTS = (
    ('CONTINUATION', '请去掉失效的 continuation，从目录重新定位。' + SNAPSHOT_READ_HINT),
    ('SOURCE_UNSUPPORTED', '请去掉 page_no，使用 representation=full_text。' + SNAPSHOT_READ_HINT),
    ('UNIT_RANGE_INVALID', '端点须按目录顺序且同属一份文书；填写 record_document_id 时须与端点归属一致。'
        '范围不能与 unit_id、unit_ids、continuation 或 source_ref 混用。' + SNAPSHOT_READ_HINT),
    ('CURSOR', '翻查目录或搜索时用同一工具返回的 next_cursor，并保持筛选和 page_size；更改筛选时去掉 cursor。'),
    KEYWORDS_HINT,
)


def _argument_error_reason(exc):
    """The error code or failing parameter names; never argument values or record text."""
    from pydantic import ValidationError
    if isinstance(exc, ValidationError):
        return ';'.join(f"{'.'.join(str(p) for p in e['loc'])}:{e['type']}" for e in exc.errors())[:300]
    detail = str(exc.detail if isinstance(exc, HTTPException) else exc.args[0] if exc.args else '')
    return detail if re.fullmatch(r'[A-Za-z0-9_.:-]{1,120}', detail) else type(exc).__name__


class BoundDocumentInput(RecordSkillInput):
    # Bound reads keep every frozen object location as the delivery contract.
    DELIVERY_LOCATIONS = None

    def __init__(self, *, conn, run_id, context, version, tool_set, registry, loop_budget,
                 prompt, user_input, cancelled=lambda:False):
        from app.services.patient_record_bound_snapshot import frozen_context
        self.conn, self.run_id, self.context = conn, run_id, frozen_context(context)
        self.version, self.tool_set, self.loop_budget = version, tool_set, loop_budget
        self.cancelled, self.steps = cancelled, []
        if (context.get('directory') or {}).get('limit_hits'):
            self.steps.append(dict(tool='document_structure_scope',
                limit_hits=deepcopy(context['directory']['limit_hits'])))
        # This adapter intentionally does not run the material-plan constructor.
        # Shared report projection still tracks objects explicitly requested later.
        self.requested_object_ids = set()
        from app.services.record_per_object_fanout import enabled, child_scope
        self.packet = version.get("_packet_snapshot") is not None
        self.per_object = enabled(version) or self.packet
        self.object_scope = child_scope(conn, run_id) if self.per_object else None
        self.registry = registry or HostReceiptRegistry(request_id=run_id, scope=SCOPE_SKILL_KB, run_id=run_id)
        self.registry.windowed_delivery = True
        self.delivery = DocumentDelivery(self.registry, loop_budget, self.steps)
        from app.services.material_blocks import supplements
        self.supplement_files = supplements.frozen_inputs(conn, run_id)
        self.preparation = SimpleNamespace(enumerated_objects={}, navigation_pages={}, enumeration_complete={})
        self.materials, self.prefetch_messages = [], []
        self.input_mode, self.withheld_materials = 'fast', []
        medication_pages, directory_pages = [], []
        self.enumeration_pages = {}
        self.last_output_hash = None
        from app.services.check_items_contract import declaration
        contract = declaration(version)
        self.source_rows = bool(contract and contract['object_collection'] == 'record_source_rows')
        record_limits = None
        if self.source_rows:
            frozen = version.get('_packet_snapshot')
            if frozen is None or frozen['mode'] != 'per_check_packet/v2':
                raise ValueError('record_source_rows_requires_packet_v2')
            from app.services.packet_v2_input import source_enumeration_coverage
            from app.services.patient_record_snapshots import bound_source_rows
            from app.services.skill_reference_scope_service import meta
            inspected = bool((meta(version).get('form_source') or {}).get('runtime_bridge'))
            fixed = frozen if frozen['fact_preparation'].get('calculation_plan') else None
            last_source_check = None

            def calculation_checkpoint():
                nonlocal last_source_check
                from time import monotonic
                from app.services.patient_record_run_context import revalidate
                from app.services.packet_v2_transport import check_stop
                from app.services.tool_loop_budget import ToolLoopBudgetExceeded
                if loop_budget.remaining() <= loop_budget.reserve_seconds:
                    raise ToolLoopBudgetExceeded('time_cap')
                now = monotonic()
                if last_source_check is None or now-last_source_check >= 0.25:
                    check_stop(conn, run_id)
                    revalidate(conn, self.context)
                    last_source_check = now

            self.source_enumeration, self.source_snapshot = bound_source_rows(conn, self.context, frozen['source_rows'],
                inspected_scope=inspected, source_field_projection=frozen.get('source_field_projection'),
                **(dict(fixed_snapshot=fixed, checkpoint=calculation_checkpoint) if fixed else {}))
            if (loop_budget.frozen_limits is not None and loop_budget.frozen_limits.get('packet_v2')
                    and loop_budget.frozen_limits.get('route') == 'record' and conn is not None and self.object_scope is None):
                from app.services.runtime_limits import freeze_packet_record_time_budget, apply_budget
                record_limits = freeze_packet_record_time_budget(conn, run_id,
                    objects=len(self.source_enumeration['objects']))
                apply_budget(loop_budget, record_limits, objects=len(self.source_enumeration['objects']))
                conn.commit()  # Publish the exact denominator before post-enumeration CPU work.
            self.steps.append(dict(step='record_source_rows_enumeration',
                **source_enumeration_coverage(self.source_enumeration, frozen)))
        from app.services.material_blocks.contracts import validate_plan
        from app.core.database import loads_json
        self.plan = validate_plan(config(version).get('material_plan') or default_plan(),
            version.get('input_schema') or loads_json(version.get('input_schema_json'),{}))
        limits = self.plan['limits']
        if loop_budget.frozen_limits is None:
            from app.services.material_blocks.run_budget import LIMITS
            for key in ('max_prompt_tokens', 'max_total_prompt_tokens', 'max_run_seconds', 'stop_supplement_seconds'):
                limits[key] = min(limits[key], LIMITS[key])
            loop_budget.max_input = min(loop_budget.max_input, limits['max_prompt_tokens'])
            loop_budget.max_seconds = min(loop_budget.max_seconds, limits['max_run_seconds'])
            loop_budget.max_total_input = min(loop_budget.max_total_input or limits['max_total_prompt_tokens'],
                                            limits['max_total_prompt_tokens'])
        loop_budget.reserve_seconds = min(loop_budget.reserve_seconds,loop_budget.max_seconds)
        if self.object_scope is not None:
            loop_budget.max_attempts = limits['max_model_attempts_total']
            declared = (config(version).get('material_plan') or {}).get('limits') or {}
            source = 'skill_declared' if declared.get('max_model_attempts_total') == loop_budget.max_attempts else 'platform_default'
            loop_budget.limit_provenance['max_attempts'] = dict(source=source,
                origin=source, constraints=[dict(key='max_model_attempts_total',
                    value=loop_budget.max_attempts, source=source)])
        self._install_tools()
        loop_budget.bind_delivery(self.delivery)
        loop_budget.output_observer = self.observe_output
        # Freeze all unfiltered navigation pages before choosing original text.
        # No top-k, block-count or prefetch-response cap can truncate the set.
        cache = MATERIAL_CACHE.set({})
        fetch = MATERIAL_FETCH.set(True)
        try:
            cursor = 0
            seen = set()
            while True:
                if cursor in seen:
                    raise ValueError('record_medication_navigation_no_progress')
                seen.add(cursor)
                if self.source_rows:
                    payload = dict(ok=True, items=list(self.source_enumeration['objects'].values()), next_cursor=None, status='complete')
                elif self.object_scope is not None:
                    payload = dict(ok=True, **{k:self.context[k] for k in
                        ('general_run_id','encounter_id','version_id','parse_run_id')},
                        items=[deepcopy(self.object_scope['object'])],next_cursor=None,status='complete')
                else:
                    payload = self.dispatch('patient_record_medication_list', dict(cursor=cursor,page_size=50)).payload
                if self.per_object and self.object_scope is None and not self.source_rows:
                    from app.services.patient_record_medication_tool import complete_material_entries
                    payload['items'] = complete_material_entries(self.context, payload.get('items', []))
                if self.object_scope is not None:
                    obj = self.object_scope['object']
                    payload['items'] = [{k:deepcopy(obj[k]) for k in ('entry_id','name','source_role') if k in obj}]
                    payload['items'][0].update(sources=deepcopy(obj.get('sources', [])[:8]),
                        source_locations_pending=max(0,len(obj.get('sources', []))-8))
                self.returned('patient_record_medication_list', payload, dict(cursor=cursor,page_size=50))
                self.prefetch_messages.append(dict(role='user',content=encoded(payload)))
                medication_pages.append(payload)
                for row in ([self.object_scope['object']] if self.object_scope is not None else payload.get('items', [])):
                    if not row.get('entry_id'):
                        raise ValueError('record_medication_navigation_fragment_unavailable')
                    key = row['entry_id']
                    self.delivery.expected[key] = deepcopy(row)
                    locations = [dict(s, start=s.get('start',s.get('char_start')),
                        end=s.get('end',s.get('char_end'))) for s in row.get('sources', [])]
                    self.preparation.enumerated_objects[('record.medications',key)] = dict(
                        block_id='record.medications',object_id='m_'+key,entry_id=key,
                        name=row.get('name'),record_refs=[],locations=locations)
                if payload.get('next_cursor') is None:
                    # Exhausted navigation is distinct from OCR/projection
                    # quality. A partial projection must not hide enumerated IDs.
                    self.delivery.expected_complete = True
                    self.preparation.enumeration_complete['record.medications'] = True
                    self.medication_projection_status = payload.get('status')
                    break
                cursor = payload['next_cursor']
        finally:
            MATERIAL_FETCH.reset(fetch)
            MATERIAL_CACHE.reset(cache)
        if conn is not None and self.delivery.expected and not self.source_rows:
            from app.services.material_blocks.label_catalog import freeze
            with material_connection_scope(conn, cancelled, budget=loop_budget):
                freeze(conn,run_id,context['user_id'],list(self.delivery.expected.values()))
        # The ordinary directory endpoint is also the default prefetch source.
        for level in (() if self.packet or self.object_scope is not None or (self.per_object and config(version).get('object_scope')) else ('documents','sections')):
            cursor = 0
            while True:
                args = dict(source_kind='record',operation='directory',level=level,cursor=cursor,page_size=50)
                payload = self.dispatch('read_skill_kb_section', args).payload
                self.returned('read_skill_kb_section',payload,args)
                self.prefetch_messages.append(dict(role='user',content=encoded(payload)))
                directory_pages.append((level, cursor, payload))
                if payload.get('next_cursor') is None:
                    break
                cursor = payload['next_cursor']
        if loop_budget.frozen_limits is not None:
            from app.services.runtime_limits import apply_budget, freeze_pool
            if record_limits is None:
                limits = version['_runtime_limits']
                if limits.get('packet_v2') and conn is not None and self.object_scope is None:
                    from app.services.runtime_limits import freeze_packet_record_time_budget
                    limits = freeze_packet_record_time_budget(conn, run_id, objects=len(self.delivery.expected))
                apply_budget(loop_budget, limits, objects=1 if self.object_scope is not None else len(self.delivery.expected))
            if conn is not None and self.object_scope is None:
                freeze_pool(conn,run_id,loop_budget.frozen_limits)
                conn.commit()
        self.index_snapshot = deepcopy(self.index_objects())
        from app.services.material_blocks.record_index import catalogue
        self.record_index = catalogue(self.index_snapshot)
        # Navigation above half the per-call cap starts from directory page 1
        # and counts; the frozen denominator never shrinks to fit a request.
        base = [dict(role='system',content=prompt),dict(role='user',content=user_input)]
        def tokens():
            return estimate_tokens(loop_budget.payload(base+self.messages(),tool_set.schemas,{}))
        threshold = int(loop_budget.max_input * CATALOGUE_INPUT_RATIO)
        estimates = {}
        if not self.per_object:
            estimates['fast'] = tokens()
            if estimates['fast'] > threshold:
                self._directory_input(medication_pages, directory_pages, keep_directory=True)
                estimates['catalogue'] = tokens()
                if estimates['catalogue'] > threshold:
                    self._directory_input(medication_pages, directory_pages, keep_directory=False)
                    estimates['summary'] = tokens()
        locations = dict.fromkeys((s['page_no'],s['unit_id']) for row in self.delivery.expected.values()
            for s in row.get('sources', []) if s.get('unit_id') and (s.get('page_no') or s.get('locator',{}).get('kind')=='snapshot_detail'))
        if self.object_scope is not None:
            self._prefetch_scoped_originals(tokens)
        for page,unit in ([] if self.per_object or self.input_mode != 'fast' else locations):
            if tokens() > loop_budget.max_input * .5:
                break
            args = dict(source_kind='record',page_no=page,unit_id=unit,max_chars=2000)
            payload = self.dispatch('read_skill_kb_section',args).payload
            self.returned('read_skill_kb_section',payload,args)
            message = dict(role='user',content=encoded(payload))
            self.prefetch_messages.append(message)
            if tokens() > loop_budget.max_input * .75:
                self.prefetch_messages.pop()
                break
        # Supplemental file permissions/roles remain with their domain owner.
        if self.supplement_files and not (self.per_object and self.object_scope is None):
            with material_connection_scope(conn,cancelled, budget=loop_budget):
                for packet in supplements.prepare(conn, run_id, files=self.supplement_files):
                    self.delivery.supplements.prepare(packet)
                    self.materials.append(supplements.model_packet(packet))
            payload = dict(prepared_materials=self.materials)
            self.prefetch_messages.append(dict(role='user',content=encoded(payload)))
            if tokens() > loop_budget.max_input:
                self.withheld_materials, self.materials = self.materials, []
                self.prefetch_messages.pop()
        self.steps.append(dict(step='bound_document_prefetch', execution_owner='python_skill_tool_loop',
            expected_entry_ids=list(self.delivery.expected),expected_complete=self.delivery.expected_complete,
            prepared_messages=len(self.prefetch_messages),input_tokens_estimated=tokens(),
            input_mode=self.input_mode,threshold_tokens=threshold,estimated_tokens=estimates))
        self.steps.append(dict(step='record_loop_budget', max_input=loop_budget.max_input,
            max_attempts=loop_budget.max_attempts,max_total_input=loop_budget.max_total_input,
            limit_sources=deepcopy(loop_budget.limit_provenance),
            owner='tool_loop_budget',record_attempt_envelope=False))

    def _directory_input(self, medication_pages, directory_pages, *, keep_directory):
        """Directory page 1 and counts only. Unsent pages stay host-frozen and
        never count as delivered navigation; the model pages on demand."""
        first = medication_pages[0] if medication_pages else {}
        summary = dict(citation_eligible=False,
            medications=medication_summary(first, self.delivery, getattr(self, 'medication_projection_status', None)),
            directory=[dict(level=level or 'root', total=payload.get('total'), has_more=payload.get('next_cursor') is not None)
                       for level, cursor, payload in directory_pages if cursor == 0])
        kept = [dict(role='user',content=encoded(directory_pages[0][2]))] if keep_directory and directory_pages else []
        self.prefetch_messages = kept + [dict(role='user',content=encoded(dict(material_summary=summary,
            instruction=DIRECTORY_INSTRUCTION.format(directory='目录第1页与' if kept else ''))))]
        self.input_mode = 'catalogue' if keep_directory else 'summary'

    def _prefetch_scoped_originals(self, tokens):
        """Read lossless physical units through their owner; never synthesize originals.

        Preserve object/group/field locations in host state, with bounded raw
        prefixes and explicit on-demand reads rather than whole-encounter input.
        """
        obj = self.object_scope['object']
        sources = [*obj.get('sources', []), *self.object_scope.get('related_sources', []),
                   *(s for values in obj.get('field_sources', {}).values() for s in values)]
        locations = list(dict.fromkeys((s.get('page_no'), s.get('unit_id')) for s in sources
                                     if s.get('unit_id') and (s.get('page_no') or s.get('locator',{}).get('kind')=='snapshot_detail')))
        if not locations:
            raise ValueError('record_object_original_location_missing')
        # Initial originals occupy at most a quarter of the request. Leave
        # room for the prompt/check snapshot, bound references and later reads.
        ceiling = min(self.loop_budget.max_input * .4, tokens() + self.loop_budget.max_input * .25)
        def read(args, target=False, tool='read_skill_kb_section'):
            locator = deepcopy(args)
            pending = [s for s in sources if (s.get('page_no'),s.get('unit_id')) ==
                (args.get('page_no'),args.get('unit_id'))]
            precise = target and pending and all(s.get('row_no') is not None or
                type(s.get('char_end')) is int for s in pending)
            seen = set()
            while True:
                payload = self.dispatch(tool, args).payload
                self.returned(tool, payload, args)
                if target:
                    payload = self._object_windows(payload, sources)
                sent = self._append_scoped_payload(payload, locator, tokens, ceiling, tool=tool)
                if precise:
                    pending = [s for s in pending if not any(
                        (s.get('row_no') is not None and any(r['row_no']==s['row_no'] for r in i.get('table_rows', [])))
                        or (type(s.get('char_end')) is int and i['source']['end'] >= s['char_end'])
                        for i in payload.get('items', []))]
                continuation = payload.get('continuation')
                # Traverse only to this object's reliable offsets/rows. Unknown
                # offsets keep one bounded prefix, with the remainder on demand.
                if not precise or not pending or not continuation or tokens() >= ceiling:
                    return sent
                if continuation in seen:
                    raise ValueError('record_object_original_read_no_progress')
                seen.add(continuation)
                args = dict(source_kind='record',continuation=continuation,max_chars=12000)
                if self.loop_budget.remaining() <= self.loop_budget.reserve_seconds:
                    return sent
        for page, unit in locations:
            if tokens() >= ceiling:
                break
            table_row = any(s.get('row_no') is not None and (s.get('page_no'),s.get('unit_id')) == (page,unit) for s in sources)
            read(dict(source_kind='record',page_no=page,unit_id=unit,max_chars=12000,
                representation='table_text' if table_row else 'full_text'), True)
        from app.services.tool_runtime.bound_record_reader import BoundRecordReader
        sections = BoundRecordReader.sections(self.context)
        # One bounded admission/discharge excerpt supplies encounter context.
        # All other chapters remain discoverable through the ordinary directory.
        summary = next((s for s in sections if s.get('document_type') in ('入院记录','出院记录','病案首页')), None)
        if summary and tokens() < ceiling:
            read(dict(source_kind='record',record_document_id=summary['document_id'],max_chars=2000))
        # Search candidates are navigation only. Read actual match windows for
        # this drug's administration/procedure mentions and shared weight data.
        if tokens() < ceiling:
            name = str(obj.get('name') or '').strip()[:100]
            args = dict(keywords=list(dict.fromkeys(([name] if name else []) + ['体重','手术名称','手术时间'])),
                        page_size=12)
            matches = self.dispatch('patient_record_search', args).payload
            seen = set(locations)
            for match in matches.get('items', []):
                source = match.get('source') or {}
                loc = (source.get('page_no'),source.get('unit_id'))
                if loc in seen or not source.get('source_ref') or tokens() >= ceiling:
                    continue
                seen.add(loc)
                read(dict(source_ref=source['source_ref'],match_context=True),tool='patient_record_read_original')
        self.prefetch_messages.append(dict(role='user',content=encoded(dict(
            supplement_read=dict(tool='read_skill_kb_section',args=dict(source_kind='record',operation='directory',level='sections')),
            object_original_locations=[dict(page_no=p,unit_id=u) for p,u in locations],
            notice='仅预取本药及必要就诊片段；未读章节和截短原文不代表已检查。按目录/定位补读，continuation只续读工具已返回的窗口。'))))
        # Keep the first attempt's clock across object retries; audit attempts count too.
        from app.services.workflow_item_dispatch import remaining_budget
        attempts = self.object_scope['attempts']
        if attempts:
            remaining = remaining_budget(self.loop_budget.max_seconds, attempts[0]['started_at'])
            self.loop_budget.started = __import__('time').monotonic() - (self.loop_budget.max_seconds - remaining)
        if self.conn is not None and len(attempts) > 1:
            from app.core.database import fetch_all
            prior_ids = [a['child_run_id'] for a in attempts[:-1]]
            prior = fetch_all(self.conn, 'SELECT prompt_tokens,cached_prompt_tokens FROM llm_call_audit WHERE run_id=ANY(%s)', (prior_ids,))
            self.loop_budget.attempts = len(prior)
            # Actual compute (cache hits excluded), as for the live loop. Unknown
            # provider usage consumes the maximum, never a fresh allowance.
            self.loop_budget.total_input = sum(max(0, r['prompt_tokens'] - (r.get('cached_prompt_tokens') or 0))
                                              if r['prompt_tokens'] is not None else self.loop_budget.max_input for r in prior)
        self.steps.append(dict(step='record_object_scope',object_id=obj['entry_id'],
            parent_run_id=self.object_scope['snapshot']['run_id'],
            parent_snapshot_hash=self.object_scope['snapshot']['snapshot_hash']))

    def _append_scoped_payload(self, payload, args, tokens, ceiling, *, tool='read_skill_kb_section'):
        """Bound exact original prefixes; discarded tails never gain sent ranges."""
        bounded = deepcopy(payload)
        bounded['results'] = []  # Do not duplicate raw text beside items.
        original_items = bounded.get('items', [])
        bounded['items'] = []
        bounded.update(complete=False, supplement_read=dict(tool=tool,args=deepcopy(args)),
            prefetch_notice='初始片段有上限；完整原文须按定位重读，或按continuation续读。')
        bounded['delivered_chars'] = sum(len(i.get('text') or '') for i in original_items)
        message = dict(role='user',content=encoded(bounded))
        self.prefetch_messages.append(message)
        for item in original_items:
            part = deepcopy(item)
            text = part.get('text') or ''
            if not text:
                continue
            # Binary search the exact prefix against the real serialized request.
            lo, hi = 0, len(text)
            def candidate(chars):
                part['text'] = text[:chars]
                part['source'].pop('excerpt', None)
                part['source']['end'] = part['source']['start'] + chars
                part['table_rows'] = [r for r in item.get('table_rows', [])
                    if part['source']['start'] <= r['start'] < r['end'] <= part['source']['end']]
                message['content'] = encoded({**bounded,'items':[*bounded['items'],part]})
            while lo < hi:
                mid = (lo+hi+1)//2
                candidate(mid)
                if tokens() <= ceiling:
                    lo = mid
                else:
                    hi = mid-1
            if lo:
                candidate(lo)
                bounded['items'].append(deepcopy(part))
            message['content'] = encoded(bounded)
            if lo < len(text):
                break
        if not bounded['items'] or tokens() > ceiling:
            self.prefetch_messages.pop()
            return False
        bounded['delivered_chars'] = sum(len(i['text']) for i in bounded['items'])
        message['content'] = encoded(bounded)
        return True

    @staticmethod
    def _object_windows(payload, sources):
        """Select actual complete table rows and headers, retaining source offsets."""
        result = deepcopy(payload)
        selected = []
        for item in result.get('items', []):
            source = item['source']
            loc = (source.get('page_no'),source.get('unit_id'))
            row_ids = {s['row_no'] for s in sources if 'row_no' in s and s['row_no'] is not None
                       and (s.get('page_no'),s.get('unit_id')) == loc}
            rows = item.get('table_rows') or []
            if row_ids and rows:
                spans = [(r['start'],r['end']) for r in rows if r['row_no'] in row_ids]
                # The actual physical header precedes the first data row.
                first = min(r['start'] for r in rows)
                if source['start'] == 0 and first > 0:
                    spans.insert(0,(0,first))
            else:
                spans = [(max(source['start'],s['char_start']), min(source['end'],s['char_end']))
                    for s in sources if (s.get('page_no'),s.get('unit_id')) == loc
                    and type(s.get('char_start')) is int and type(s.get('char_end')) is int
                    and s['char_start'] < s['char_end']]
                if not spans:
                    selected.append(item)  # No guessed OCR row offsets.
                    continue
            for lo, hi in spans:
                if source['start'] <= lo < hi <= source['end']:
                    part = deepcopy(item)
                    part['text'] = item['text'][lo-source['start']:hi-source['start']]
                    part['source'].update(start=lo,end=hi)
                    part['table_rows'] = [r for r in rows if lo <= r['start'] and r['end'] <= hi]
                    selected.append(part)
        result['items'] = selected
        result['results'] = []  # Never leak full-unit text beside the selected rows.
        result['object_scope_notice'] = '仅本对象合同；无可靠行偏移时保守交付完整物理单元。'
        return result

    def dispatch(self, name, args):
        # Each per-object registration is a short transaction on its executor's
        # own connection. Version/FK locks must not survive into sibling waits
        # or model calls. The ordinary bound-document path keeps its lifecycle.
        if not self.per_object or self.conn is None:
            return self._dispatch_correctable(name, args)
        self.conn.commit()
        try:
            result = self._dispatch_correctable(name, args)
            self.conn.commit()
            return result
        except BaseException:
            self.conn.rollback()
            raise

    def _dispatch_correctable(self, name, args):
        try:
            return self._dispatch(name, args)
        except Exception as exc:
            fixable = correctable_record_error(self, name, args, exc)
            if fixable is None:
                raise
            return fixable

    def _dispatch(self, name, args):
        if self.cancelled():
            raise HTTPException(409,'PATIENT_RECORD_RUN_CANCELLED')
        if name == 'patient_record_read_original' and 'read_ref' in args:
            if set(args) != {'read_ref'}:
                raise ValueError('record_index_ref_exclusive')
            objects = [o for o in self.index_objects() if o['object_id'] == args['read_ref']]
            if not objects or not objects[0].get('locations'):
                raise ValueError('record_index_location_unavailable')
            name = 'read_skill_kb_section'
            args = dict(source_kind='record', **{k:objects[0]['locations'][0][k]
                        for k in ('page_no','unit_id')})
        with material_connection_scope(self.conn,self.cancelled, budget=self.loop_budget):
            result = self.tool_set.dispatch(name,dict(args))
        payload = result.payload
        if payload.get('source_kind') == 'record' or name.startswith('patient_record_'):
            if payload.get('ok') is False:
                raise HTTPException(409,payload.get('error_code') or payload.get('error') or 'PATIENT_RECORD_READ_REJECTED')
            if any(payload.get(k) != self.context[k] for k in
                    ('general_run_id','encounter_id','version_id','parse_run_id')):
                raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
        elif name in ('search_skill_kb','read_skill_kb_section') and self.conn is not None:
            from app.services.material_blocks.label_sections import LabelReader
            hits = payload.get('results', [])
            payload['results'] = LabelReader(self.conn,self.run_id,self.context['user_id'],self.registry).general_references(hits)
        return result

    def messages(self):
        from app.services.material_blocks.supplements import navigation
        return [*self.prefetch_messages,dict(role='user',content=encoded(dict(record_index=self.record_index
            if hasattr(self,'record_index') else {}, **navigation(self.run_id, self.supplement_files),
            instruction='目录与用药导航不能引用；原文只有实际交付后可引用。未读原文使用通用读节/续读工具。')))]

    def message(self):
        return self.messages()[-1]

    def returned(self, name, payload, args=None):
        # Medication navigation is already frozen in __init__ with all physical
        # locations. Supplementary catalogues and detailed requests share the
        # legacy adapter's observation, without installing its delivery lifecycle.
        if name == 'patient_record_list_records' or (name == 'patient_record_medication_list'
                and (args or {}).get('detail') is True):
            self._observe_object_catalogue(name, payload, args)
        self.delivery.returned(name,payload,args)

    def input_sent(self, messages):
        self.delivery.input_sent(messages)

    def compact_history(self, messages, tools, kwargs, force=False):
        self.delivery.compact_history(messages,tools,kwargs,force)

    def delivered_sources(self):
        return self.delivery.sources()

    def finish(self, raw, **kwargs):
        from app.services.material_blocks.supplements import public_projection
        result = super().finish(raw,**kwargs)
        result['output_object']['medication_navigation_delivery'] = dict(
            expected_count=len(self.delivery.expected),delivered_count=len(self.delivery.navigation_sent),
            complete=self.delivery.expected_complete and set(self.delivery.expected) <= self.delivery.navigation_sent,
            projection_status=self.medication_projection_status)
        self.steps.append(public_projection(dict(step='document_delivery_snapshot', **self.registry.export_delivery_windows())))
        return result
