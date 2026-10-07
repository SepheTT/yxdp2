"""Bound record input preparation on the generic delivery/budget lifecycle.

Only navigation and old report projection are record-specific. No DeliverySet,
material-plan execution or record model-attempt envelope is installed here.
"""
from copy import deepcopy
from types import SimpleNamespace

from fastapi import HTTPException
from app.services.material_blocks.skill_input import RecordSkillInput, config, default_plan
from app.services.material_blocks.transaction import material_connection_scope
from app.services.material_blocks.assembly import MATERIAL_FETCH, MATERIAL_CACHE
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.tool_runtime.document_delivery import DocumentDelivery, encoded
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB


class BoundDocumentInput(RecordSkillInput):
    def __init__(self, *, conn, run_id, context, version, tool_set, registry, loop_budget,
                 prompt, user_input, cancelled=lambda:False):
        self.conn, self.run_id, self.context = conn, run_id, deepcopy(context)
        self.version, self.tool_set, self.loop_budget = version, tool_set, loop_budget
        self.cancelled, self.steps = cancelled, []
        self.registry = registry or HostReceiptRegistry(request_id=run_id, scope=SCOPE_SKILL_KB, run_id=run_id)
        self.registry.windowed_delivery = True
        self.delivery = DocumentDelivery(self.registry, loop_budget, self.steps)
        self.preparation = SimpleNamespace(enumerated_objects={}, navigation_pages={}, enumeration_complete={})
        self.materials, self.prefetch_messages = [], []
        self.enumeration_pages = {}
        self.last_output_hash = None
        from app.services.material_blocks.contracts import validate_plan
        from app.core.database import loads_json
        self.plan = validate_plan(config(version).get('material_plan') or default_plan(),
            version.get('input_schema') or loads_json(version.get('input_schema_json'),{}))
        limits = self.plan['limits']
        loop_budget.max_input = min(loop_budget.max_input, limits['max_prompt_tokens'])
        loop_budget.max_seconds = min(loop_budget.max_seconds, limits['max_run_seconds'])
        loop_budget.max_total_input = min(loop_budget.max_total_input or limits['max_total_prompt_tokens'],
                                        limits['max_total_prompt_tokens'])
        loop_budget.reserve_seconds = min(loop_budget.reserve_seconds,loop_budget.max_seconds)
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
                payload = self.dispatch('patient_record_medication_list', dict(cursor=cursor,page_size=50)).payload
                self.returned('patient_record_medication_list', payload, dict(cursor=cursor,page_size=50))
                self.prefetch_messages.append(dict(role='user',content=encoded(payload)))
                for row in payload.get('items', []):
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
        if conn is not None and self.delivery.expected:
            from app.services.material_blocks.label_catalog import freeze
            with material_connection_scope(conn, cancelled):
                freeze(conn,run_id,context['user_id'],list(self.delivery.expected.values()))
        # The ordinary directory endpoint is also the default prefetch source.
        for level in ('documents','sections'):
            cursor = 0
            while True:
                args = dict(source_kind='record',operation='directory',level=level,cursor=cursor,page_size=50)
                payload = self.dispatch('read_skill_kb_section', args).payload
                self.returned('read_skill_kb_section',payload,args)
                self.prefetch_messages.append(dict(role='user',content=encoded(payload)))
                if payload.get('next_cursor') is None:
                    break
                cursor = payload['next_cursor']
        self.index_snapshot = deepcopy(self.index_objects())
        from app.services.material_blocks.record_index import catalogue
        self.record_index = catalogue(self.index_snapshot)
        # Full navigation must fit before any raw prefetch is attempted. Never
        # silently shrink the frozen denominator to fit a request.
        base = [dict(role='system',content=prompt),dict(role='user',content=user_input)]
        def tokens():
            return estimate_tokens(loop_budget.payload(base+self.messages(),tool_set.schemas,{}))
        if tokens() > loop_budget.max_input:
            raise ValueError('record_navigation_exceeds_platform_input_budget')
        locations = dict.fromkeys((s['page_no'],s['unit_id']) for row in self.delivery.expected.values()
            for s in row.get('sources', []) if s.get('page_no') and s.get('unit_id'))
        for page,unit in locations:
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
        if conn is not None:
            from app.services.material_blocks import supplements
            with material_connection_scope(conn,cancelled):
                self.materials = supplements.prepare(conn,run_id)
            if self.materials:
                payload = dict(prepared_materials=self.materials)
                self.returned('supplement_prefetch',payload)
                self.prefetch_messages.append(dict(role='user',content=encoded(payload)))
                if tokens() > loop_budget.max_input:
                    raise ValueError('record_supplement_exceeds_platform_input_budget')
        self.steps.append(dict(step='bound_document_prefetch', execution_owner='python_skill_tool_loop',
            expected_entry_ids=list(self.delivery.expected),expected_complete=self.delivery.expected_complete,
            prepared_messages=len(self.prefetch_messages),input_tokens_estimated=tokens()))
        self.steps.append(dict(step='record_loop_budget', max_input=loop_budget.max_input,
            max_attempts=loop_budget.max_attempts,max_total_input=loop_budget.max_total_input,
            owner='tool_loop_budget',record_attempt_envelope=False))

    def dispatch(self, name, args):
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
        with material_connection_scope(self.conn,self.cancelled):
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
        return [*self.prefetch_messages,dict(role='user',content=encoded(dict(record_index=self.record_index
            if hasattr(self,'record_index') else {}, instruction='目录与用药导航不能引用；原文只有实际交付后可引用。未读原文使用通用读节/续读工具。')))]

    def message(self):
        return self.messages()[-1]

    def returned(self, name, payload, args=None):
        self.delivery.returned(name,payload,args)

    def input_sent(self, messages):
        self.delivery.input_sent(messages)

    def compact_history(self, messages, tools, kwargs, force=False):
        self.delivery.compact_history(messages,tools,kwargs,force)

    def delivered_sources(self):
        return self.delivery.sources()

    def finish(self, raw, **kwargs):
        result = super().finish(raw,**kwargs)
        result['output_object']['medication_navigation_delivery'] = dict(
            expected_count=len(self.delivery.expected),delivered_count=len(self.delivery.navigation_sent),
            complete=self.delivery.expected_complete and set(self.delivery.expected) <= self.delivery.navigation_sent,
            projection_status=self.medication_projection_status)
        self.steps.append(dict(step='document_delivery_snapshot', **self.registry.export_delivery_windows()))
        return result
