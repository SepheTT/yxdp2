"""Deterministic bounded assembly over the authorized shared tool dispatch."""
import hashlib
import json
import re
from copy import deepcopy
from contextvars import ContextVar
from fastapi import HTTPException
from app.services.patient_record_output_budget import size, encoded
from app.services.material_blocks.full_read import physical_parts
from app.services.material_blocks.run_budget import BudgetExceeded
from app.services.tool_runtime.kb_delivery import delivered_text

MATERIAL_FETCH = ContextVar('patient_record_material_fetch', default=False)
MATERIAL_CACHE = ContextVar('patient_record_material_cache', default=None)
ABNORMAL_FLAGS = ('h', 'l', '↑', '↓', '异常', '偏高', '偏低', 'high', 'low', 'abnormal')
# Operational knowledge-search outcomes, never authorization or identity
# failures: they become a visible gap instead of failing the whole run.
OPERATIONAL_ERRORS = frozenset(('retrieval_deadline_exceeded', 'semantic_retrieval_failed', 'search_limit_reached'))


def operational_failure(payload):
    return payload.get('ok') is False and payload.get('error_code') in OPERATIONAL_ERRORS

CATEGORY = dict(basics='basic_info', diagnoses='diagnosis', procedures='procedure', key_labs='lab_result',
                exams='exam_report', vitals='vital_sign', billing='billing')
DIMENSION = dict(basics='other', diagnoses='diagnosis', procedures='procedure', key_labs='lab', medications='medication',
                 exams='other', vitals='other', billing='other')
MED_PRODUCT_FIELDS = ('approval_number', 'manufacturer', 'marketing_authorization_holder', 'ingredient_qualifier',
                      'dosage_form', 'specifications', 'specification', 'specification_raw', 'strength')
MED_FIELDS = MED_PRODUCT_FIELDS + ('entry_id', 'name', 'name_raw', 'dose', 'unit', 'route', 'frequency', 'start_time', 'stop_time',
              'order_type', 'source_role', 'classification', 'quality', 'issues', 'reference_only',
              'route_raw', 'frequency_raw', 'terminology', 'terminology_ref')


def compact_medication(row):
    """Whole navigation fields only; this projection never mints evidence."""
    fields = ('approval_number', 'manufacturer', 'marketing_authorization_holder', 'ingredient_qualifier',
              'dosage_form', 'specifications', 'specification', 'specification_raw', 'strength', 'entry_id', 'name', 'dose', 'unit', 'frequency', 'route', 'start_time', 'stop_time',
              'order_type', 'source_role', 'classification', 'quality', 'issues', 'reference_only',
              'name_raw', 'route_raw', 'frequency_raw', 'terminology', 'terminology_ref', 'scope_screen')
    item = {k: row.get(k) for k in fields if k not in MED_PRODUCT_FIELDS or row.get(k) is not None}
    if item.get('terminology'):
        from app.services.patient_record_terminology import compact_matches
        item['terminology'] = compact_matches(item['terminology'])
    if 'system_normalization' in row:
        item.pop('terminology', None)
        item['system_normalization'] = row['system_normalization']
    if not item['name']: item['name_raw'] = row.get('name_raw')
    return item


def model_medication(row):
    """Project after host arithmetic; vocabulary coverage is not record coverage."""
    item = deepcopy(row)
    if item.get('scope_screen') and 'status' in item['scope_screen']:
        scope = item['scope_screen']
        instruction = {
            'outside_scope': '系统已确认本药类别不属于本次检查范围，整药不适用。',
            'in_scope': '系统已确认本药类别属于本次检查范围，须完成正常检查。',
        }.get(scope.get('status'), '系统词典未确定类别关系，请你自己判断类别。')
        item['scope_screen'] = {k:v for k,v in scope.items()
                                if k in ('requirement', 'scope_classes', 'drug_classes')}
        item['scope_screen']['instruction'] = instruction
        if scope.get('requirement'):
            item['scope_screen']['instruction'] += ('本药是否属于' + scope['requirement'] +
                '？在drug_classification.in_requirement回答yes/no；无法判断类别时status填unknown。')
        if not scope.get('scope_classes'):
            # No explicit class-limited requirement: all drugs need normal
            # checking, so repeating an empty scope hint adds no information.
            item.pop('scope_screen')
    terminology = item.get('terminology')
    if not terminology:
        return item  # Legacy packets have no vocabulary state to disambiguate.
    item.pop('terminology')
    notes = {}
    labels = dict(matched='已收录该写法', unknown='未收录该写法',
                  ambiguous='该写法有多义匹配', broader_only='该写法仅匹配到宽泛概念')
    for key in ('route', 'frequency'):
        # Raw spelling is the clinical input; host status remains private.
        raw = item.get(key + '_raw') or (terminology.get(key) or {}).get('raw_text') or item.get(key)
        if raw:
            item[key] = item[key + '_raw'] = raw
        if key in terminology:
            notes[key] = ('系统标准化：' + labels.get(terminology[key].get('status'), '该写法未完成标准化')
                          + f'（原文见 {key}_raw）；词库状态不代表病历缺失或未解析')
    if notes:
        item['system_normalization'] = notes
    return item


