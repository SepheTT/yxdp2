"""Reference packages as author-declared check standards: generic core.

An author declares, per check aspect, which reference package to look each
object up in, which object fields feed the lookup and which sections to
deliver. This module groups objects by their looked-up identity, asks the
declared adapter for receipted windows and turns them into per-object
``reference`` materials. It knows no package format or business vocabulary:
matching, wording, receipts and review entries belong to the adapter.

Gaps are recorded per identity. A pair whose only standard is the lookup is
blocked without a model call; a pair with another standard still goes to the
model, and the gap is shown beside that item. A missing entry never proves
that the standard says nothing.
"""
from copy import deepcopy

from app.services.check_items_contract import ItemIdentityError, digest

POLICY = 'exact/v1'
CHANNEL = 'reference_package'
UNAVAILABLE = 'reference_lookup_unavailable'
_ADAPTERS = {}


def register(adapter):
    """Adapters are module singletons; tests may register synthetic ones."""
    _ADAPTERS[adapter.key] = adapter
    return adapter


def unregister(key):
    _ADAPTERS.pop(key, None)


def adapter(key):
    _load_builtin()
    try:
        return _ADAPTERS[key]
    except KeyError as exc:
        raise ValueError('reference_lookup_adapter_unknown') from exc


def adapters():
    _load_builtin()
    return dict(_ADAPTERS)


def _load_builtin():
    # Imported lazily: the built-in adapter reaches report validators that
    # import this module's names.
    from app.services import reference_lookup_label  # noqa: F401


def available(conn=None, actor=None):
    """Adapters usable here, with their author-facing description."""
    result = []
    for key, value in sorted(adapters().items()):
        try:
            if value.available(conn, actor):
                result.append(dict(key=key, **value.describe()))
        except (OSError, ValueError):
            continue
    return result


def receipt_current(receipt):
    """Extension point for adapters minting on the generic reference channel."""
    kind, _, rest = receipt.document_id.partition(':')
    if kind != 'refpkg':
        return False
    key = rest.split(':', 1)[0]
    value = _ADAPTERS.get(key)
    return bool(value and value.receipt_current(receipt))


def normalized(fields, bindings, required):
    """Object field values per lookup parameter. Only required parameters can be missing;
    an empty optional field is simply not sent."""
    values, missing = {}, []
    for parameter, field in bindings.items():
        value = fields.get(field)
        if value in (None, '') or isinstance(value, str) and not value.strip():
            if parameter in required:
                missing.append(field)
        else:
            values[parameter] = value.strip() if isinstance(value, str) else value
    return values, missing


def required_tools(declarations):
    """Host tools the declared adapters read through (frozen into the version)."""
    return list(dict.fromkeys(tool for declared in declarations
                              for tool in adapter(declared['adapter']).required_tools()))


def prepare(host, frozen, snapshot, rows_by_id, authority):
    """Return (materials, pair gaps, coverage) for every declared lookup."""
    declarations = frozen['fact_preparation'].get('reference_lookups') or []
    materials, pair_gaps, coverage = [], [], []
    if not declarations:
        return materials, pair_gaps, coverage
    record = host.item_input
    for declared in declarations:
        authority()
        entry = dict(id=declared['id'], adapter=declared['adapter'], sections=list(declared['sections']),
                     check_ids=list(declared['check_ids']), identities=[])
        coverage.append(entry)
        try:
            owner = adapter(declared['adapter'])
        except ValueError:
            owner = None
        try:
            entry['package'] = owner.identity() if owner is not None else None
        except (OSError, ValueError) as exc:
            entry['package'] = None
            entry['unavailable'] = str(exc)
        usable = entry['package'] is not None
        groups = {}
        for obj in snapshot['objects']:
            fields = {}
            for member in obj.get('members') or [obj]:
                row = rows_by_id.get(member.get('row_id'))
                if row is not None:
                    fields = row.get('raw_fields') or {}
                    break
            if owner is not None:
                values, missing = owner.normalize(fields, declared['field_bindings'])
            else:
                values, missing = normalized(fields, declared['field_bindings'], declared['field_bindings'])
            key = digest(dict(values=values, missing=sorted(missing), unresolved=obj['object_id'] if missing else None))
            group = groups.setdefault(key, dict(values=values, missing=missing, object_ids=[]))
            group['object_ids'].append(obj['object_id'])
        for group in groups.values():
            authority()
            identity = dict(object_ids=list(group['object_ids']), values=deepcopy(group['values']))
            if not usable:
                found = dict(windows=[], reasons=['reference_package_unavailable'],
                             notice=None, review_entry=None, selection={})
            elif group['missing']:
                found = dict(windows=[], reasons=['reference_identity_fields_missing'],
                             notice=None, review_entry=None, selection={})
            else:
                found = owner.lookup(_Context(host, record, authority), group['values'], declared['sections'])
            delivered = []
            for window in found['windows']:
                ref = window['source_ref']
                sent = record.registry.delivery_windows.get(ref)
                if sent is None or sent['text'] != window['text']:
                    raise ItemIdentityError('reference_lookup_window_missing')
                record.registry.return_window(ref)
                if not window.get('complete', True):
                    continue
                meta = dict(id=declared['id'], adapter=declared['adapter'], section=window['section'],
                            title=window.get('title') or '', level_text=window.get('level_text') or '',
                            provider=window.get('provider') or '')
                materials.append(dict(kind='reference', text=window['text'],
                    source=dict(deepcopy(sent['source']), start=sent['start'], end=sent['end']),
                    check_ids=list(declared['check_ids']), object_ids=list(group['object_ids']),
                    reference_lookup=meta))
                delivered.append(window['section'])
            incomplete = [w['section'] for w in found['windows'] if not w.get('complete', True)]
            missing_sections = [s for s in declared['sections'] if s not in delivered]
            state = 'found' if delivered else 'unavailable'
            reasons = list(dict.fromkeys(found['reasons']))
            notice = found.get('notice') or (owner.reason_text(reasons) if owner is not None else '')
            identity.update(state=state, sections_delivered=delivered, sections_missing=missing_sections,
                            sections_incomplete=incomplete, reasons=reasons, notice=notice or '',
                            review_entry=deepcopy(found.get('review_entry')),
                            selection=deepcopy(found.get('selection') or {}))
            entry['identities'].append(identity)
            if state == 'unavailable':
                for oid in group['object_ids']:
                    for cid in declared['standalone_check_ids']:
                        pair_gaps.append(dict(pair=[oid, cid], code=UNAVAILABLE, lookup_id=declared['id'],
                                              reasons=reasons, notice=notice or '',
                                              review_entry=deepcopy(found.get('review_entry'))))
    return materials, pair_gaps, coverage


class _Context:
    """What an adapter may use: the run's registry, actor and connection."""

    def __init__(self, host, record, authority):
        self.conn = record.conn
        self.run_id = host.run_id
        self.user_id = record.context['user_id']
        self.registry = record.registry
        self.checkpoint = authority
