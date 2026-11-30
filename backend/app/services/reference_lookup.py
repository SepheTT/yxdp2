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
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from urllib.parse import parse_qs, urlparse

from app.services.check_items_contract import ItemIdentityError, digest

POLICY = 'exact/v1'
UNBOUND_POLICY = 'source_unbound/v1'
CHANNEL = 'reference_package'
UNAVAILABLE = 'reference_lookup_unavailable'
UNBOUND = 'reference_lookup_unbound'
UNAVAILABLE_NOTICE = '没有取得可作标准的参考原文，未判断'
UNBOUND_NOTICE = '所选记录不能按名称查这个数据包'
UNBOUND_ADVICE = '请在“标准从哪来”中更改这个方面的标准来源。'
GAP_REQUEST_VERSION = 'reference-lookup-gaps/v1'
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
                              if declared['matching_policy'] != UNBOUND_POLICY
                              for tool in adapter(declared['adapter']).required_tools()))


def validate_sections(description, sections):
    unsupported = set(sections) - set(description['sections'])
    if unsupported:
        raise ValueError('不支持的章节：' + '、'.join(sorted(unsupported)))
    if not sections or len(sections) > description.get('max_sections', len(description['sections'])):
        raise ValueError('请选择受支持数量的章节')


def validate_declaration(owner, bindings, sections, selections):
    from app.services.patient_record_snapshots import source_field_projection

    description = declaration_description(owner)
    validate_sections(description, sections)
    parameters = {p['key']: p for p in description['parameters']}
    missing = {key for key, p in parameters.items() if p.get('required') and key not in bindings}
    if invalid := missing | (set(bindings) - parameters.keys()):
        raise ValueError('查找参数缺失或不受支持：' + '、'.join(sorted(invalid)))
    for selection in selections:
        name_field = selection.get('name_field')
        for data_type in selection['data_types']:
            projection = source_field_projection([data_type]) or {}
            inspected = (projection.get('bindings') or {}).get(data_type, {}).values()
            fields = {name_field, *(f['field'] for f in inspected if f['container'] == 'data_json')}
            for source_id in (selection.get('id'), name_field, data_type):
                if source_id:
                    fields.update((owner.bindings_for(source_id) or {}).values())
            if unknown := set(bindings.values()) - fields:
                raise ValueError('所选记录没有声明来源字段：' + '、'.join(sorted(unknown)))


def declaration_description(owner):
    return getattr(owner, 'declaration', owner.describe)()


def public_coverage(lookups):
    """Keep reader-facing coverage separate from the adapter's selection state."""
    result = []
    for entry in lookups:
        visible = {key: deepcopy(entry[key]) for key in ('id', 'adapter', 'sections', 'check_ids') if key in entry}
        visible['identities'] = []
        for identity in entry.get('identities') or []:
            item = {key: deepcopy(identity[key]) for key in ('object_ids', 'state', 'sections_delivered',
                    'sections_missing', 'sections_incomplete', 'reasons', 'notice') if key in identity}
            review = identity.get('review_entry')
            if isinstance(review, dict) and review.get('label') and review.get('href'):
                item['review_entry'] = dict(label=review['label'], href=review['href'])
            if item.get('sections_missing') and not item.get('notice'):
                item['notice'] = '未取得完整章节：' + '、'.join(item['sections_missing']) + '。'
            visible['identities'].append(item)
        result.append(visible)
    return result


def gap_notes(lookups):
    result = {}
    for entry in public_coverage(lookups):
        for identity in entry['identities']:
            if not identity.get('notice') or not (identity.get('sections_missing') or identity.get('state') == 'unavailable'):
                continue
            note = {key: identity[key] for key in ('notice', 'review_entry', 'sections_missing', 'sections_incomplete')
                    if key in identity}
            for oid in identity.get('object_ids') or []:
                for cid in entry.get('check_ids') or []:
                    result.setdefault((oid, cid), []).append(note)
    return result


def manual_review_gap(blocked):
    """A completed lookup can leave a pair for manual review, even without a standard."""
    gaps = blocked.get('gaps') or []
    if blocked['code'] not in (UNAVAILABLE, UNBOUND) or not gaps:
        return None
    for gap in gaps:
        if (gap['code'] not in (UNAVAILABLE, UNBOUND) or not gap.get('lookup_id')
                or gap.get('sections_incomplete')
                or 'reference_lookup_declaration_invalid' in gap.get('reasons', [])):
            return None
    if blocked['code'] == UNBOUND:
        return UNBOUND_NOTICE, UNBOUND_ADVICE
    return UNAVAILABLE_NOTICE, '请核对记录里的名称及对应的参考资料。'


