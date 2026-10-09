"""Deterministic encounter input adapter for the existing skill tool loop.

No model calls, topic planning or professional decisions live here. Returned
packets remain candidates until input_sent observes the actual model request.
"""
from copy import deepcopy
import hashlib
import json
import math
import re
from datetime import datetime

from jsonschema import Draft202012Validator
from fastapi import HTTPException

from app.core.database import loads_json
from app.services.material_blocks.assembly import DeliverySet, Preparation, prepare_materials
from app.services.material_blocks.run_budget import RunBudget
from app.services.material_blocks.runtime import select_materials, item_names
from app.services.material_blocks.transaction import material_connection_scope, validate_report
from app.services.patient_record_output_budget import encoded, paginate, OUTPUT_LIMITS
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.tool_runtime.registry import ToolSpec, ToolDispatchResult, Realm, BudgetClass

CONTRACT = 'skill_loop_v1'
READ_TOOLS = frozenset(('patient_record_overview', 'patient_record_list_records',
    'patient_record_search', 'patient_record_read_original', 'patient_record_medication_list'))


def bound_kb_results(payload, char_budget):
    """Share exact prefixes across ranked hits; never expose a ref without text."""
    from app.services.tool_runtime.kb_delivery import render_chunk, delivered_text, MAX_KB_CHUNK_CHARS
    hits = [(hit, delivered_text(hit)) for hit in payload.get('results', [])]
    hits = [(hit, text) for hit, text in hits if text.strip()]
    remaining, bounded = max(0, char_budget), []
    for index, (hit, text) in enumerate(hits):
        if remaining <= 0:
            break
        share = min(MAX_KB_CHUNK_CHARS, max(1, remaining // (len(hits) - index)))
        item = {**hit, **render_chunk(text, max_chars=share)}
        if hit.get('truncated'):
            item['original_chars'] = hit.get('original_chars', len(text))
        bounded.append(item)
        remaining -= min(len(text), share)
    truncated = len(bounded) < len(payload.get('results', [])) or any(h.get('truncated') for h in bounded)
    payload.update(results=bounded, total=len(bounded), model_visible_count=len(bounded),
                   content_char_budget=char_budget)
    if truncated:
        payload['limitations'] = list(dict.fromkeys([*payload.get('limitations', []), 'kb_content_truncated']))
        payload['content_budget_notice'] = '检索原文已按预算截短或减少条数；仅已交付原文可引用，缺失部分须补读。'


def config(version):
    value = version.get('skill_config_json', version.get('skill_config'))
    return value if isinstance(value, dict) else loads_json(value, {}) or {}


def enabled(version):
    from app.services.tool_runtime.bound_record_reader import CONTRACT as BOUND_CONTRACT
    return config(version).get('record_reading_contract') in (CONTRACT, BOUND_CONTRACT, 'bound_document_items_v1', 'bound_document_items_per_object_v1')


def default_plan():
    # Neutral navigation defaults. The skill decides which entries/checks apply.
    from app.services.material_blocks.templates import declaration
    return dict(schema_version='material_plan_v1', ledger_mode='medication_entries', blocks=[
        declaration('medications', 'record.medications'), declaration('basics', 'record.basics'),
        declaration('diagnoses', 'record.diagnoses'), declaration('procedures', 'record.procedures'),
        declaration('labs', 'record.key_labs')])


def skill_report_prompt(context):
    from app.services.patient_record_result_contract import report_shape, MEDICATION_CHECKS
    return '\n[病历输入与结果契约]\n' + encoded(report_shape(context)) + (
        '\n最终交严格报告JSON：encounter_ref/facts/issues/notes/ledger/gaps。facts 使用已交付原文的 fact_id、dimension、record_refs；'
        '只有原文来源核验通过才可作为患者事实。issues 的 fact_ids 引用全部患者事实，basis_refs 引用本次已交付的绑定资料。'
        '病历原文 source_ref 只放 facts.record_refs，不得放 issues.basis_refs；后者只放已交付原文的指南、说明书或参考资料编号。'
        '某条依据不能核实时只删除该依据，有病历事实支持的问题仍保留并说明依据未核实、需人工。'
        '台账中的完成、无问题及范围例外也须提供 fact_ids 与 basis_refs，接受共同依据核验；每个枚举用药对象保留一个 ledger 状态；未查写 not_checked 和原因。检查范围、例外和临床判断只按 skill 说明与绑定资料。'
        '当前兼容报告的维度键为 ' + ','.join(MEDICATION_CHECKS) + '，未要求或未完成的维度明确写原因；'
        '药物不适用必须说明 skill 的范围/例外依据。原文交付不等于已经完成检查；材料缺口、身份冲突和预算未完成须说明需人工。'
        '导航对象不可引用；补读返回的 source_ref 和绝对 subrange 才可用于 record_refs。'
        '等级、类别、剂量、日期照原文；不得把医嘱开始时间当实际给药时间。只做确定性工具返回的计算。'
        '输出紧凑JSON，不加围栏或说明；facts只写fact_id、dimension、record_refs，原文由宿主补全；'
        'issues不重复摘录原文。未完成的台账维度可省略，宿主补为not_checked。')


class RecordSkillInput:
    def __init__(self, *, conn, run_id, context, version, tool_set, registry, loop_budget,
                 prompt, user_input, cancelled=lambda: False):
        from app.services.material_blocks.contracts import validate_plan
        from app.services.material_blocks import supplements
        self.conn, self.run_id, self.context = conn, run_id, deepcopy(context)
        self.version = version
        self.registry, self.loop_budget = registry, loop_budget
        self.cancelled, self.steps = cancelled, []
        self.delivery = DeliverySet(self.context)
        self.delivery.skill_defined_scope = True
        schema = version.get('input_schema') or loads_json(version.get('input_schema_json'), {})
        self.plan = validate_plan(config(version).get('material_plan') or default_plan(), schema)
        # The old arithmetic/scope consumer includes professional screening.
        # New skills use explicit source-bound arithmetic below instead.
        self.plan['blocks'] = [b for b in self.plan['blocks'] if b['block'] != 'compute.medication_math']
        self.delivery.ledger_mode = self.plan['ledger_mode']
        self.budget = RunBudget(self.plan['limits'], started=loop_budget.started, clock=loop_budget.clock)
        if loop_budget.frozen_limits is not None:
            self.budget.limits.update(max_prompt_tokens=loop_budget.max_input, max_total_prompt_tokens=loop_budget.max_total_input, max_run_seconds=loop_budget.max_seconds,
                stop_supplement_seconds=max(0,loop_budget.max_seconds-loop_budget.reserve_seconds))
        else:
            for key in ('max_prompt_tokens', 'max_total_prompt_tokens', 'max_run_seconds', 'stop_supplement_seconds'):
                self.plan['limits'][key] = self.budget.limits[key]
        loop_budget.max_input = min(loop_budget.max_input, self.budget.limits['max_prompt_tokens'])
        self.budget.limits['max_prompt_tokens'] = loop_budget.max_input
        loop_budget.max_seconds = min(loop_budget.max_seconds, self.budget.limits['max_run_seconds'])
        loop_budget.reserve_seconds = min(loop_budget.reserve_seconds, loop_budget.max_seconds)
        loop_budget.max_total_input = self.budget.limits['max_total_prompt_tokens']
        # The old five-attempt envelope included a separate planning/report
        # protocol. Here navigation and every continuation use this same loop.
        loop_budget.max_attempts = min(self.budget.limits['max_model_attempts_total'],
            max(8, self.budget.limits['max_outer_model_attempts']))
        self.preparation = Preparation(self.dispatch, self.budget, self.delivery,
            profiles=self.plan.get('profiles'), available_tools=set(tool_set.executors), cancelled=cancelled)
        self.tool_set = tool_set
        inputs = version.get('material_inputs') or {}
        with material_connection_scope(conn, cancelled):
            self.materials = prepare_materials(self.plan, inputs, self.preparation)
            self.materials.extend(supplements.prepare(conn, run_id, self.budget))
            if conn is not None and self.delivery.expected:
                from app.services.material_blocks.label_catalog import freeze
                freeze(conn, run_id, context['user_id'], list(self.delivery.expected.values()))
        self._install_tools()
        from app.services.material_blocks.record_index import catalogue
        self.index_snapshot = deepcopy(self.index_objects())
        self.record_index = catalogue(self.index_snapshot)
        # Receipt excerpts are host state. Sending them beside a narrowed text
        # leaked the enclosing unread interval and duplicated the largest text.
        for material in self.materials:
            for original in material.get('originals', []) + material.get('items', []):
                if isinstance(original.get('source'), dict) and isinstance(original.get('text'), str):
                    original['source'].pop('excerpt', None)
        self.materials = select_materials(self.materials, prompt, user_input, tool_set.schemas, self.budget,
            reserve_tokens=min(12000, loop_budget.max_input // 4),
            extra=[dict(role='user', content=encoded(dict(record_index=self.record_index)))])
        self.steps.append(dict(step='record_initial_input_composition',
            prompt_chars=len(prompt), user_input_chars=len(user_input),
            tool_schema_chars=len(encoded(tool_set.schemas)),
            material_blocks=[dict(block_id=m['block_id'], chars=len(encoded(m))) for m in self.materials],
            catalogue_chars=len(encoded(self.record_index)),
            model_message_chars=len(self.message()['content']),
            estimate_policy='ceil(serialized_request_chars * 0.5) + 512; provider usage is authoritative'))
        self.steps.append(dict(step='material_prefetch', execution_owner='python_skill_tool_loop',
            prepared_material_chars=len(self.message()['content']),
            resource_snapshot={k:context[k] for k in ('encounter_id', 'version_id', 'parse_run_id')},
            declaration_hash=hashlib.sha256(encoded(self.plan).encode()).hexdigest(),
            expected_entry_ids=list(self.delivery.expected), expected_complete=self.delivery.expected_complete,
            blocks=[dict(block_id=m['block_id'], coverage=m['coverage'],
                payload_hash=m['delivery']['payload_hash'], item_names=item_names(m)) for m in self.materials]))
        self.steps.append(dict(step='material_object_snapshot',
            resource_snapshot={k:context[k] for k in ('encounter_id','version_id','parse_run_id')},
            objects=deepcopy(list(self.preparation.enumerated_objects.values()))))
        self.sent_hashes = set()
        self.pending = {}
        self.enumeration_pages = {}
        self._supplement_sources = []
        loop_budget.input_observer = self.input_sent
        loop_budget.message_compactor = self.compact_history
        loop_budget.output_observer = self.observe_output
        self.last_output_hash = None
        self.steps.append(dict(step='record_loop_budget', max_input=loop_budget.max_input,
            max_attempts=loop_budget.max_attempts, max_total_input=loop_budget.max_total_input,
            supplement_reserve_tokens=min(12000, loop_budget.max_input // 4),
            search_page_size=20, search_output_chars=min(40000, loop_budget.max_input // 2),
            search_budget_policy='up_to_10_x_4000_chars; quarter_request_tokens; shared_ranked_prefixes'))

    def observe_output(self, response, *, phase='report', max_tokens=None):
        raw = str(response.get('raw_content', response.get('content')) or '')
        self.last_output_hash = hashlib.sha256(str(response.get('content') or '').encode()).hexdigest()
        self.steps.append(dict(step='patient_record_final_model_output', phase=phase,
            raw_output=raw[:12000], raw_output_chars=len(raw), raw_output_hash=hashlib.sha256(raw.encode()).hexdigest(),
            trace_truncated=len(raw) > 12000, finish_reason=response.get('finish_reason'),
            max_tokens=max_tokens, usage=response.get('usage'), empty_output=not raw.strip()))

    def compact_history(self, messages, tools, kwargs, force=False):
        before = estimate_tokens(self.loop_budget.payload(messages, tools, kwargs))
        if not force and before < self.loop_budget.max_input * .8:
            return
        count = 0
        def compact(value):
            if isinstance(value, list): return [compact(v) for v in value]
            if not isinstance(value, dict): return value
            result = {k:compact(v) for k,v in value.items()}
            source = value.get('source', value)
            if (isinstance(source, dict) and source.get('source_ref')
                    and type(source.get('start')) is int and type(source.get('end')) is int):
                for key in ('text', 'excerpt', 'content'):
                    text = value.get(key)
                    if not isinstance(text, str) or len(text) <= 400: continue
                    result[key] = text[:400]
                    result['previously_delivered_original'] = dict(source_ref=source['source_ref'],
                        start=source.get('start'), end=source.get('end'), chars=len(text),
                        text_hash=hashlib.sha256(text.encode()).hexdigest(),
                        notice='此前已交付完整原文；此处仅保留原文前400字及定位。关键内容不在片段内时须按source_ref补读，不可猜测。')
            # Search is navigation, never patient evidence. Preserve locations.
            if isinstance(value.get('snippet'), str):
                result['snippet'] = value['snippet'][:160]
            return result
        for message in messages:
            if message.get('role') not in ('user','tool'): continue
            try: payload = json.loads(message.get('content') or '')
            except (ValueError, TypeError): continue
            digest = hashlib.sha256(encoded(payload).encode()).hexdigest()
            # Never compress before the observer has seen the original request.
            if digest not in self.sent_hashes: continue
            reduced = compact(payload)
            if reduced != payload:
                message['content'] = encoded(reduced)
                count += 1
        # Only after shrinking already delivered patient history may references
        # be reduced. Fit the serialized request (metadata/schemas included),
        # rather than treat a character allowance as transport admission.
        # Finalize appends a host instruction after this callback; leave room.
        target_tokens = max(1, self.loop_budget.max_input - (512 if force else 0))
        for message in messages:
            if estimate_tokens(self.loop_budget.payload(messages, tools, kwargs)) <= target_tokens:
                break
            if message.get('role') != 'tool': continue
            try: payload = json.loads(message.get('content') or '')
            except (ValueError, TypeError): continue
            digest = hashlib.sha256(encoded(payload).encode()).hexdigest()
            if self.pending.get(digest) != 'search_skill_kb': continue
            if not payload.get('results'): continue
            from app.services.tool_runtime.kb_delivery import delivered_text
            chars = sum(len(delivered_text(hit)) for hit in payload['results'])
            # Measure the full serialized request, including per-hit metadata
            # and truncation notices. Subtracting a rough token deficit can
            # wrongly discard every hit when ten short prefixes still fit.
            original = payload
            payload = deepcopy(original)
            bound_kb_results(payload, 0)
            best = encoded(payload)
            low, high = 1, chars
            while low <= high:
                middle = (low + high) // 2
                candidate = deepcopy(original)
                bound_kb_results(candidate, middle)
                message['content'] = encoded(candidate)
                if estimate_tokens(self.loop_budget.payload(messages, tools, kwargs)) <= target_tokens:
                    payload, best = candidate, message['content']
                    low = middle + 1
                else:
                    high = middle - 1
            message['content'] = best
            chars = payload['content_char_budget']
            reduced_digest = hashlib.sha256(encoded(payload).encode()).hexdigest()
            self.pending[reduced_digest] = 'search_skill_kb'
            if digest in self.sent_hashes:
                # A smaller historical view cannot revoke original delivery.
                self.sent_hashes.add(reduced_digest)
            self.steps.append(dict(step='record_kb_input_budget',
                payload_hash=reduced_digest, model_visible_count=len(payload['results']),
                content_char_budget=chars, previously_delivered=digest in self.sent_hashes))
            count += 1
        if count:
            self.steps.append(dict(step='record_context_compaction', messages=count,
                input_tokens_before=before,
                input_tokens_after=estimate_tokens(self.loop_budget.payload(messages, tools, kwargs)),
                evidence_policy='previously_delivered_only; exact_prefix_and_source_coordinates'))

    def dispatch(self, name, args):
        if self.cancelled():
            raise HTTPException(409, 'PATIENT_RECORD_RUN_CANCELLED')
        args = dict(args)
        if name == 'patient_record_search':
            args['page_size'] = min(args.get('page_size', 20), 20)
        if name == 'patient_record_read_original' and 'read_ref' in args:
            read_ref = args.pop('read_ref')
            objects = [o for o in self.index_objects() if o['object_id'] == read_ref]
            if not objects:
                return ToolDispatchResult(dict(ok=False, error_code='RECORD_INDEX_REF_UNKNOWN'))
            if args:
                return ToolDispatchResult(dict(ok=False, error_code='RECORD_INDEX_REF_EXCLUSIVE'))
            locations = objects[0].get('locations') or []
            if not locations:
                return ToolDispatchResult(dict(ok=False, error_code='RECORD_INDEX_LOCATION_MISSING'))
            args = {k:v for k,v in locations[0].items() if k in ('page_no','unit_id')}
        token = OUTPUT_LIMITS.set({'patient_record_search':4000})
        try:
            with material_connection_scope(self.conn, self.cancelled):
                result = self.tool_set.dispatch(name, args)
        finally:
            OUTPUT_LIMITS.reset(token)
        payload = result.payload
        record_payload = payload.get('source_kind') == 'record'
        if (name in READ_TOOLS or record_payload) and payload.get('ok') is True:
            if any(payload.get(k) != self.context[k] for k in
                   ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')):
                raise HTTPException(404, 'PATIENT_RECORD_SCOPE_INVALID')
        if (name in READ_TOOLS or record_payload) and payload.get('ok') is False:
            # Source/authority failures are fatal, not model-repairable gaps.
            raise HTTPException(409, str(payload.get('error_code') or payload.get('error') or 'PATIENT_RECORD_READ_REJECTED'))
        if not record_payload and name in ('search_skill_kb', 'read_skill_kb_section') and self.conn is not None and self.registry is not None and payload.get('ok') is True:
            from app.services.material_blocks.label_sections import LabelReader
            # Semantic title/name matching cannot qualify a product label.
            hits = payload.get('results', [])
            payload['results'] = LabelReader(self.conn, self.run_id, self.context['user_id'], self.registry).general_references(hits)
            if len(payload['results']) != len(hits):
                payload['identity_gap'] = 'reference_identity_not_eligible'
                payload['reference_identity_excluded_count'] = len(hits) - len(payload['results'])
            if name == 'search_skill_kb':
                # Ordinary search allows 10 x 4000 chars. Reserve a quarter of
                # the calibrated request tokens here, with ranked fair sharing.
                bound_kb_results(payload, min(40000, max(1, self.loop_budget.max_input // 2)))
            payload['total'] = len(payload['results'])
            payload['model_visible_count'] = len(payload['results'])
        return result

    def message(self):
        return dict(role='user', content=encoded(dict(prepared_materials=self.materials,
            record_index=self.record_index,
            instruction='默认材料是预取片段，不代表整份病历已读。缺原文用工具按页补读；检查项、范围、专业判断和例外来自本 skill 说明与绑定资料。')))

    def _install_tools(self):
        for schema in self.tool_set.schemas:
            if schema['function']['name'] == 'patient_record_read_original':
                parameters = schema['function']['parameters']
                parameters['properties']['read_ref'] = dict(type='string', description='冻结目录中的 read_ref；仅导航，读取原文后才可引用。不可与其他参数混用。')
                # The base tool already accepts alternative locator forms.
                if 'anyOf' in parameters:
                    parameters['anyOf'].append(dict(required=['read_ref']))
            if schema['function']['name'] == 'patient_record_search':
                properties = schema['function']['parameters']['properties']
                if 'page_size' in properties: properties['page_size']['default'] = 20
                schema['function']['description'] = schema['function'].get('description', '') + ' 本次每页最多20条、4000字符；has_more=true时保持筛选翻next_cursor，候选不能引用。'
        tools = [
            ('prepare_record_materials', '读取冻结材料对象目录及未交付对象的位置；不产生判断，原文须补读。',
             dict(cursor=dict(type='integer', minimum=0), page_size=dict(type='integer', minimum=1, maximum=200)), [], self.objects),
            ('read_record_reference', '按本次已枚举药品的精确产品身份读取绑定说明书的指定章节；身份不一致返回缺口，不猜替代产品。',
             dict(entry_id=dict(type='string'), sections=dict(type='array', minItems=1, maxItems=30, items=dict(type='string', minLength=1, maxLength=100))),
             ['entry_id', 'sections'], self.reference),
            ('calculate_record_values', '只做显式单位换算/乘除/日期差；每个输入必须含已交付原文范围、字面值和单位。返回公式、来源或缺口，不判断合理性。',
             dict(operation=dict(type='string', enum=['convert_mass', 'multiply', 'divide', 'hours_between']),
                  inputs=dict(type='array', minItems=1, maxItems=2, items=dict(type='object', additionalProperties=False,
                      properties=dict(source_ref=dict(type='string'), subrange=dict(type='object', additionalProperties=False,
                          properties=dict(start=dict(type='integer'), end=dict(type='integer')), required=['start','end']),
                          value=dict(type=['string','number']), unit=dict(type='string')), required=['source_ref','subrange','value','unit'])),
                  output_unit=dict(type='string')), ['operation','inputs','output_unit'], self.calculate),
        ]
        for name, description, properties, required, execute in tools:
            schema = dict(type='object', properties=properties, required=required, additionalProperties=False)
            def dispatch(args, execute=execute, schema=schema):
                Draft202012Validator(schema).validate(args)
                return ToolDispatchResult(execute(args))
            self.tool_set.schemas.append(dict(type='function', function=dict(name=name, description=description, parameters=schema)))
            self.tool_set.executors[name] = dispatch
            self.tool_set.spec_table[name] = ToolSpec(name, Realm.HOST_CONTEXT, 'read', False, False, required_context=('encounter_context',))
            self.tool_set.budget_class_table[name] = BudgetClass.WORK
            self.tool_set.redact_args_table[name] = lambda args: dict(parameter_names=sorted(args))
            self.tool_set.redact_result_table[name] = lambda result: {k:result[k] for k in ('ok','reason_codes','status') if k in result}

    def objects(self, args):
        from app.services.material_blocks.record_index import catalogue, INDEX_PAGE_SIZE
        return dict(ok=True, **catalogue(self.index_snapshot,
            cursor=args.get('cursor', 0), page_size=args.get('page_size', INDEX_PAGE_SIZE)))

    def index_objects(self):
        return [o for o in self.preparation.enumerated_objects.values()
                if o['block_id'] != 'record.original_pages'] + list(self.preparation.navigation_pages.values())

    def reference(self, args):
        row = self.delivery.expected.get(args['entry_id'])
        if row is None:
            raise HTTPException(404, 'PATIENT_RECORD_OBJECT_NOT_FROZEN')
        if self.conn is None or self.registry is None:
            return dict(ok=True, results=[], reason_codes=['label_reader_unavailable'])
        from app.services.material_blocks.label_sections import LabelReader
        with material_connection_scope(self.conn, self.cancelled):
            result = LabelReader(self.conn, self.run_id, self.context['user_id'], self.registry,
                checkpoint=lambda: self.loop_budget.admit(self.loop_budget.payload([], [], {})))(row, sections=args['sections'])
        if any(reason in ('label_access_denied', 'label_source_changed') for reason in result['reason_codes']):
            raise HTTPException(409, 'PATIENT_RECORD_REFERENCE_SCOPE_CHANGED')
        missing = set(args['sections']) - {r['section_name'] for r in result['results']}
        result['reason_codes'] += ['label_section_missing:' + s for s in sorted(missing)]
        return dict(ok=True, entry_id=args['entry_id'], **result)

    def calculate(self, args):
        from app.services.patient_record_result_contract import _record_ref, _literal_field
        refs, gaps = [], []
        for value in args['inputs']:
            ref, reason = _record_ref(self.conn, self.run_id, {k:value[k] for k in ('source_ref','subrange')})
            if not ref or not self.delivery.allows(value['source_ref'], **value['subrange']):
                gaps.append(reason or 'input_not_delivered'); continue
            raw, unit, text = str(value['value']), value['unit'], ref['excerpt']
            present = (_literal_field(raw, text) and (not unit or unit == 'datetime' or _literal_field(unit, text)))
            if unit and unit != 'datetime':
                present |= _literal_field(raw + unit, text) or _literal_field(raw + ' ' + unit, text)
            if not present:
                gaps.append('input_value_or_unit_not_in_original'); continue
            refs.append(ref)
        result = dict(ok=True, algorithm_version='record_arithmetic/v1', operation=args['operation'],
            inputs=deepcopy(args['inputs']), record_refs=refs, unit=args['output_unit'], missing=gaps)
        if gaps:
            return dict(result, status='missing')
        try:
            values = [v['value'] for v in args['inputs']]
            units = [v['unit'] for v in args['inputs']]
            op, unit = args['operation'], args['output_unit']
            if op == 'convert_mass':
                from app.services.material_blocks.compute import MASS_TO_MG
                if len(values) != 1 or units[0] not in MASS_TO_MG or unit not in MASS_TO_MG: raise ValueError('unit_mismatch')
                number = float(values[0]) * MASS_TO_MG[units[0]] / MASS_TO_MG[unit]
                formula = f'{values[0]} {units[0]} * {MASS_TO_MG[units[0]]} / {MASS_TO_MG[unit]}'
            elif op == 'hours_between':
                if len(values) != 2 or unit != 'h' or any(u != 'datetime' for u in units): raise ValueError('unit_mismatch')
                number = (datetime.fromisoformat(str(values[1])) - datetime.fromisoformat(str(values[0]))).total_seconds() / 3600
                formula = f'({values[1]} - {values[0]}) / 3600 seconds'
            else:
                if len(values) != 2: raise ValueError('input_count')
                wanted = '*'.join(units) if op == 'multiply' else '/'.join(units)
                if unit != wanted: raise ValueError('unit_mismatch')
                number = float(values[0]) * float(values[1]) if op == 'multiply' else float(values[0]) / float(values[1])
                formula = f'{values[0]} {"*" if op == "multiply" else "/"} {values[1]}'
            if not math.isfinite(number): raise ValueError('non_finite')
            text = f'{formula} = {number:g} {unit}'
            return dict(result, status='computed', formula=formula, result=number, text=text)
        except (ValueError, TypeError, ZeroDivisionError) as exc:
            return dict(result, status='missing', missing=[str(exc)])

    def input_sent(self, messages):
        # Parse exactly the request, including the finalizer's reduced results.
        # No activation from dispatch, retrieval or the trace preview.
        for message in messages:
            if message.get('role') not in ('user', 'tool'): continue
            try:
                payload = json.loads(message.get('content') or '')
            except (ValueError, TypeError):
                continue
            digest = hashlib.sha256(encoded(payload).encode()).hexdigest()
            if digest in self.sent_hashes: continue
            if isinstance(payload, dict) and 'prepared_materials' in payload:
                packets = payload['prepared_materials']
                if packets != self.materials: continue
                self.delivery.activate(packets)
                refs = [o['source'] for m in packets for o in m.get('originals', [])]
                self.steps.append(dict(step='material_model_delivery', payload_hash=digest,
                    input_tokens_estimated=estimate_tokens(self.loop_budget.payload(messages, self.tool_set.schemas, {})),
                    blocks=[dict(block_id=m['block_id'], coverage=m['coverage']) for m in packets],
                    record_ranges=[{k:r[k] for k in ('source_ref','start','end')} for r in refs],
                    fact_ids=sorted(self.delivery.facts), basis_refs=list(self.delivery.kb_content)))
            elif message.get('role') == 'tool' and digest in self.pending:
                name = self.pending[digest]
                # Step 1 keeps the old actual-send observer. Object text must
                # never enter its reference-content registry via generic names.
                record_payload = payload.get('source_kind') == 'record'
                delivered = {k:v for k,v in payload.items() if k != 'results'} if record_payload else payload
                self.delivery.receive('patient_record_read_original' if record_payload else
                    'search_skill_kb' if name in ('read_record_reference', 'read_skill_kb_section') else name, delivered)
                if name == 'patient_record_read_original' or (record_payload and payload.get('results')):
                    self._supplement_sources.extend(deepcopy(i['source']) for i in payload.get('items', []) if i.get('source'))
                if payload.get('status') == 'computed':
                    self.delivery.computed_texts = [*self.delivery.computed_texts, payload['text']]
                self.steps.append(dict(step='material_supplement_delivery', tool=name, payload_hash=digest,
                    record_ranges=[dict(source_ref=ref,start=a,end=b) for ref,ranges in self.delivery.ranges.items() for a,b in set(ranges)],
                    basis_refs=list(self.delivery.kb_content)))
            else:
                continue
            self.sent_hashes.add(digest)

    def returned(self, name, payload, args=None):
        self.pending[hashlib.sha256(encoded(payload).encode()).hexdigest()] = name
        frozen_objects = []
        if name in ('patient_record_list_records', 'patient_record_medication_list'):
            from app.services.material_blocks.assembly import CATEGORY, MED_FIELDS
            kind = 'medications' if name == 'patient_record_medication_list' else next(
                (k for k,v in CATEGORY.items() if v == (args or {}).get('category', payload.get('category'))), None)
            if kind:
                block = 'record.' + kind
                for row in payload.get('items', []):
                    key = row.get('entry_id') if kind == 'medications' else row.get('fact_id')
                    if not key: continue  # Pagination fragments are not whole objects.
                    identity = 'm_' + key if kind == 'medications' else kind + '_' + re.sub(r'[^\w-]', '-', key)
                    obj = dict(
                        block_id=block, object_id=identity, entry_id=row.get('entry_id'), record_refs=[],
                        name=str((row.get('fields') or row).get('name') or ''),
                        date=str((row.get('fields') or row).get('date') or ''),
                        locations=[{k:s[k] for k in ('page_no','unit_id','start','end','version_id','parse_run_id','locator') if k in s}
                                   for s in row.get('sources', [])])
                    if (block, identity) not in self.preparation.enumerated_objects:
                        self.preparation.enumerated_objects[(block, identity)] = obj
                        frozen_objects.append(deepcopy(obj))
                    if kind == 'medications' and row.get('classification') == 'drug' and row.get('source_role') in ('order','discharge_medication'):
                        self.delivery.expected.setdefault(key, {k:row.get(k) for k in MED_FIELDS})
                # Only a contiguous unfiltered enumeration from cursor zero can
                # close the catalogue. A search/late page cannot prove coverage.
                if not (args or {}).get('query'):
                    pages = self.enumeration_pages.setdefault(block, {})
                    pages[(args or {}).get('cursor', 0)] = payload.get('next_cursor') if payload.get('has_more') else None
                    cursor, seen = 0, set()
                    while cursor in pages and cursor not in seen:
                        seen.add(cursor)
                        cursor = pages[cursor]
                        if cursor is None:
                            self.preparation.enumeration_complete[block] = True
                            if kind == 'medications': self.delivery.expected_complete = True
                            break
        if frozen_objects:
            self.steps.append(dict(step='material_object_snapshot',
                resource_snapshot={k:self.context[k] for k in ('encounter_id','version_id','parse_run_id')},
                objects=frozen_objects))
        self.steps.append(dict(step='material_tool_return', tool=name,
            payload_hash=hashlib.sha256(encoded(payload).encode()).hexdigest(),
            args={k:v for k,v in (args or {}).items() if k in ('page_no','unit_id','start_unit_id','end_unit_id','source_ref','continuation','cursor','page_size','entry_id','sections','operation')},
            has_more=bool(payload.get('has_more')), continuation=payload.get('continuation'),
            **(dict(model_visible_count=len(payload.get('results', [])),
                delivered_basis=[dict(source_ref=h.get('source_ref'),
                    content_chars=len(str(h.get('content') or '')), truncated=bool(h.get('truncated')))
                    for h in payload.get('results', [])])
                if name in ('search_skill_kb', 'read_record_reference', 'read_skill_kb_section') else {})))

    def _object_delivered(self, obj):
        refs = obj.get('record_refs') or []
        if refs and all(self.delivery.allows(r['source_ref'], **r['subrange']) for r in refs): return True
        # Objects omitted before linking still have frozen source coordinates.
        for loc in obj.get('locations', []):
            if not loc.get('unit_id') or (type(loc.get('page_no')) is not int and loc.get('locator',{}).get('kind')!='snapshot_detail'):
                return False
            sources = [s for s in self.delivered_sources() if all(s.get(k) == loc.get(k)
                for k in ('page_no','unit_id','version_id','parse_run_id','locator') if loc.get(k) is not None)]
            end = loc.get('end') if type(loc.get('end')) is int else max((s.get('unit_length', 0) for s in sources), default=0)
            cursor = loc.get('start') if type(loc.get('start')) is int else 0
            for source in sorted(sources, key=lambda s:s['start']):
                if source['start'] <= cursor < source['end']:
                    cursor = source['end']
            if not end or cursor < end: return False
        return bool(obj.get('locations'))

    def delivered_sources(self):
        return [source for payload in self.source_coordinates for source in payload]

    @property
    def source_coordinates(self):
        return [[o['source'] for m in self.materials for o in m.get('originals', [])
                 if self.delivery.allows(o['source']['source_ref'], o['source']['start'], o['source']['end'])],
                getattr(self, '_supplement_sources', [])]

    def finish(self, raw, *, bounded=False, failure_reason=None):
        raw_text = raw if isinstance(raw, str) else encoded(raw)
        if hashlib.sha256(raw_text.encode()).hexdigest() != self.last_output_hash and not failure_reason:
            self.observe_output(dict(content=raw_text))
        with material_connection_scope(self.conn, self.cancelled):
            checked = validate_report(self.conn, self.run_id, raw, self.registry,
                medication_deliveries=self.delivery.medications, model_delivery=self.delivery)
        failed = checked['status'] != 'success'
        report = checked['output_object']
        # Discard malformed drafts, not evidence errors. An empty safe report
        # makes no patient claim and preserves the actual-delivery coverage below.
        rejections = checked['audit']['rejections']
        degraded = failed and checked['audit'].get('report_exception_type') != 'HTTPException' and bool(rejections) and all(r['path'] == 'report' and
            r['reason'] not in ('encounter_ref_mismatch', 'PATIENT_RECORD_SCOPE_INVALID',
                               'PATIENT_RECORD_RUN_CANCELLED') for r in rejections)
        if degraded:
            checked.update(status='success', error=None)
            checked['warnings'].append('patient_record_report_degraded_needs_manual')
            checked['audit']['degraded_to_manual'] = True
            detail = '报告格式不合格，未完成检查，需人工复核' + ('（' + failure_reason + '）' if failure_reason else '')
            report['facts'], report['issues'], report['summary_notes'] = [], [], []
            report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[], detail=detail))
            report['report_degradation'] = dict(reason=failure_reason or 'report_format_invalid', detail=detail)
        report['record_reading_contract'] = config(self.version).get('record_reading_contract', CONTRACT)
        rows = {r['entry_id']:r for r in report['ledger']}
        for key, entry in self.delivery.expected.items():
            row = rows.setdefault(key, dict(entry_id=key, name=entry.get('name') or key,
                source_role=entry.get('source_role'), verdict='not_checked', reason='未完成判断'))
            objects = [o for o in self.preparation.enumerated_objects.values() if o.get('entry_id') == key]
            if failed or not objects or not any(self._object_delivered(o) for o in objects):
                row.update(verdict='not_checked', reason=('报告格式不合格，未完成检查，需人工复核' if degraded
                    else '报告未通过依据核验，需人工复核' if failed else '病历原文未交付，需补查'))
                row.pop('dimensions', None)
        report['ledger'] = list(rows.values())
        report['ledger_missing_entries'] = []
        coverage = [dict(block_id=o['block_id'], object_id=o['object_id'], entry_id=o.get('entry_id'),
            delivery_status='delivered' if self._object_delivered(o) else 'not_delivered',
            check_status=rows.get(o.get('entry_id'), {}).get('verdict', 'not_checked'))
            for o in self.preparation.enumerated_objects.values()]
        expected_complete = self.delivery.expected_complete and all(self.preparation.enumeration_complete.values())
        incomplete = failed or bounded or checked['audit'].get('degraded_items_to_manual', False) or not expected_complete or any(c['delivery_status'] != 'delivered' for c in coverage)
        incomplete |= any(r['verdict'] in ('not_checked', 'partial_checked', 'class_confirmation_required') for r in rows.values())
        incomplete |= any(g['code'] in ('field_not_found', 'projection_partial', 'basis_retrieval_failed')
            or g['code'].startswith('prefetch_') for m in self.materials for g in m['gaps'])
        blocks = []
        for material in self.materials:
            objects = [o for o in coverage if o['block_id'] == material['block_id']]
            actual = dict(material['coverage'])
            if objects:
                actual.update(expected_count=len(objects), delivered_count=sum(o['delivery_status'] == 'delivered' for o in objects),
                              pending_count=sum(o['delivery_status'] != 'delivered' for o in objects))
            blocks.append(dict(block_id=material['block_id'], coverage=actual,
                               prefetch_coverage=material['coverage'], gaps=material['gaps']))
        report['material_coverage'] = dict(expected_count=len(coverage),
            delivered_count=sum(c['delivery_status'] == 'delivered' for c in coverage),
            pending_count=sum(c['delivery_status'] != 'delivered' for c in coverage),
            expected_complete=expected_complete, objects=coverage,
            blocks=blocks)
        report['ledger_status'] = 'partial' if incomplete else report['ledger_status']
        report['analysis_completion'] = 'partial' if incomplete else 'completed'
        if not report['issues'] and not any(r['verdict'] not in ('not_checked', 'class_confirmation_required') for r in rows.values()):
            report['analysis_completion'] = 'not_completed'
        if failed:
            report['analysis_completion'] = 'not_completed'
        if incomplete:
            report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[], detail='存在未交付原文、未完成检查或预算收尾，需人工复核'))
        from app.services.patient_record_result_contract import render_report
        from app.services.material_blocks import supplements
        if supplements.frozen_inputs(self.conn, self.run_id):
            checked[supplements.PRIVATE_KEY] = supplements.private_area(self.delivery, self.conn, self.run_id)
        checked['output'] = render_report(report)
        self.steps.append(dict(step='material_coverage', **report['material_coverage']))
        return checked
