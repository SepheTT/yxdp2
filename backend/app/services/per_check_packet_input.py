"""Source-bound table/medication input, without topic or medical heuristics."""
from copy import deepcopy
from types import SimpleNamespace

from app.services.check_items_contract import digest, ItemIdentityError
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB


def staged_registry(run_id, windows):
    """A new package starts with zero sent bytes, even after scope transport."""
    registry = HostReceiptRegistry(request_id=run_id, scope=SCOPE_SKILL_KB, run_id=run_id)
    registry.windowed_delivery = True
    for w in windows:
        source = deepcopy(w['source'])
        if source.get('source_role') == 'reference' and source.get('source_kind') not in ('record','supplement'):
            from app.services.knowledge_source_projection_service import SourceReceipt
            keys = set(SourceReceipt(source_ref='x',registry_id='x',document_id='x',document_name='x',
                locator_kind='chunk',usage='citation',runtime_owner='tool_runtime',chunk_id='x').to_public())
            keys |= {'retrieval_tier','lifecycle_identity','lifecycle_hash','delivery_window'}
            registry.restore_public({**{k:source[k] for k in keys if k in source},'source_kind':'kb'})
        registry.prepare_window(w['source_ref'], start=w['start'], end=w['end'], text=w['text'], source=source)
        registry.return_window(w['source_ref'])
    return registry


def subset(snapshot, obj, check):
    frozen = deepcopy(snapshot)
    frozen.update(object_ids=[obj['object_id']], objects=[deepcopy(obj)],
                  check_ids=[check['check_id']], checks=[deepcopy(check)])
    frozen.pop('snapshot_hash')
    frozen['snapshot_hash'] = digest(frozen)
    return frozen


class PacketInput:
    def __init__(self, accumulator, table_message=None):
        self.accumulator = accumulator
        self.host = accumulator.item_input
        self.snapshot = accumulator.item_snapshot
        self.run_id = accumulator.run_id
        self.table = self.snapshot['object_collection'] == 'table_objects'
        self.table_originals = []
        self.record_context = None
        if self.table:
            import json
            self.table_originals = json.loads(table_message['content'])['table_originals']

    def read(self, obj, check, authority):
        selectors = list(check.get('focus_fields') or []) + list(check['input_scope'].get('fields') or [])
        originals, fields, gaps = [], [], []
        if self.table:
            if check['input_scope']['complete_object']:
                originals = deepcopy(self.table_originals)
            else:
                # The current table owner grants whole frozen rows, not a
                # column excerpt. Do not widen a field-only declaration.
                gaps.append('packet_field_original_unavailable')
            raw = getattr(self.host, 'frozen_object', {})
            for selector in selectors:
                key = selector['field_key']
                if selector['scope'] not in ('object','related_objects'):
                    gaps.append('packet_field_unavailable'); continue
                values = [r['fields'][key] for r in raw.get('rows',[]) if key in r.get('fields',{})]
                if not values:
                    gaps.append('packet_field_unavailable')
                fields.append(dict(selector=selector, values=deepcopy(values)))
            gaps.extend(self.host.input_gaps)
        else:
            from app.services.per_object_scope_service import original_rows
            expected = self.host.delivery.expected
            target = expected[obj['object_id']]
            selected = dict(target)
            requested = [s for selector in selectors if selector['scope']=='object'
                         for s in target.get('field_sources',{}).get(selector['field_key'],[])]
            if not check['input_scope']['complete_object']:
                selected['sources'] = requested
            primary = dict(self.snapshot,object_ids=[obj['object_id']],objects=[dict(obj,sources=deepcopy(selected['sources']))])
            rows, failures = (original_rows(self.host, primary, authority) if selected['sources']
                              else ([],{obj['object_id']:'packet_field_original_unavailable'}))
            if failures:
                gaps.append('packet_object_original_incomplete')
            originals.extend(r for group in rows for r in group['rows'])
            if any(r.get('table_header_available') is False for group in rows for r in group['rows']):
                gaps.append('packet_table_header_unavailable')
            groups = set(target.get('groups') or [])
            for selector in selectors:
                if selector.get('record_source'):
                    continue  # Prepared once, after the unchanged reference stage.
                key, scope = selector['field_key'], selector['scope']
                entries = ([target] if scope=='object' else
                    [e for oid,e in expected.items() if oid!=obj['object_id'] and groups.intersection(e.get('groups') or [])]
                    if scope=='related_objects' else [])
                values = []
                for entry in entries:
                    sources = entry.get('field_sources',{}).get(key,[])
                    if not sources:
                        continue
                    field_obj = dict(object_id=entry['entry_id'],sources=deepcopy(sources))
                    read_snapshot = dict(self.snapshot,object_ids=[entry['entry_id']],objects=[field_obj])
                    part, missing = original_rows(self.host, read_snapshot, authority)
                    if missing:
                        continue
                    field_rows = [r for group in part for r in group['rows']]
                    originals.extend(field_rows)
                    values.append(dict(object_id=entry['entry_id'],value=deepcopy(entry.get(key)),
                        originals=[r['text'] for r in field_rows if not r.get('header')]))
                if not values:
                    gaps.append('packet_field_unavailable')
                fields.append(dict(selector=selector,values=values))
        originals = list({digest(r):r for r in originals}.values())
        refs = {r['source']['source_ref'] for r in originals}
        windows = [deepcopy(w) for ref,w in self.host.registry.delivery_windows.items() if ref in refs]
        if refs - {w['source_ref'] for w in windows}:
            raise ItemIdentityError('packet_input_window_missing')
        registry = staged_registry(self.run_id,windows)
        return dict(originals=originals,fields=fields,gaps=list(dict.fromkeys(gaps)),windows=registry.export_delivery_windows())

    def prepare_context_fields(self, resource, authority):
        if self.table or not any(s.get('record_source') for s in resource['check']['input_scope'].get('fields') or []):
            return []
        if self.record_context is None:
            from app.services.per_check_packet_record_context import RecordContext
            self.record_context = RecordContext(self.host)
        return self.record_context.query_fields(resource, authority)

    def append_context(self, resource, budget, kwargs, authority):
        if self.table or not any(s.get('record_source') for s in resource['check']['input_scope'].get('fields') or []):
            return resource
        if self.record_context is None:
            from app.services.per_check_packet_record_context import RecordContext
            self.record_context = RecordContext(self.host)
        return self.record_context.append(resource, budget, kwargs, authority)