_VIEWER = ContextVar('reference_lookup_viewer', default=None)


@contextmanager
def reference_viewer(conn, *, user_id, is_admin):
    """Let reader projections show restricted originals the current viewer may read now."""
    token = _VIEWER.set(dict(conn=conn, user_id=user_id, is_admin=bool(is_admin), cache={}))
    try:
        yield
    finally:
        _VIEWER.reset(token)


def _viewer_can_read(meta):
    """The same live library check the review entry opens; no viewer means restricted."""
    viewer = _VIEWER.get()
    entry = meta.get('review_entry') if isinstance(meta, dict) else None
    if viewer is None or not isinstance(entry, dict) or not isinstance(entry.get('href'), str):
        return False
    file_ids = parse_qs(urlparse(entry['href']).query).get('file_id') or []
    if len(file_ids) != 1:
        return False
    file_id = file_ids[0]
    if file_id not in viewer['cache']:
        from fastapi import HTTPException
        from app.api.reference_source_access import read_library_file

        try:
            read_library_file(viewer['conn'], file_id=file_id, user_id=viewer['user_id'],
                              is_admin=viewer['is_admin'], reference_source=True)
        except HTTPException:
            viewer['cache'][file_id] = False
        else:
            viewer['cache'][file_id] = True
    return viewer['cache'][file_id]


def reader_item(item):
    """Keep restricted originals behind the source reader's live access check."""
    basis = item.get('basis') or []
    restricted = [(source.get('reference_lookup') or {}).get('provider') == 'hospital'
                  and not _viewer_can_read(source['reference_lookup']) for source in basis]
    if not any(restricted):
        return item
    visible = {key: value for key, value in item.items() if key not in
               ('raw_answer', 'unverified_mentions', 'prior_answers', 'proposed_conclusion')}
    visible['reason'] = '本项使用了受限资料。请打开来源核对依据。'
    visible['recommendation'] = ''
    visible['basis'] = []
    for source, private in zip(basis, restricted):
        if not private:
            visible['basis'].append(source)
            continue
        meta = source['reference_lookup']
        public = {key: source[key] for key in ('role', 'wire_ref') if key in source}
        public['reference_lookup'] = {key: meta[key] for key in ('id', 'adapter', 'section', 'level_text', 'provider') if key in meta}
        entry = meta.get('review_entry')
        if isinstance(entry, dict) and entry.get('label') and entry.get('href'):
            public['reference_lookup']['review_entry'] = dict(label=entry['label'], href=entry['href'])
        public['reference_lookup']['title'] = meta.get('level_text') or '受限资料'
        public['quote'] = ''
        visible['basis'].append(public)
    return visible


