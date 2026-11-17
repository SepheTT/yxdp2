"""Declared context windows from the existing bound-record owner, never facts.

Document types are ordered author preferences. Multiple matching documents,
or non-unique associated documents, are gaps rather than inferred links.
The cache is local to one bound parent execution, not shared across patients.
"""
from copy import deepcopy

from app.services.check_items_contract import digest, ItemIdentityError
from app.services.per_check_packet_input import staged_registry

MAX_DOCUMENT_CHARS = 48000


class RecordContext:
    def __init__(self, host):
        self.host = host
        self.fields = {}
        self.documents = {}

    def physical_unit_ids(self, item, doc):
        """Resolve the bound reader's native wrap receipt to physical units."""
        src = item['source']
        spans = src.get('physical_spans')
        if not spans:
            return {src.get('unit_id')}
        from app.services.patient_record_qa_evidence import valid_subset
        window = self.host.registry.delivery_windows.get(src.get('source_ref'))
        record = window['source'] if window else None
        if (not window or not window.get('returned')
                or window.get('source_ref') != src.get('source_ref')
                or self.host.registry.run_id != self.host.context.get('general_run_id')
                or src.get('representation') != 'sourceqa_fragment' or not isinstance(spans, list)
                or record and any(record.get(k) != self.host.context[k]
                    for k in ('encounter_id', 'version_id', 'parse_run_id', 'general_run_id')
                    if self.host.context.get(k) is not None)
                or not record or not valid_subset(record, dict(src, excerpt=item.get('text') or ''),
                    qa_run_id=record.get('qa_run_id'), user_id=self.host.context.get('user_id'),
                    general_run_id=self.host.context.get('general_run_id'))):
            raise ItemIdentityError('packet_context_document_identity_invalid')
        units, end = set(), 0
        for span in spans:
            values = [span.get(k) for k in ('start', 'end', 'chunk_start', 'chunk_end')]
            if (any(type(v) is not int for v in values) or values[0] < 0 or values[1] <= values[0]
                    or values[2] != end or values[3]-values[2] != values[1]-values[0]
                    or span.get('representation') != 'full_text' or span.get('unit_id') not in doc['unit_ids']):
                raise ItemIdentityError('packet_context_document_identity_invalid')
            end = values[3]
            if values[2] < src['end'] and values[3] > src['start']:
                units.add(span['unit_id'])
        if not units or end < src['end']:
            raise ItemIdentityError('packet_context_document_identity_invalid')
        return units

    def document(self, doc, authority):
        key = doc['document_id']
        if key in self.documents:
            return self.documents[key]
        authority()
        items, seen, chars = [], set(), 0
        args = dict(source_kind='record', record_document_id=key, max_chars=12000)
        gap = None
        while True:
            authority()
            payload = self.host.dispatch('read_skill_kb_section', args).payload
            self.host.returned('read_skill_kb_section', payload, args)
            if not payload.get('ok'):
                gap = 'packet_context_read_failed';break
            for item in payload.get('items', []):
                src = item['source']
                # Dispatch revalidates encounter/version/parse. Also constrain
                # every returned unit to the selected authoritative section.
                if (not self.physical_unit_ids(item, doc) <= set(doc['unit_ids'])
                        or src.get('record_document_id') != key):
                    raise ItemIdentityError('packet_context_document_identity_invalid')
                if any(src.get(k) is not None and self.host.context.get(k) is not None
                       and src[k] != self.host.context[k] for k in ('encounter_id','version_id','parse_run_id','general_run_id')):
                    raise ItemIdentityError('packet_context_record_identity_invalid')
                quality = src.get('quality')
                grade = quality.get('page_grade') if isinstance(quality, dict) else quality
                if (src.get('citation_eligible') is False or item.get('structure_defect')
                        or grade in ('poor','low','unreliable','较差','不可靠','不可用')):
                    gap = 'packet_context_original_unreliable'
                text = item.get('text') or ''
                chars += len(text)
                if chars > MAX_DOCUMENT_CHARS and not getattr(self.host, 'source_rows', False):
                    gap = 'packet_context_read_limit';break
                items.append(deepcopy(item))
            continuation = payload.get('continuation')
            if (chars > MAX_DOCUMENT_CHARS and not getattr(self.host, 'source_rows', False)) or not continuation:
                if not continuation and payload.get('complete') is False:
                    gap = gap or 'packet_context_original_incomplete'
                break
            if continuation in seen:
                gap = 'packet_context_original_incomplete';break
            seen.add(continuation)
            args = dict(source_kind='record', continuation=continuation, max_chars=12000)
        self.documents[key] = (items, gap)
        return items, gap

    def prepare(self, selector, authority, *, full_scope=False):
        authority()  # Even cache hits recheck the parent/ACL/cancel boundary.
        key = digest(dict(selector=selector, full_scope=True)) if full_scope else digest(selector)
        if key in self.fields:
            return deepcopy(self.fields[key])
        from app.services.tool_runtime.bound_record_reader import BoundRecordReader
        docs = BoundRecordReader.sections(self.host.context)
        spec = selector['record_source']
        result = dict(originals=[], gap=None, document_type=None)
        if full_scope:
            # v2 completeness is directory + every declared document, never
            # keyword hits. Legacy v1 selection remains below unchanged.
            complete = (self.host.context.get('directory') or {}).get('document_structure', {}).get('status') == 'complete'
            candidates = docs if spec.get('mode') == 'entire_input' else [d for d in docs if d.get('document_type') in spec['document_types']]
            gaps = [] if complete else ['packet_context_directory_incomplete']
            expected_units, obtained_units = set(), set()
            for doc in candidates:
                expected_units.update(doc['unit_ids'])
                items, gap = self.document(doc, authority)
                if gap:
                    gaps.append(gap)
                for item in items:
                    obtained_units.update(self.physical_unit_ids(item, doc))
                    result['originals'].append(dict(text=item['text'], source=deepcopy(item['source']), context_field=selector['field_key']))
            if expected_units != obtained_units:
                gaps.append('packet_context_original_incomplete')
            result.update(document_type=deepcopy(spec.get('document_types') or []), gap=gaps[0] if gaps else None,
                coverage=dict(candidate_documents=len(candidates), read_documents=len(candidates),
                    expected_units=len(expected_units), read_units=len(obtained_units),
                    matched_originals=len(result['originals']), complete=not gaps))
            self.fields[key] = deepcopy(result)
            return result
        if spec.get('mode') == 'all_hits':
            # A1 full-hit read: all matching documents, complete units and tails.
            # Selection is a locator hint; include the whole matched document so
            # negatives, temporal context and counterevidence are not cropped.
            candidates = [d for d in docs if d.get('document_type') in spec['document_types']]
            gaps = []
            for doc in candidates:
                items, gap = self.document(doc, authority)
                if gap:
                    gaps.append(gap)
                if any(term in item['text'] for item in items for term in spec['keywords']):
                    result['originals'].extend(dict(text=i['text'], source=deepcopy(i['source']),
                        context_field=selector['field_key']) for i in items)
            result.update(document_type=deepcopy(spec['document_types']),
                gap=gaps[0] if gaps else None if result['originals'] else 'packet_context_field_missing',
                coverage=dict(candidate_documents=len(candidates), read_documents=len(candidates),
                    matched_originals=len(result['originals']), complete=not gaps))
            self.fields[key] = deepcopy(result)
            return result
        if not docs:
            result['gap'] = ('packet_context_directory_incomplete' if
                (self.host.context.get('directory') or {}).get('document_structure', {}).get('status') != 'complete'
                else 'packet_context_document_missing')
        associated = [d for d in docs if d.get('document_type') in spec.get('association_document_types', [])]
        if not result['gap'] and spec.get('association_document_types') and len(associated) != 1:
            result['gap'] = 'packet_context_association_ambiguous' if associated else 'packet_context_association_missing'
        if not result['gap'] and spec.get('association_keywords'):
            # A document boundary alone does not establish one associated event.
            # The author declares literal anchors; repeated or absent anchors
            # are gaps, never an invitation to infer an event from fact counts.
            items, gap = self.document(associated[0], authority)
            counts = [sum(i['text'].count(term) for i in items) for term in spec['association_keywords']]
            result['gap'] = gap or ('packet_context_association_ambiguous' if any(n > 1 for n in counts)
                else 'packet_context_association_missing' if not any(counts) else None)
        if not result['gap']:
            result['gap'] = 'packet_context_document_missing'
            for kind in spec['document_types']:
                candidates = [d for d in docs if d.get('document_type') == kind]
                if not candidates:
                    continue
                if len(candidates) > 12:
                    result['gap'] = 'packet_context_read_limit';break
                matched = []
                for doc in candidates:
                    items, gap = self.document(doc, authority)
                    if gap:
                        result['gap'] = gap;break
                    indices = [n for n,i in enumerate(items) if any(w in i['text'] for w in spec['keywords'])]
                    if indices:
                        matched.append((items, indices))
                if gap:
                    break
                if len(matched) > 1:
                    result['gap'] = 'packet_context_document_ambiguous';break
                if not matched:
                    result['gap'] = 'packet_context_field_missing';continue
                items, matches = matched[0]
                # Literal labels select the stored unit plus immediate adjacent
                # units (labels and values are often separate physical blocks).
                indices = sorted({j for n in matches for j in (n-1,n,n+1) if 0 <= j < len(items)})
                result.update(gap=None, document_type=kind,
                    originals=[dict(text=items[n]['text'], source={k:deepcopy(v) for k,v in items[n]['source'].items()
                        if k in ('source_ref','start','end')},context_field=selector['field_key']) for n in indices])
                break
        self.fields[key] = deepcopy(result)
        return result

    def query_fields(self, resource, authority):
        """Prepare once before retrieval; only successful declared originals enter it.

        These transient values do not grant citation or double the model input.
        append still fits and stages the same cached originals after references.
        """
        fields, metadata = [], []
        for selector in resource['check']['input_scope'].get('fields') or []:
            if not selector.get('record_source'):
                continue
            fresh = digest(selector) not in self.fields
            result = self.prepare(selector, authority)
            metadata.append(dict(field_key=selector['field_key'], logical_preparations=int(fresh)))
            if result['gap'] is None and result['originals']:
                fields.append(dict(selector=deepcopy(selector), values=[dict(
                    originals=[r['text'] for r in result['originals']])]))
        resource['input']['context_preparations'] = metadata
        return fields

    def append(self, resource, budget, kwargs, authority):
        from app.services.per_check_packet_service import messages, submission_tool
        from app.services.material_blocks.run_budget import estimate_tokens
        data = resource['input']
        windows = {w['source_ref']:deepcopy(w) for w in data['windows']['windows']}
        metadata = []
        # Use the same existing reservation as reference preparation. Do not
        # change budget limits or let context evict already prepared references.
        ceiling = max(0, budget.max_input - 1024)
        def size():
            return estimate_tokens(budget.payload(messages(resource), [submission_tool(resource)], kwargs))
        for selector in resource['check']['input_scope'].get('fields') or []:
            if not selector.get('record_source'):
                continue
            prior = next((m for m in data.get('context_preparations', [])
                if m['field_key'] == selector['field_key']), None)
            fresh = prior['logical_preparations'] if prior else digest(selector) not in self.fields
            result = self.prepare(selector, authority)
            meta = dict(field_key=selector['field_key'], document_type=result['document_type'],
                gap=result['gap'], logical_preparations=int(fresh), source_refs=[], delivered_chars=0)
            metadata.append(meta)
            data['record_context'] = metadata
            for original in result['originals']:
                row = deepcopy(original)
                # Avoid duplicate physical spans selected by two declared fields.
                existing = next((r for r in data['originals'] if r['source'] == row['source'] and r['text'] == row['text']), None)
                if existing is not None:
                    meta['source_refs'].append(row['source']['source_ref'])
                    meta['delivered_chars'] += len(existing['text'])
                    continue
                text = row['text'];data['originals'].append(row)
                ref = row['source']['source_ref']
                meta['source_refs'].append(ref)
                previous_chars = meta['delivered_chars']
                previous_gap = meta['gap']
                # The metadata and explicit crop gap are part of the real
                # request too, so include them while fitting the original.
                meta['gap'] = 'packet_context_input_cap'
                lo, hi = 0, len(text)
                while lo < hi:
                    mid = (lo+hi+1)//2
                    row['text'] = text[:mid];row['source']['end'] = row['source']['start']+mid
                    meta['delivered_chars'] = previous_chars+mid
                    if size() <= ceiling:lo = mid
                    else:hi = mid-1
                if lo:
                    row['text'] = text[:lo];row['source']['end'] = row['source']['start']+lo
                    windows[ref] = deepcopy(self.host.registry.delivery_windows[ref])
                    meta['delivered_chars'] = previous_chars+lo
                else:
                    data['originals'].pop()
                    meta['source_refs'].pop();meta['delivered_chars'] = previous_chars
                if lo < len(text):
                    meta['gap'] = 'packet_context_input_cap';break
                meta['gap'] = previous_gap
            meta['source_refs'] = list(dict.fromkeys(meta['source_refs']))
            if meta['gap']:
                data['gaps'].append(meta['gap'])
        data['gaps'] = list(dict.fromkeys(data['gaps']))
        data.pop('context_preparations', None)
        data['windows'] = staged_registry(self.host.context.get('general_run_id') or self.host.registry.run_id,
            list(windows.values())).export_delivery_windows()
        resource['packet_hash'] = digest({k:v for k,v in resource.items() if k != 'packet_hash'})
        return resource
