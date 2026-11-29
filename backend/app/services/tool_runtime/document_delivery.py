"""Actual transport observation and compaction for bound document windows.

The registry owns original text and sent ranges. This adapter exposes the old
report consumer's metadata until its result contract is migrated in step 3.
"""
from copy import deepcopy
import hashlib
import json

from app.services.material_blocks.run_budget import estimate_tokens
from app.services.material_blocks.supplements import READ_TOOL, SupplementDelivery


def encoded(value):
    return json.dumps(value, ensure_ascii=False)


def nodes(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from nodes(child)


def envelope(item):
    # Label hits carry a display string in `source` (本院说明书/数据包); only a
    # dict is an identity envelope, otherwise the hit itself holds source_ref.
    source = item.get('source')
    return source if isinstance(source, dict) else item


class DocumentDelivery:
    def __init__(self, registry, budget, steps):
        from app.services.exclusion_mention_evidence import SearchMentionEvidence
        self.registry, self.loop_budget, self.steps = registry, budget, steps
        self.search_mentions = SearchMentionEvidence(registry.run_id)
        self.skill_defined_scope = True
        self.expected, self.facts = {}, {}
        self.expected_complete = False
        self.ledger_mode = 'medication_entries'
        self.medications, self.computed_texts = [], []
        self.pending, self.sent_hashes = {}, set()
        self.navigation_sent = set()
        self.limit_windows, self.sent_unit_ranges = {}, {}
        self.supplements = SupplementDelivery({})

    def observe_window_limit(self, item, window, ref, start, end, *, record_new=True):
        """A returned tail is not progress until the transport sends it.

        Merge only host-verified ranges of the same document/parse/projection/
        chunk. A completed window says nothing about the rest of the task.
        """
        source=window['source']
        key=tuple(source.get(k) for k in ('document_id','parse_run_id','projection_id','chunk_id'))
        if not key[0] or not key[-1]:
            key=('source_ref',ref)
        ranges=self.sent_unit_ranges.setdefault(key,[])
        ranges.append((start,end))
        target_end=window['end']
        if item.get('truncated') is True and window['start']==0 and type(item.get('original_chars')) is int:
            target_end=max(target_end,item['original_chars'])
        identity=(key,window['start'],target_end)
        if record_new and end<target_end and identity not in self.limit_windows:
            from app.services.runtime_limit_visibility import safe_hit as hit
            entry=hit('read_window_cap',phase='read',limit_key='document.actual_delivery_chars',
                used=end-start,unit='chars',measurement='actual',source='unknown',effect='unknown',
                unfinished=[])
            self.limit_windows[identity]=entry
            if self.loop_budget is not None:
                self.loop_budget.add_limit_hit(entry)
            else:
                self.steps.append(dict(step='runtime_limit_hit',limit_hits=[entry]))
        for (scope,begin,finish),entry in self.limit_windows.items():
            if scope!=key:
                continue
            cursor,missing=begin,[]
            for a,b in sorted(ranges):
                if b<=cursor or a>=finish:
                    continue
                if a>cursor:
                    missing.append((cursor,min(a,finish)))
                cursor=max(cursor,min(b,finish))
            if cursor<finish:
                missing.append((cursor,finish))
            locator=(dict(zip(('document_id','parse_run_id','projection_id','chunk_id'),key))
                if len(key)==4 else dict(source_ref=key[1]))
            entry['unfinished']=[dict(kind='unread',known=True,scope_ref=locator,
                range=dict(start=a,end=b),remaining=b-a) for a,b in missing]
            entry['effect']='unknown' if missing else 'continued'

    @property
    def ranges(self):
        return {**{ref:[tuple(r) for r in w['sent_ranges']]
                   for ref,w in self.registry.delivery_windows.items() if w['actually_sent']},
                **self.supplements.ranges}

    def allows(self, ref, start, end):
        return self.registry.window_allows(ref, start, end)

    @property
    def kb_content(self):
        return {ref:self.registry.resolve_window(ref, start=w['sent_ranges'][0][0],
                    end=w['sent_ranges'][0][1])[0]['excerpt']
                for ref,w in self.registry.delivery_windows.items()
                if w['actually_sent'] and w['source'].get('source_role') == 'reference'}

    @property
    def kb_section_content(self):
        return {}

    @property
    def supplement_receipts(self):
        return {ref: w['source'] for ref, w in self.registry.delivery_windows.items()
                if w['source'].get('source_kind') == 'supplement' and w['actually_sent']}

    def sources(self):
        return [self.registry.resolve_window(ref, start=a, end=b)[0]
                for ref,w in self.registry.delivery_windows.items()
                if w['source'].get('source_role') == 'object'
                for a,b in w['sent_ranges']]

    @staticmethod
    def digest(payload):
        return hashlib.sha256(encoded(payload).encode()).hexdigest()

    def prepared(self, payload):
        from app.services.patient_record_slim_tools import full_source
        for item in nodes(payload):
            source = item.get('source')
            text = item.get('text')
            if not isinstance(source, dict) or not isinstance(text, str) or not text:
                continue
            source = full_source(payload, source)
            if source.get('source_ref', '').startswith('sup_') or not source.get('citation_eligible'):
                continue
            role = 'reference' if source.get('role') == 'reference' else 'object'
            ref = source['source_ref']
            if ref not in self.registry.delivery_windows:
                self.registry.prepare_window(ref, start=source['start'], end=source['start']+len(text),
                    text=text, source=dict(source, source_role=role, source_kind='record'))

    def returned(self, name, payload, args=None, *, cache_response=True):
        self.search_mentions.returned(name, payload, args)
        self.prepared(payload)
        citation_windows = []
        seen = set()
        for item in nodes(payload):
            source = envelope(item)
            ref = source.get('source_ref')
            if ref in self.registry.delivery_windows:
                self.registry.return_window(ref)
                if ref not in seen:
                    seen.add(ref)
                    citation_windows.append(ref)
        digest = self.digest(payload)
        if cache_response:
            self.pending[digest] = (name, deepcopy(payload))
        self.steps.append(dict(step='document_delivery_returned', tool=name,
            payload_hash=digest, citation_windows=citation_windows))

    def input_sent(self, messages):
        for message in messages:
            if message.get('role') not in ('user','tool'):
                continue
            try:
                payload = json.loads(message.get('content') or '')
            except (ValueError, TypeError):
                continue
            if isinstance(payload, dict) and payload.get('tool') == 'read_uploaded_file' and message['role'] != 'tool':
                continue
            digest = self.digest(payload)
            # Reduced transport results may differ from dispatch. Authorization
            # is checked against each frozen original, never a hash of a preview.
            if digest in self.sent_hashes:
                continue
            supplement_ranges = []
            if isinstance(payload, dict):
                if payload.get('tool') == READ_TOOL and message['role'] == 'tool' and payload.get('ok') is True:
                    supplement_ranges.extend(self.supplements.sent(payload))
                for packet in payload.get('prepared_materials', []):
                    if packet.get('attachment'):
                        supplement_ranges.extend(self.supplements.sent(packet))
            if supplement_ranges:
                for observed_range in supplement_ranges:
                    ref, start, end = (observed_range[k] for k in ('source_ref', 'start', 'end'))
                    source = self.supplements.receipts[ref]
                    self.registry.prepare_window(ref, start=source['start'], end=source['end'],
                        text=source['excerpt'], source=dict(source, source_kind='supplement',
                            source_role='reference' if source['role'] == 'reference' else 'object'))
                    self.registry.return_window(ref)
                    self.registry.send_window(ref, start, source['excerpt'][start-source['start']:end-source['start']])
                self.steps.append(dict(step='material_supplement_delivery', payload_hash=digest,
                    supplement_ranges=supplement_ranges))
            observed = []
            for item in nodes(payload):
                if item.get('previously_delivered_original'):
                    continue
                source = envelope(item)
                from app.services.table_submission_codec import original_ref
                ref = original_ref(self.registry, source.get('source_ref'))
                w = self.registry.delivery_windows.get(ref)
                text = item.get('text', item.get('content', item.get('excerpt')))
                if not w or w['source'].get('source_kind') == 'supplement' or not isinstance(text, str):
                    continue
                if w['source'].get('channel') == 'read_uploaded_file' and (
                        message['role'] != 'tool' or not isinstance(payload, dict)
                        or payload.get('tool') != 'read_uploaded_file' or payload.get('ok') is not True):
                    continue
                start = source.get('start', item.get('delivered_start', w['start']))
                if type(start) is not int or not w['start'] <= start < w['end']:
                    continue
                original = w['text'][start-w['start']:]
                # The generic finalizer may append a truncation notice to a
                # prefix. Only the exact original prefix grants a range; the
                # generated notice and any changed/reordered tail grant none.
                matched = 0
                for actual, expected in zip(text,original):
                    if actual != expected:
                        break
                    matched += 1
                text = text[:matched]
                if self.registry.send_window(ref, start, text):
                    explicit=any(e.get('code')=='read_window_cap' and any(
                        (scope.get('scope_ref') or {}).get('source_ref')==ref for scope in e.get('unfinished') or [])
                        for e in payload.get('limit_hits') or []) if isinstance(payload,dict) else False
                    self.observe_window_limit(item,w,ref,start,start+len(text),record_new=not explicit)
                    observed.append(dict(source_ref=ref, start=start, end=start+len(text),
                        text_hash=hashlib.sha256(text.encode()).hexdigest()))
            pending = self.pending.get(digest)
            if pending:
                search_receipt = self.search_mentions.sent(payload)
                if search_receipt:
                    self.steps.append(dict(step='search_mention_delivery', **search_receipt))
                name, original = pending
                if name == 'patient_record_medication_list':
                    self.medications.append(deepcopy(original))
                    self.navigation_sent.update(i['entry_id'] for i in original.get('items', []) if i.get('entry_id'))
                for item in nodes(original):
                    if item.get('fact_id') and item.get('record_refs'):
                        self.facts[item['fact_id']] = {k:item[k] for k in ('fact_id','dimension','record_refs')}
                if original.get('status') == 'computed':
                    self.computed_texts.append(original['text'])
            if observed or pending or supplement_ranges:
                self.sent_hashes.add(digest)
                self.steps.append(dict(step='document_delivery_actual_send', payload_hash=digest,
                    windows=observed, navigation_entry_ids=sorted(self.navigation_sent)))

    def compact_history(self, messages, tools, kwargs, force=False):
        before = estimate_tokens(self.loop_budget.payload(messages, tools, kwargs))
        if not force and before < self.loop_budget.max_input * .65:
            return
        def compact(value):
            if isinstance(value, list):
                return [compact(v) for v in value]
            if not isinstance(value, dict):
                return value
            result = {k:compact(v) for k,v in value.items()}
            source = value.get('source', value)
            ref = source.get('source_ref') if isinstance(source, dict) else None
            w = self.registry.delivery_windows.get(ref)
            text = value.get('text', value.get('content', value.get('excerpt')))
            if w and isinstance(text, str) and len(text) > 400:
                start = source.get('start', value.get('delivered_start', w['start']))
                end = start+len(text)
                if self.registry.window_allows(ref,start,end) and text == w['text'][start-w['start']:end-w['start']]:
                    for key in ('text','content','excerpt','quote_text','snippet','parent_context'):
                        result.pop(key, None)
                    if isinstance(result.get('source'), dict):
                        result['source'].pop('excerpt', None)
                    result['previously_delivered_original'] = dict(source_ref=ref, start=start, end=end,
                        text_hash=hashlib.sha256(text.encode()).hexdigest(),
                        notice='此前已实际交付；宿主保留完整原文，此处仅为回执。')
            return result
        count = 0
        for message in messages:
            if message.get('role') not in ('user','tool'):
                continue
            try:
                payload = json.loads(message.get('content') or '')
            except (ValueError, TypeError):
                continue
            if self.digest(payload) not in self.sent_hashes:
                continue
            reduced = compact(payload)
            if reduced != payload:
                message['content'] = encoded(reduced)
                self.sent_hashes.add(self.digest(reduced))
                count += 1
        if count:
            self.steps.append(dict(step='document_context_compaction', messages=count,
                input_tokens_before=before,
                input_tokens_after=estimate_tokens(self.loop_budget.payload(messages,tools,kwargs)),
                evidence_policy='actually_sent_only; host_full_windows_retained'))