def prepare(host, frozen, snapshot, rows_by_id, authority):
    """Return (materials, pair gaps, coverage) for every declared lookup."""
    declarations = frozen['fact_preparation'].get('reference_lookups') or []
    materials, pair_gaps, coverage = [], [], []
    if not declarations:
        return materials, pair_gaps, coverage
    record = host.item_input
    selections = (frozen.get('source_rows') or {}).get('selections') or []
    for declared in declarations:
        authority()
        entry = dict(id=declared['id'], adapter=declared['adapter'], sections=list(declared['sections']),
                     check_ids=list(declared['check_ids']), identities=[])
        coverage.append(entry)
        if declared['matching_policy'] == UNBOUND_POLICY:
            entry['identities'].append(dict(object_ids=list(snapshot['object_ids']), state='unavailable',
                sections_delivered=[], sections_missing=list(declared['sections']), sections_incomplete=[],
                reasons=[UNBOUND], notice=UNBOUND_NOTICE))
            pair_gaps.extend(dict(pair=[oid, cid], code=UNBOUND, lookup_id=declared['id'],
                                  reasons=[UNBOUND], notice=UNBOUND_NOTICE)
                             for oid in snapshot['object_ids'] for cid in declared['check_ids'])
            continue
        owner = None
        invalid = False
        try:
            owner = adapter(declared['adapter'])
            validate_declaration(owner, declared['field_bindings'], declared['sections'], selections)
        except ValueError:
            invalid = True
        try:
            independent = not invalid and getattr(owner, 'lookup_without_package', False)
            entry['package'] = owner.identity() if not invalid and not independent else None
        except (OSError, ValueError) as exc:
            entry['package'] = None
            entry['unavailable'] = str(exc)
        usable = not invalid and (entry['package'] is not None or independent)
        groups = {}
        for obj in snapshot['objects']:
            fields = {}
            for member in obj.get('members') or [obj]:
                row = rows_by_id.get(member.get('row_id'))
                if row is not None:
                    fields = row.get('raw_fields') or {}
                    break
            if not invalid:
                values, missing = owner.normalize(fields, declared['field_bindings'])
            else:
                values, missing = {}, []
            key = digest(dict(values=values, missing=sorted(missing), unresolved=obj['object_id'] if missing else None))
            group = groups.setdefault(key, dict(values=values, missing=missing, object_ids=[]))
            group['object_ids'].append(obj['object_id'])
        for group in groups.values():
            authority()
            identity = dict(object_ids=list(group['object_ids']))
            if invalid:
                found = dict(windows=[], reasons=['reference_lookup_declaration_invalid'],
                             notice='这个检查方面的数据包声明无效，请修改后重跑。')
            elif not usable:
                found = dict(windows=[], reasons=['reference_package_unavailable'])
            elif group['missing']:
                found = dict(windows=[], reasons=['reference_identity_fields_missing'])
            else:
                found = owner.lookup(_Context(host, record, authority), group['values'], declared['sections'])
            if found.get('package'):
                # This pin belongs to the package opened by this lookup, which
                # can differ between groups if the installation is replaced.
                identity['package'] = deepcopy(found['package'])
            delivered = []
            for window in found['windows']:
                ref = window['source_ref']
                sent = record.registry.delivery_windows.get(ref)
                if sent is None or sent['text'] != window['text']:
                    raise ItemIdentityError('reference_lookup_window_missing')
                if not window.get('complete', True):
                    continue
                record.registry.return_window(ref)
                meta = dict(id=declared['id'], adapter=declared['adapter'], section=window['section'],
                            title=window.get('title') or '', level_text=window.get('level_text') or '',
                            provider=window.get('provider') or '')
                if window.get('review_entry'):
                    meta['review_entry'] = deepcopy(window['review_entry'])
                materials.append(dict(kind='reference', text=window['text'],
                    source=dict(deepcopy(sent['source']), start=sent['start'], end=sent['end']),
                    check_ids=list(declared['check_ids']), object_ids=list(group['object_ids']),
                    reference_lookup=meta))
                delivered.append(window['section'])
            missing_sections = [s for s in declared['sections'] if s not in delivered]
            incomplete = [s for s in missing_sections if any(w['section'] == s for w in found['windows'])]
            state = 'found' if delivered else 'unavailable'
            reasons = list(dict.fromkeys(found['reasons']))
            notice = found.get('notice') or ''
            review_entry = found.get('review_entry')
            if missing_sections and not invalid:
                if describe_gap := getattr(owner, 'gap_notice', None):
                    notice = describe_gap(reasons, missing_sections, incomplete)
                elif not notice:
                    notice = owner.reason_text(reasons) or '未取得章节原文：' + '、'.join(missing_sections)
                if review_entry is None and (review := getattr(owner, 'review_entry', None)):
                    review_entry = review(group['values'])
            identity.update(state=state, sections_delivered=delivered, sections_missing=missing_sections,
                            sections_incomplete=incomplete, reasons=reasons, notice=notice or '',
                            review_entry=deepcopy(review_entry))
            entry['identities'].append(identity)
            if state == 'unavailable':
                gap = dict(code=UNAVAILABLE, lookup_id=declared['id'], reasons=reasons,
                           notice=notice or '', review_entry=deepcopy(review_entry))
                if incomplete:
                    gap['sections_incomplete'] = incomplete
                for oid in group['object_ids']:
                    for cid in declared['check_ids'] if invalid else declared['standalone_check_ids']:
                        pair_gaps.append(dict(gap, pair=[oid, cid]))
    return materials, pair_gaps, coverage


class _Context:
    """What an adapter may use: the run's registry, actor and connection."""

    def __init__(self, host, record, authority):
        self.conn = record.conn
        self.run_id = host.run_id
        self.user_id = record.context['user_id']
        self.registry = record.registry
        self.checkpoint = authority