class DeliverySet:
    """Only model-visible packets activate refs. Never use mark_returned alone."""
    def __init__(self, context):
        from app.services.exclusion_mention_evidence import SearchMentionEvidence
        from app.services.material_blocks.supplements import SupplementDelivery
        self.context = context
        self.search_mentions = SearchMentionEvidence(context.get('general_run_id', ''))
        self.ranges = {}
        self.kb_content = {}
        self.kb_section_content = {}
        self.supplements = SupplementDelivery(self.ranges)
        self.supplement_receipts = self.supplements.receipts
        self.medications = []
        self.expected = {}
        self.expected_complete = True
        self.facts = {}
        self.computed_texts = ()
        self.computations = {}
        self.ledger_mode = None

    def receive(self, name, payload):
        payload = deepcopy(payload)
        if name == 'patient_record_medication_list':
            self.medications.append(payload)
        def walk(value):
            if isinstance(value, dict):
                ref = value.get('source_ref')
                if ref and type(value.get('start')) is int and type(value.get('end')) is int:
                    self.ranges.setdefault(ref, []).append((value['start'], value['end']))
                if ref and isinstance(value.get('content'), str):
                    self.kb_content[ref] = delivered_text(value)
                    if name == 'search_skill_kb' and value.get('section_name'):
                        parts = self.kb_section_content.setdefault(ref, [])
                        text = delivered_text(value)
                        if text not in parts:
                            parts.append(text)
                for child in value.values(): walk(child)
            elif isinstance(value, list):
                for child in value: walk(child)
        walk(payload)

    def activate(self, materials):
        for material in materials:
            if material['block_id'].startswith('supplementation.'):
                if material['items'] and all('source' in item for item in material['items']):
                    self.supplements.prepare(material)
                self.supplements.sent(material)
            else:
                self.receive('material', material)
            if material['block_id'] == 'record.medications':
                items = [{**i, **({'scope_screen': deepcopy(self.expected[i['entry_id']]['scope_screen'])}
                         if self.expected.get(i['entry_id'], {}).get('scope_screen') else {})} for i in material['items']]
                self.receive('patient_record_medication_list', dict(ok=True,
                    **{k:self.context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
                    items=items))
            for item in material['items']:
                if item.get('fact_id') and item.get('record_refs'):
                    self.facts[item['fact_id']] = {k:item[k] for k in ('fact_id','dimension','record_refs')}
        self.computed_texts = list(dict.fromkeys(text for material in materials
            for fact in material.get('computed_facts', []) if fact.get('status') == 'computed'
            and all(identity in self.facts for identity in fact['fact_ids'])
            for text in [fact['text']]))
        if getattr(self, 'facts_first', False):
            for material in materials:
                for result in material.get('computed_facts', []):
                    if (result.get('status') == 'computed' and result.get('fact_id')
                            and result.get('record_refs') and result.get('fact_ids')
                            and all(fid in self.facts for fid in result['fact_ids'])
                            and all(self.allows(r['source_ref'], **r['subrange']) for r in result['record_refs'])):
                        self.computations[result['fact_id']] = deepcopy(result)
                        self.facts[result['fact_id']] = {k:deepcopy(result[k]) for k in ('fact_id','dimension','record_refs')}

    def allows(self, ref, start, end):
        if getattr(self, 'skill_defined_scope', False):
            cursor = start
            for a, b in sorted(set(self.ranges.get(ref, []))):
                if a <= cursor < b:
                    cursor = max(cursor, b)
                if start < end <= cursor:
                    return True
            return False
        return any(a <= start < end <= b for a,b in self.ranges.get(ref, []))


class Preparation:
    def __init__(self, dispatch, budget, delivery, profiles=None, available_tools=None, cancelled=lambda:False):
        self.dispatch = dispatch
        self.budget = budget
        self.delivery = delivery
        self.profiles = profiles or {}
        self.available_tools = available_tools
        self.cancelled = cancelled
        self.original_cache = {}
        # Set by the skill loop, whose request carries only SENT_SOURCE_FIELDS.
        self.sent_originals = False
        # Set with the model-side page view (compact_view.packet); declared
        # original blocks are then charged at their sent size.
        self.packet_view = None
        self.projection_cache = {}
        self.projection_gaps = {}
        self.medication_rows = None
        self.defer_medication_evidence = False
        self.computed_texts = []
        # Basics labels with their outcome and original length; no values.
        self.diagnostics = []
        self.window_diagnostics = []
        # Navigation only, including rows omitted by the material block cap.
        # Used by the unified reader; never treated as model-delivered evidence.
        self.enumerated_objects = {}
        self.navigation_pages = {}
        # material_id -> selected locations of a deliver_originals declaration,
        # in page order, with the objects read from each; drives pending reads.
        self.declared_originals = {}
        self.enumeration_complete = {}
        self.overview_cache = None
        self._overview_metadata = None

    def call(self, name, params, *, prefetch=True):
        if self.available_tools is not None and name not in self.available_tools:
            raise ValueError('MATERIAL_TOOL_NOT_AUTHORIZED:' + name)
        if self.cancelled(): self.budget.stop('cancelled')
        if prefetch: self.budget.prefetch()
        self.budget.remaining()
        if name == 'search_skill_kb': self.budget.kb()
        token = MATERIAL_FETCH.set(prefetch)
        cache_token = MATERIAL_CACHE.set(self.projection_cache)
        try:
            result = self.dispatch(name, params)
        finally:
            MATERIAL_CACHE.reset(cache_token)
            MATERIAL_FETCH.reset(token)
        payload = result.payload if hasattr(result, 'payload') else result
        if payload.get('ok') is False:
            if operational_failure(payload):
                return payload
            # No generic error-to-partial conversion: ACL, scope and frozen
            # identity failures remain authoritative.
            raise ValueError('MATERIAL_DISPATCH_REJECTED:%s:%s' % (name, str(payload.get('error_code') or payload.get('error') or 'invalid')[:200]))
        if prefetch:
            self.budget.prepared_chars += size(payload)
            if self.budget.prepared_chars > self.budget.limits['max_prepared_chars']:
                self.budget.stop('prefetch_storage_cap')
        return payload

    def rows(self, name, params):
        """Lossless reconstruction of the shared output-budget stream."""
        cursor = 0
        fragments = {}
        while True:
            payload = self.call(name, {**params, 'cursor': cursor})
            overview_metadata = (getattr(self, '_overview_metadata', None)
                if name == 'patient_record_overview' and not params.get('document_type') else None)
            if overview_metadata is not None:
                overview_metadata.update({k:deepcopy(payload[k]) for k in
                    ('total', 'document_type_counts') if k in payload})
            if payload.get('status') == 'classification_unavailable':
                self.projection_gaps[(name, params.get('category'))] = 'classification_unavailable'
            for row in payload.get('items', []):
                if row.get('kind') in ('json_fragment', 'metadata_fragment'):
                    identity = (row['kind'], row['item_index'])
                    pieces = fragments.setdefault(identity, [])
                    if row['fragment_index'] != len(pieces): raise ValueError('MATERIAL_FRAGMENT_ORDER_INVALID')
                    pieces.append(row['json_fragment'])
                    if len(pieces) == row['fragment_count']:
                        item = json.loads(''.join(pieces)); del fragments[identity]
                        if row['kind'] == 'json_fragment': yield item, payload
                        elif overview_metadata is not None:
                            overview_metadata.update({k:deepcopy(item[k]) for k in
                                ('total', 'document_type_counts') if k in item})
                else: yield row, payload
            if not payload.get('has_more'):
                if fragments: raise ValueError('MATERIAL_FRAGMENT_INCOMPLETE')
                break
            next_cursor = payload.get('next_cursor')
            if name == 'patient_record_overview':
                if not isinstance(next_cursor, (int,str)) or next_cursor == cursor:
                    raise ValueError('MATERIAL_CURSOR_INVALID')
            elif type(next_cursor) is not int or next_cursor <= cursor:
                raise ValueError('MATERIAL_CURSOR_INVALID')
            cursor = next_cursor

    def record_overview(self):
        """Whole authorized directory and its original counts; navigation only."""
        if self.available_tools is not None and 'patient_record_overview' not in self.available_tools:
            return None
        if self.overview_cache is None:
            self._overview_metadata = {}
            try:
                documents = [row for row, _ in self.rows('patient_record_overview', {})]
                # Empty streams still carry metadata. Missing counts stay unknown;
                # selected pages are never used to estimate the whole record size.
                self.overview_cache = dict(self._overview_metadata, items=documents)
            finally:
                self._overview_metadata = None
        return self.overview_cache

    def original(self, location, max_packages=2):
        key = encoded(location)
        if key in self.original_cache: return self.original_cache[key]
        from app.services.patient_record_slim_tools import full_source
        items = []; continuation = None
        for _ in range(max_packages):
            args = {'continuation': continuation} if continuation else location
            payload = self.call('patient_record_read_original', args)
            for row in payload.get('items', []):
                source = full_source(payload, row.get('source', {}))
                if source.get('citation_eligible') is not True: raise ValueError('MATERIAL_ORIGINAL_NOT_CITABLE')
                original = dict(text=row['text'], source=source, quality=row.get('quality', payload.get('quality')),
                    usage_restrictions=row.get('usage_restrictions', []), structure_defect=row.get('structure_defect'))
                # Charge the block budget for what the model is sent: the skill
                # loop drops receipt host state (~350 chars each) before sending,
                # so measuring it here crowded out whole objects.
                items.append(sent_original(original) if self.sent_originals else original)
            continuation = payload.get('continuation') if payload.get('has_more') else None
            if not continuation: break
        result = (items, continuation)
        self.original_cache[key] = result
        return result


# Source fields a facts-first model request carries; the rest is receipt host state.
SENT_SOURCE_FIELDS = ('source_ref','start','end','page_no','unit_id','unit_length','version_id','parse_run_id','locator','citation_eligible','physical_spans')


def sent_original(original):
    """Project one original to its facts-first sent form, in place."""
    original['source'] = {k:v for k,v in original['source'].items() if k in SENT_SOURCE_FIELDS}
    for key in ('quality','usage_restrictions','structure_defect'):
        if original.get(key) is None or original.get(key) == []:
            original.pop(key, None)
    return original


def drop_satisfied_required_gaps(material):
    """A field counts as delivered once any occurrence with record refs is
    delivered; skipped repeats of it must not read as a missing fact."""
    delivered = {str((item.get('fields') or {}).get('name') or '') for item in material.get('items', [])
                 if item.get('record_refs')}
    material['gaps'] = [g for g in material.get('gaps', []) if not (
        g.get('code') == 'required_fact_not_delivered' and str(g.get('field') or '') in delivered)]
    return material


def object_location(source):
    """Frozen object locator. Row offsets (char_start/char_end) keep the same
    range the fast path cites, so a later on-demand window can deliver it."""
    location = {k:source[k] for k in ('page_no','unit_id','start','end','version_id','parse_run_id','locator') if k in source}
    for key in ('start', 'end'):
        if key not in location and type(source.get('char_' + key)) is int:
            location[key] = source['char_' + key]
    return location


def gap(code, **fields):
    return dict(code=code, **fields)


def original_navigation(location, documents):
    locator = location.get('locator') or {}
    document_id = location.get('record_document_id') or locator.get('record_document_id')
    page = location.get('page_no')
    matches = [doc for doc in documents if
        (document_id and document_id == (doc.get('record_document_id') or doc.get('document_id'))) or
        (not document_id and page is not None and doc.get('start_page') is not None and
         doc.get('end_page') is not None and doc['start_page'] <= page <= doc['end_page'])]
    kinds = list(dict.fromkeys(doc['type'] for doc in matches if doc.get('type')))
    dates = list(dict.fromkeys(str(date) for doc in matches
        for date in [doc.get('date_raw') or doc.get('date')] if date))
    parts = ([' / '.join(kinds)] if kinds else []) + ([f'第{page}页'] if page is not None else []) + dates
    source_kind = ('mda_medcase' if locator.get('kind') == 'snapshot_detail' or
        any(doc.get('source_kind') == 'mda_medcase' for doc in matches) else 'pdf')
    return dict(name=' · '.join(parts) or '原文', date=' / '.join(dates), source_kind=source_kind)


def prune_originals(material):
    used = {(ref['source_ref'],ref.get('subrange',{}).get('start'),ref.get('subrange',{}).get('end'))
            for item in material['items'] for ref in item.get('record_refs', [])}
    material['originals'] = [o for o in material.get('originals', []) if tuple(o['source'][k] for k in ('source_ref','start','end')) in used]


def _block_size(preparation, params):
    view = getattr(preparation, 'packet_view', None)
    if view is None or params.get('deliver_originals') is not True:
        return size
    return lambda value: size(view(value))


def assemble(preparation, block, params, max_chars):
    p = preparation
    size = _block_size(p, params)
    kind = block.id.split('.')[1]
    result = dict(block_id=block.id, block_version=block.version, status='partial', items=[],
        coverage=dict(expected_count=0, delivered_count=0, pending_count=0), gaps=[], has_more=False, originals=[],
        delivery=dict(material_id=hashlib.sha256(encoded([block.id, params]).encode()).hexdigest()[:24],
                      payload_hash='0'*64, chars=0), source_refs=[])
    expected = 0
    enumeration_complete = False
    def add(item):
        # Whole values only; no clipping units, negation, or a returned interval.
        item = dict(item)
        originals = item.pop('originals', [])
        def identity(o): return tuple(o['source'][k] for k in ('source_ref','start','end'))
        existing = {identity(o) for o in result['originals']}
        added = [o for o in originals if identity(o) not in existing]
        existing_index = next((i for i, old in enumerate(result['items']) if kind == 'medications' and old.get('entry_id') == item.get('entry_id')), None)
        candidate_items = list(result['items'])
        if existing_index is None: candidate_items.append(item)
        else: candidate_items[existing_index] = item
        candidate = {**result, 'items': candidate_items, 'originals':result['originals'] + added}
        # Medication originals are required evidence, not optional enrichment.
        # Keep them until the run's actual input admission; the old block cap
        # left later ledger entries visible but impossible to cite.
        if size(candidate) > max_chars - 700 and kind != 'medications':
            return False
        result['items'] = candidate_items
        result['originals'].extend(added)
        return True
    def linked(row, identity, dimension):
        sources = row.get('sources', [])
        if kind == 'medications':
            sources = row.get('sources') or [s for o in row.get('occurrences', []) for s in o.get('sources', [])]
        fields = row.get('fields') or {}
        label = ''.join(str(fields.get('name') or row.get('name') or '').split())
        originals = []; used = set()
        if len(sources)>2:
            result['gaps'].append(gap('source_locations_pending',item_id=identity,count=len(sources)-2))
        for source in sources[:2]:
            location = {k:source[k] for k in ('page_no','unit_id') if source.get(k) is not None}
            if not location.get('page_no') and not (source.get('locator',{}).get('kind')=='snapshot_detail' and location.get('unit_id')):
                result['gaps'].append(gap('source_location_missing', item_id=identity)); continue
            cache_key = encoded([location,source.get('start'),source.get('end'),source.get('char_start'),source.get('char_end')])
            if cache_key in used: continue
            used.add(cache_key)
            original, continuation = p.original(location)
            # Use the existing row/field literal span to choose a visible
            # subrange, keeping context and original absolute offsets.
            excerpt = source.get('excerpt')
            selected = []
            for original_item in original:
                text = original_item['text']
                position = text.find(excerpt) if isinstance(excerpt,str) and excerpt else -1
                absolute_start = source.get('start',source.get('char_start'))
                absolute_end = source.get('end',source.get('char_end'))
                base = original_item['source']['start']
                lo,hi = 0,len(text)
                if type(absolute_start) is int and type(absolute_end) is int and absolute_start < absolute_end:
                    lo,hi = max(0,absolute_start-base-80),min(len(text),absolute_end-base+80)
                    if not (lo < hi and lo < len(text) and hi > 0): continue
                elif position >= 0 and len(excerpt) < len(text):
                    lo,hi = max(0,position-80),min(len(text),position+len(excerpt)+80)
                # Narrow every long selected window, including table-wide fact
                # offsets. Map OCR whitespace matches back to original positions.
                window = text[lo:hi]
                if kind == 'basics':
                    # Lengths and booleans only: which branch chose the window.
                    p.window_diagnostics.append(dict(label=label[:12], text_chars=len(text), window_chars=len(window),
                        offsets=[type(absolute_start).__name__, type(absolute_end).__name__], label_found=bool(label) and label in ''.join(window.split())))
                if len(window) > 300 and label and not getattr(p.delivery, 'facts_first', False):
                    positions = [i for i,c in enumerate(window) if not c.isspace()]
                    at = ''.join(window[i] for i in positions).find(label)
                    if at >= 0:
                        start = lo
                        lo,hi = start+max(0,positions[at]-80),start+min(len(window),positions[at+len(label)-1]+1+160)
                if lo != 0 or hi != len(text):
                    original_item = deepcopy(original_item)
                    original_item['text'] = text[lo:hi]
                    original_item['source'].update(start=base+lo,end=base+hi)
                selected.append(original_item)
            originals.extend(selected)
            if continuation: result['gaps'].append(gap('original_partial', item_id=identity))
        # Once label-bearing evidence is available, long unrelated windows
        # must not crowd the item out of the delivery budget.
        if label and any(label in ''.join(o['text'].split()) for o in originals):
            kept = [o for o in originals if len(o['text']) <= 300 or label in ''.join(o['text'].split())]
            if len(kept) < len(originals):
                result['gaps'].append(gap('original_label_absent', item_id=identity, count=len(originals)-len(kept)))
            originals = kept
        if not originals: result['gaps'].append(gap('record_evidence_missing', item_id=identity))
        # Shared ref ranges are carried beside derived navigation fields. The
        # derived values never acquire evidence eligibility by association.
        return dict(fact_id=identity, dimension=dimension,
            record_refs=[{'source_ref':o['source']['source_ref'], 'subrange':
                          {k:o['source'][k] for k in ('start','end')}} for o in originals], originals=originals)
    try:
        if kind == 'topic_search':
            queries = params.get('queries', [])
            chosen = queries[:params.get('max_queries', 2)]
            if p.available_tools is not None and 'search_skill_kb' not in p.available_tools:
                # No readable bound references means no KB executor. Keep a
                # named gap, as per-drug lookup does, without granting a tool.
                chosen = []
                result['gaps'].append(gap('lookup_unavailable'))
            for query in chosen:
                # References resolve frozen inputs/earlier blocks, never model
                # guessed synonyms. Keep whole terms and declare omissions.
                context_terms = ([params['focus_ref']] if params.get('focus_ref') else []) + params.get('drug_names_ref', [])
                pending_terms = 0
                for term in dict.fromkeys(context_terms):
                    if term and len(query) + len(term) + 1 <= 300:
                        query += ' ' + term
                    elif term:
                        pending_terms += 1
                if pending_terms: result['gaps'].append(gap('query_context_pending', count=pending_terms))
                payload = p.call('search_skill_kb', {'query': query, 'top_k':params.get('top_k', 3)})
                if operational_failure(payload):
                    result['gaps'].append(gap('basis_retrieval_failed', error_code=payload['error_code'])); continue
                for hit in payload.get('results', []):
                    expected += 1
                    item = {k:hit[k] for k in ('title','doc_title','document_name','document_id','page','page_no','source_ref','source_type','content','truncated','original_chars','delivered_start','delivered_end') if k in hit}
                    if not add(item): result['gaps'].append(gap('block_budget')); break
                if not payload.get('results'): result['gaps'].append(gap('basis_not_found'))
            if len(chosen) < len(queries): result['gaps'].append(gap('queries_pending', count=len(queries)-len(chosen)))
        elif kind == 'original_pages':
            enumeration_complete = True
            locations = params.get('locations', []) + [{'page_no':page} for page in params.get('pages', [])]
            skill_loop = getattr(p.delivery, 'skill_defined_scope', False)
            overview = p.record_overview() if skill_loop or params.get('document_types') else None
            documents = (overview or {}).get('items', [])
            if params.get('document_types'):
                for doc in documents:
                    if doc.get('type') in params['document_types']:
                        if doc.get('source_kind')=='mda_medcase': locations.append({'record_document_id':doc.get('record_document_id') or doc['document_id']})
                        else: locations.extend({'page_no':page} for page in range(doc['start_page'], doc['end_page']+1))
            if not locations: result['gaps'].append(gap('page_selection_missing'))
            if skill_loop:
                # Freeze all selected pages before bounded prefetch can stop.
                for location in locations:
                    identity = 'page_' + hashlib.sha256(encoded(location).encode()).hexdigest()[:20]
                    p.navigation_pages[(block.id, identity)] = dict(block_id=block.id,
                        object_id=identity, **original_navigation(location, documents),
                        locations=[dict(location)], record_refs=[])
            deliver = params.get('deliver_originals') is True
            if getattr(p.delivery, 'facts_first', False) and not deliver:
                expected = len(locations)
                result['gaps'].append(gap('original_navigation_only', count=expected))
                locations = []
            # Declared delivery: page order, stop reading once the block is full
            # so a long document type cannot spend the prefetch window. Unread
            # pages stay in the frozen navigation and become pending reads.
            declared = None
            if deliver:
                declared = p.declared_originals[result['delivery']['material_id']] = [
                    dict(location=dict(location), object_ids=[], read=False, complete=False) for location in locations]
            full = False
            for index, location in enumerate(locations):
                if full: break
                originals, continuation = p.original(location, params.get('max_packages', 2))
                if declared is not None:
                    # Unfinished page: the receipt continuation reads only its tail.
                    declared[index].update(read=True, complete=not continuation, continuation=continuation)
                for item in originals:
                    expected += 1
                    source = item['source']
                    identity = 'original_' + hashlib.sha256(encoded([source['source_ref'], source['start'], source['end']]).encode()).hexdigest()[:20]
                    loc = {k:source[k] for k in ('page_no','unit_id','start','end','version_id','parse_run_id','locator') if k in source}
                    # A reread mints a fresh fragment receipt and virtual unit ID.
                    # Coverage must still match the same underlying text ranges.
                    original_locations = [loc]
                    if source.get('physical_spans'):
                        original_locations = [{**loc, 'unit_id':unit_id, 'start':start, 'end':end}
                            for unit_id, start, end, _ in physical_parts(item)]
                    p.enumerated_objects[(block.id, identity)] = dict(block_id=block.id, object_id=identity,
                        locations=original_locations,
                        record_refs=[dict(source_ref=source['source_ref'], subrange={k:source[k] for k in ('start','end')})])
                    if declared is not None:
                        declared[index]['object_ids'].append(identity)
                for item in originals:
                    if not add(item):
                        result['gaps'].append(gap('block_budget'))
                        full = deliver
                        break
                if continuation:
                    enumeration_complete = False
                    result['gaps'].append(gap('original_partial'))
            unread = sum(1 for entry in declared or [] if not entry['read'])
            if unread:
                enumeration_complete = False
                result['gaps'].append(gap('block_budget', pages_unread=unread))
        else:
            if kind == 'medications':
                tool = 'patient_record_medication_list'; args = {'detail':True}
            else:
                tool = 'patient_record_list_records'; args = {'category':CATEGORY[kind], 'detail':True}
            names = params.get('names', ['年龄','性别','体重','过敏'] if kind == 'basics' else [])
            terms = params.get('terms', p.profiles.get(params.get('profile'), []))
            if kind == 'key_labs' and params.get('focus'):
                mapped = params.get('focus_areas', {}).get(params['focus'])
                if mapped: terms = mapped
                else: result['gaps'].append(gap('focus_mapping_missing'))
            result['required_fact_ids'] = []
            present = set()
            def remember(row):
                identity = ('m_' + row['entry_id']) if kind == 'medications' else kind + '_' + re.sub(r'[^\w-]', '-', str(row.get('fact_id')))
                p.enumerated_objects.setdefault((block.id, identity), dict(
                    block_id=block.id, object_id=identity, entry_id=row.get('entry_id'),
                    locations=[object_location(s) for s in row.get('sources', [])], record_refs=[]))
                if getattr(p.delivery, 'skill_defined_scope', False):
                    fields = row.get('fields') or row
                    p.enumerated_objects[(block.id, identity)].update(
                        name=str(fields.get('name') or fields.get('name_raw') or ''),
                        date=str(fields.get('date') or fields.get('start_time') or fields.get('sampling_time') or ''))
            def selected_rows():
                if kind == 'medications' and p.medication_rows is not None:
                    for row, payload in p.medication_rows:
                        remember(row)
                        yield row, payload
                    return
                # Labs are read in full: listed terms only set priority below.
                words = names if kind=='basics' else []
                seen = set()
                for word in words or [None]:
                    for row,payload in p.rows(tool,{**args,**({'query':word} if word else {})}):
                        key = row.get('fact_id',row.get('entry_id'))
                        if key not in seen:
                            seen.add(key); remember(row); yield row,payload
            rows = selected_rows()
            if kind=='medications':
                enumerated = []
                for row,payload in rows:
                    enumerated.append((row,payload))
                    if row.get('classification')=='drug' and row.get('source_role') in ('order','discharge_medication'):
                        p.delivery.expected[row['entry_id']] = {k:row.get(k) for k in MED_FIELDS if k not in MED_PRODUCT_FIELDS or row.get(k) is not None}
                enumeration_complete = p.delivery.expected_complete
                # Reserve every ledger row before admitting any original text.
                result['items'] = [compact_medication(row) for row, _ in enumerated
                    if row['entry_id'] in p.delivery.expected]
                # The block cap bounds optional enrichment, never the mandatory ledger.
                # A larger compact minimum still faces the unchanged per-call cap.
                max_chars = max(max_chars, size(result) + 700)
                rows = enumerated
            else:
                # Distinct names first: one row per name before any repeat, so a
                # value copied onto every document (e.g. age) cannot crowd out
                # weight or allergy within the block budget. Page order is kept
                # within each pass.
                # Labs: listed terms are priority, not a whitelist; then results
                # flagged abnormal, then the rest, until the block is full.
                rows = list(rows); enumeration_complete = True; passes = {}; ranked = []
                for index, pair in enumerate(rows):
                    fields = pair[0].get('fields') or {}
                    name = str(fields.get('name') or '')
                    passes[name] = passes.get(name, -1) + 1
                    rank, term_index = 0, 0
                    if kind == 'key_labs':
                        flag = str(fields.get('abnormal_flag') or '').strip().casefold()
                        listed = [i for i, t in enumerate(terms) if t.casefold() in name.casefold()]
                        # Listed terms keep the author's order (e.g. creatinine first).
                        rank, term_index = (0, listed[0]) if listed else (1 if flag in ABNORMAL_FLAGS else 2, 0)
                    ranked.append((rank, passes[name], term_index, index))
                rows = [rows[index] for *_, index in sorted(ranked)]
            for row, payload in rows:
                if payload.get('status') not in ('complete', None):
                    if not any(g['code']=='projection_partial' for g in result['gaps']):
                        result['gaps'].append(gap('projection_partial'))
                fields = row.get('fields', {})
                name = str(fields.get('name') or '')
                if kind == 'medications':
                    if row.get('source_role') not in ('order','discharge_medication'):
                        # Enumerate the universe regardless of author focus/partitions.
                        if row.get('classification') == 'drug': p.delivery.expected[row['entry_id']] = {k:row.get(k) for k in MED_FIELDS if k not in MED_PRODUCT_FIELDS or row.get(k) is not None}
                        continue
                    if row.get('classification') == 'drug': p.delivery.expected[row['entry_id']] = {k:row.get(k) for k in MED_FIELDS if k not in MED_PRODUCT_FIELDS or row.get(k) is not None}
                    item = {k:row.get(k) for k in MED_FIELDS if k not in MED_PRODUCT_FIELDS or row.get(k) is not None}
                    occurrences = row.get('occurrences', [])
                    item['groups'] = row.get('groups',[]) if isinstance(occurrences,dict) else sorted({o['group_id'] for o in occurrences if o.get('group_id')})
                    item['occurrence_count'] = occurrences.get('count',0) if isinstance(occurrences,dict) else len(occurrences)
                    if getattr(p.delivery, 'facts_first', False):
                        item = {k:v for k,v in item.items() if v is not None and v != []}
                        for key in ('terminology','terminology_ref'):
                            item.pop(key, None)
                    if row.get('source_locations_pending'):
                        result['gaps'].append(gap('source_locations_pending',item_id=row['entry_id'],count=row['source_locations_pending']))
                    result['list_id'] = payload.get('list_id')
                    result['reference_summary'] = payload.get('partitions', {})
                    if payload.get('undetermined', {}).get('count'):
                        if not any(g['code']=='undetermined_medications' for g in result['gaps']): result['gaps'].append(gap('undetermined_medications'))
                    identity = 'm_' + row['entry_id']
                else:
                    matched = [word for word in names if word.casefold() in name.casefold()]
                    if names and not matched: continue
                    present.update(matched)
                    if params.get('abnormal_only'):
                        flag = str(fields.get('abnormal_flag') or '').strip().casefold()
                        if flag not in ABNORMAL_FLAGS:
                            if flag not in ('','正常','normal','n'):
                                result['gaps'].append(gap('abnormal_flag_unrecognised',item_id=row.get('fact_id')))
                            continue
                    date = str(fields.get('date') or fields.get('sampling_time') or fields.get('report_time') or '')
                    if (params.get('date_from') or params.get('date_to')) and not date:
                        expected += 1
                        result['gaps'].append(gap('date_missing_for_filter',item_id=row.get('fact_id')))
                        continue
                    if params.get('date_from') and date < params['date_from']: continue
                    if params.get('date_to') and date[:10] > params['date_to']: continue
                    item = dict(fields=fields, quality=row.get('quality'), citation_eligible=False)
                    # Record-centre fact ids may contain ':'; the report gate only
                    # accepts [\w-] ids, and the model copies these verbatim.
                    identity = kind + '_' + re.sub(r'[^\w-]', '-', str(row.get('fact_id')))
                    if kind == 'procedures': result['gaps'].append(gap('exact_procedure_time_unverified', item_id=identity))
                    if kind == 'key_labs' and not fields.get('reference_range'): result['gaps'].append(gap('reference_range_missing', item_id=identity))
                expected += 1
                p.enumerated_objects[(block.id, identity)].update(dict(
                    block_id=block.id, object_id=identity, entry_id=row.get('entry_id'),
                    locations=[object_location(s) for s in row.get('sources', [])],
                    record_refs=[]))
                # Continue enumerating meds after the visible block fills, but
                # never read discarded entries merely to mint receipts.
                label = str(fields.get('name') or '')[:12] if kind == 'basics' else None
                if kind != 'medications' and size(result) + size(item) > max_chars - 1200:
                    if label is not None:
                        p.diagnostics.append(dict(label=label, outcome='skipped_before_linking'))
                        result['gaps'].append(gap('required_fact_not_delivered', field=name, fact_id=identity, detail='block_budget'))
                    elif kind == 'key_labs' and any(t.casefold() in name.casefold() for t in terms):
                        result['gaps'].append(gap('required_fact_not_delivered', field=name, fact_id=identity, detail='block_budget'))
                    continue
                if kind == 'medications' and p.defer_medication_evidence:
                    add(item)
                    continue
                item.update(linked(row, identity, DIMENSION[kind]))
                p.enumerated_objects[(block.id, identity)]['record_refs'] = deepcopy(item.get('record_refs', []))
                added = add(item)
                required = kind == 'basics' or (kind == 'key_labs' and any(t.casefold() in name.casefold() for t in terms))
                if required:
                    if added:
                        result['required_fact_ids'].append(identity)
                    if not added or not item.get('record_refs'):
                        result['gaps'].append(gap('required_fact_not_delivered', field=name, fact_id=identity,
                            detail='block_budget' if not added else 'record_evidence_missing'))
                if kind == 'medications' and not added:
                    result['gaps'].append(gap('record_evidence_missing', item_id=identity))
                if label is not None:
                    p.diagnostics.append(dict(label=label, outcome='added' if added else 'did_not_fit',
                        original_chars=sum(len(o['text']) for o in item.get('originals', [])),
                        block_chars=size(result)))
            unavailable = p.projection_gaps.get((tool, args.get('category')))
            if unavailable:
                enumeration_complete = False
                result['gaps'].append(gap(unavailable, detail='事实代次不可用，不能把空投影解释为无疾病或无用药；需补读或人工'))
                if kind == 'medications':
                    p.delivery.expected_complete = False
            for word in names:
                if word not in present: result['gaps'].append(gap('field_not_found', field=word))
            if kind == 'medications': result['drug_names'] = list(dict.fromkeys(i.get('name') for i in result['items'] if i.get('name')))
    except BudgetExceeded as exc:
        if kind == 'medications': p.delivery.expected_complete = enumeration_complete
        result['gaps'].append(gap(str(exc)))
    except HTTPException as exc:
        if exc.status_code == 409 and exc.detail in ('PATIENT_RECORD_MEDICATION_SNAPSHOT_UNAVAILABLE','PATIENT_RECORD_PAGE_UNAVAILABLE'):
            result['gaps'].append(gap(str(exc.detail)))
        else: raise
    if kind == 'medications': expected = len(p.delivery.expected)
    if block.id.startswith('record.'):
        p.enumeration_complete[block.id] = enumeration_complete
    result['coverage'] = dict(expected_count=expected, delivered_count=len(result['items']), pending_count=max(0,expected-len(result['items'])))
    if kind == 'medications': result['coverage']['expected_complete'] = p.delivery.expected_complete
    if expected > len(result['items']): result['gaps'].append(gap('material_pending', count=expected-len(result['items'])))
    if not result['items']: result['gaps'].append(gap('material_empty'))
    # Repeated missing occurrences share a named field gap, without losing counts.
    required_gaps = {}
    other_gaps = []
    for value in result['gaps']:
        if value['code'] != 'required_fact_not_delivered':
            other_gaps.append(value)
            continue
        key = (value.get('field'), value.get('detail'))
        if key not in required_gaps:
            required_gaps[key] = {**value, 'count': 0}
        required_gaps[key]['count'] += 1
    result['gaps'] = other_gaps + list(required_gaps.values())
    # Gap descriptions are bounded too. Preserve counts when an audit would
    # consume the block, rather than silently truncate individual fields.
    counts = {}
    for value in result['gaps']: counts[value['code']] = counts.get(value['code'],0)+1
    if size(result) > max_chars - 300:
        result['gaps'] = [g for g in result['gaps'] if g['code'] == 'required_fact_not_delivered'] + [dict(code=k,count=v) for k,v in counts.items() if k != 'required_fact_not_delivered']
    if size(result) > max_chars - 200:
        result.pop('reference_summary',None)
        result.pop('drug_names',None)
    while kind != 'medications' and size(result) > max_chars - 200 and result['items']:
        removed = result['items'].pop()
        required_gap = gap('required_fact_not_delivered', field=(removed.get('fields') or {}).get('name'), fact_id=removed.get('fact_id'), detail='block_budget') if removed.get('fact_id') in result.get('required_fact_ids', []) else None
        prune_originals(result)
        result['coverage']['delivered_count'] -= 1
        result['coverage']['pending_count'] += 1
        result['gaps'] = [g for g in result['gaps'] if g['code'] == 'required_fact_not_delivered'] + [gap('block_budget')]
        if required_gap: result['gaps'].append(required_gap)
    drop_satisfied_required_gaps(result)
    result['has_more'] = bool(result['coverage']['pending_count'] or result['gaps'])
    result['status'] = 'partial' if result['has_more'] else 'complete'
    refs = [{k:o['source'][k] for k in ('source_ref','start','end')} for o in result['originals']]
    for item in result['items']:
        for original in item.get('originals', [item] if 'source' in item else []):
            source = original['source']
            refs.append({k:source[k] for k in ('source_ref','start','end')})
    # Per-item refs are the linkage; avoid duplicating them in a long top-level list.
    result['source_refs'] = list(dict.fromkeys(r['source_ref'] for r in refs))[:30]
    if size(result) > max_chars - 100: result['source_refs'] = []
    result['delivery']['payload_hash'] = hashlib.sha256(encoded(result).encode()).hexdigest()
    result['delivery']['chars'] = size(result)
    if kind != 'medications': assert size(result) <= max_chars
    return result


def prepare_materials(plan, inputs, preparation):
    from app.services.material_blocks.registry import BLOCKS, block_ceiling
    from app.services.material_blocks.contracts import resolve_params
    materials = {}
    for declaration in plan['blocks']:
        block = BLOCKS[declaration['block']]
        if block.kind == 'computation':
            # Annotates the items already prepared above; adds no packet of its own.
            preparation.computed_texts.extend(block.executor(list(materials.values())))
            continue
        params = resolve_params(declaration.get('params', {}), inputs, materials)
        materials[declaration['key']] = block.executor(preparation, block, params,
            declaration.get('max_chars', block_ceiling(block, params)))
    return list(materials.values())
