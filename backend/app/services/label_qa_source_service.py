"""Bounded, independently verified label-package sources for text answering."""
import hashlib
import os
import re
import sqlite3

from app.core.database import fetch_all, loads_json
from app.retrieval.linearrag.medical_ner import extract_entities
from app.retrieval.linearrag.drug_normalizer import normalize_query_drug_terms
from app.services import label_library
from app.services.label_package_fallback import (
    ocr_location_limits, ocr_notices, package_query, PRODUCT_CONFIRMATION_NOTICE,
)
from app.services.material_blocks import label_catalog

POLICY = 'label-qa-source/v1'
SOURCE_TYPE = 'label_package'
MAX_DRUGS = 3
MAX_SECTIONS = 2
MAX_CHARS = 6000
PACKAGE_VERSION_LABEL = '说明书数据包版本'
PAIRED_ANSWER_GUIDANCE = (
    'hospital_pairings 列出同药已交付的本院说明书及标题。回答涉及该药时，'
    '分别标明“本院上传版本”和“说明书数据包版本”，分别引用各自原文；'
    '两者不一致时以本院版本为准并说明差异。'
    '同时提示“本院这份说明书尚未确认身份，请到资料库确认”。'
)


def text_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def enabled():
    return os.environ.get('LABEL_LIBRARY_QA_ENABLED', '1').strip().lower() not in {'0', 'false', 'no', 'off'}


def package_state():
    if not enabled():
        return None, {'available': False, 'reason_codes': ['disabled']}
    try:
        package = label_library.load()
        if package is None:
            return None, {'available': False, 'reason_codes': ['package_not_installed']}
        return package, dict(available=True, package_version=package.version,
            sqlite_sha256=package.sqlite_sha256, data_license=package.data_license,
            source=package.source_label, reason_codes=[])
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        reason = 'label_package_hash_mismatch' if str(exc) == 'label_package_hash_mismatch' else 'package_unavailable'
        return None, {'available': False, 'reason_codes': [reason]}


def availability():
    return package_state()[1]


def freeze_source(*, actor_user_id, scope, context):
    state = dict(policy=POLICY, available=False, reason_codes=[])
    if not actor_user_id:
        state['reason_codes'] = ['access_denied']
    elif (scope.get('doc_ids') or
            scope.get('collection_ids') or (context.get('delivery_requirement') or {}).get('target_document_ids') or
            context.get('scope_kind') in {'fixed_document', 'explicit_comparison'}):
        state['reason_codes'] = ['outside_requested_scope']
    else:
        state.update(availability())
    return state


def recognize_names(question, package, *, limit_hits=None):
    vocabulary, spans = package.vocabulary(), []
    for name in sorted(vocabulary, key=lambda name: (-len(name), name)):
        for match in re.finditer(re.escape(name), question, re.I):
            if not any(match.start() < end and match.end() > start for start, end, _ in spans):
                spans.append((match.start(), match.end(), name))
    names = []
    for _, _, name in sorted(spans):
        targets = vocabulary[name]
        names.append(next(iter(targets)) if len(targets) == 1 else name)
    # Only general recognizer hits with their own place in the question count: a hit that overlaps a
    # library name ("和克" inside "…和克拉霉素") or starts with a conjunction is a fragment, not a drug.
    # Position-less alias expansion is not used; trade names are already in the library vocabulary.
    entities = [e for e in extract_entities(question, include_spacy=False)
                if not any(e.start < end and e.end > start for start, end, _ in spans)
                and e.text[:1] not in '和与及或跟同']
    terms = normalize_query_drug_terms(entities)
    for term in terms:
        base = label_catalog.name_form(term)[0]
        # A term inside an already recognized longer name ("甲药" in "甲药片") is the same mention.
        if not any(label_catalog.name_form(name)[0] == base or term in name for name in names):
            names.append(term)
    names = list(dict.fromkeys(names))
    if limit_hits is not None:
        from app.services.runtime_limit_visibility import safe_prefix_hit as prefix_hit
        limit_hits.extend(prefix_hit(key='reference.targets', original=len(names), delivered=min(len(names), MAX_DRUGS),
            maximum=MAX_DRUGS, unit='objects', effect='incomplete', scope=dict(scope='question_targets')))
    return names[:MAX_DRUGS]


def _hospital_sources(conn, delivered_units):
    from app.services.document_identity_extractor import live_sections
    from app.services.document_ocr_quality import unreliable_pages

    ids = list(dict.fromkeys(u.get('doc_id') for u in delivered_units
                            if u.get('doc_id') and u.get('source_type') != SOURCE_TYPE))
    if not ids:
        return {}, {}
    rows = fetch_all(conn, '''SELECT d.*,f.file_sha256,p.ocr_quality_json AS _active_ocr_quality
        FROM kb_documents d
        LEFT JOIN files f ON f.file_id=d.source_file_id
        LEFT JOIN document_parse_runs p ON p.source_document_id=d.doc_id AND p.parse_run_id=d.active_parse_run_id
        WHERE d.doc_id=ANY(%s) AND d.doc_type='drug_label' ''', (ids,))
    confirmed, unconfirmed = {}, {}
    for row in rows:
        if row.get('doc_type') != 'drug_label':
            continue
        delivered = [u for u in delivered_units if u.get('doc_id') == row['doc_id']
                     and u.get('source_type') != SOURCE_TYPE and u.get('text', '').strip()]
        if not delivered:
            continue
        reason = label_catalog.qualifies(row, conn)
        card = row.get('identity_card_json') or row.get('identity_card_draft_json') or {}
        product = card.get('product') or {}
        name = product.get('generic_name')
        if not name:
            continue
        if reason is not None:
            unconfirmed.setdefault(label_catalog.norm(name), []).append(dict(
                drug_name=name, hospital_doc_id=row['doc_id'], reason_code=reason,
                hospital_title=delivered[0].get('doc_title') or row.get('doc_title') or name))
            continue
        hospital = dict(selection=dict(selection_reason='confirmed_delivered_product',
            candidates=[dict(doc_id=row['doc_id'], product=product)]),
            title=delivered[0].get('doc_title') or row.get('doc_title') or name)
        # Only the projection already read in this question can qualify for a
        # supplement. Locate headings on the authorized projection's metadata.
        pages = unreliable_pages(loads_json(row.get('_active_ocr_quality'), None))
        if pages and any((u.get('parse_run_id'), u.get('projection_id')) ==
                         (row['active_parse_run_id'], row['active_retrieval_projection_id']) for u in delivered):
            affected, unattributed = ocr_location_limits(live_sections(conn, row), pages)
            hospital.update(ocr_excluded_sections=affected, ocr_unattributed_pages=unattributed)
        confirmed.setdefault(name, []).append(hospital)
    return confirmed, unconfirmed


def _matching_hospital_products(name, confirmed):
    base, form, _ = label_catalog.name_form(name)
    full_name = label_catalog.norm(name)
    choices = []
    for label_name, candidates in confirmed.items():
        # A confirmed full product name can be more specific than the card's dosage-form field.
        if full_name == label_catalog.norm(label_name):
            choices.extend(candidates)
            continue
        label_base, label_form, _ = label_catalog.name_form(label_name)
        if base == label_base or base == label_catalog.name_family(label_base):
            choices.extend(candidate for candidate in candidates if not form or form == (
                label_catalog.canonical_form(candidate['selection']['candidates'][0]['product'].get('dosage_form'))
                or label_form))
    return choices


def _parts(package, label_id, section):
    value = package.section(label_id, section)
    if isinstance(value, list):
        return [(item['item_no'], '\n'.join(part for part in [item.get('content') or '',
                *label_library._table_rows(item.get('table_json'))] if part.strip())) for item in value]
    return [(None, value)] if isinstance(value, str) and value.strip() else []


def _unit(package, candidate, *, length):
    label_id, section, item_no = (candidate[k] for k in ('label_id', 'section', 'item_no'))
    parts = dict(_parts(package, label_id, section))
    if item_no not in parts or not 0 < length <= min(len(parts[item_no]), MAX_CHARS):
        raise ValueError('label_source_identity_invalid')
    text = parts[item_no][:length]
    # Export item numbers start at 0; readers count from the first item.
    locator = f'【{section}】' + (f' · 第 {item_no + 1} 条' if item_no is not None else '')
    if length < len(parts[item_no]):
        locator += '（节选）'
    metadata = {**candidate, 'package_version': package.version, 'sqlite_sha256': package.sqlite_sha256,
        'text_length': length, 'served_text_hash': text_hash(text),
        'match_label': label_library.LEVEL_LABEL[candidate['match_level']],
        'data_license': package.data_license, 'source': package.source_label}
    title = candidate['title']
    if candidate.get('hospital_pairings'):
        metadata.update(version_label=PACKAGE_VERSION_LABEL, answer_guidance=PAIRED_ANSWER_GUIDANCE)
        title += f'（{PACKAGE_VERSION_LABEL}）'
    if candidate.get('query_approval_number'):
        metadata.update(version_label=PACKAGE_VERSION_LABEL,
            answer_guidance='本节补充文字来自说明书数据包（批准文号一致）。' + candidate['hospital_ocr_notice'])
        title += f'（{PACKAGE_VERSION_LABEL}）'
    identity = f"label:{package.version}:{label_id}#{section}:{item_no}"
    return dict(source_type=SOURCE_TYPE, source_metadata=metadata, source_identity=metadata.copy(),
        doc_id=f'label:{package.version}:{label_id}', doc_title=title, page_no=None,
        chunk_id=identity, source_unit_id=identity, paragraph_id=locator, text=text,
        evidence_text_hash=text_hash(text))


def source_identity(unit):
    return {k: unit[k] for k in ('source_type', 'source_metadata', 'source_identity',
        'doc_id', 'doc_title', 'page_no', 'chunk_id', 'source_unit_id', 'paragraph_id', 'evidence_text_hash')}


def _current_package(snapshot, actor):
    if not actor or not enabled():
        raise ValueError('reading_permission_denied')
    package, state = package_state()
    if not package or any(snapshot.get(k) != state.get(k) for k in
            ('package_version', 'sqlite_sha256', 'data_license', 'source')):
        raise ValueError('label_source_package_changed')
    return package


def _trace(snapshot):
    return dict(source_type=SOURCE_TYPE, candidate_count=0, admitted_count=0,
        delivered_count=0, read_chars=0, reason_codes=list(snapshot.get('reason_codes', [])),
        limits=dict(max_drugs=MAX_DRUGS, max_sections_per_drug=MAX_SECTIONS, max_chars=MAX_CHARS),
        candidates=[], admitted=[], reads=[], hospital_pairings=[])


def read_sources(conn, *, frozen, delivered_units, pair_hospital_versions=True):
    try:
        return _read_sources(conn, frozen=frozen, delivered_units=delivered_units,
                             pair_hospital_versions=pair_hospital_versions)
    except (OSError, ValueError, sqlite3.Error):
        trace = _trace(frozen.get('package_source') or {})
        trace['reason_codes'].append('package_unavailable')
        return [], trace


def _read_sources(conn, *, frozen, delivered_units, pair_hospital_versions=True):
    snapshot = frozen.get('package_source') or {}
    trace = _trace(snapshot)
    if snapshot.get('policy') != POLICY or not snapshot.get('available'):
        return [], trace
    try:
        package = _current_package(snapshot, frozen.get('actor_user_id'))
    except ValueError as exc:
        trace['reason_codes'].append(str(exc))
        return [], trace
    names = recognize_names(frozen['question'], package, limit_hits=trace.setdefault('limit_hits', []))
    trace['recognized_names'] = names
    if not names:
        trace['reason_codes'].append('no_named_drug')
        return [], trace
    sections = label_library.qa_sections(frozen['question'])
    try:
        hospital, unconfirmed = _hospital_sources(conn, delivered_units)
    except Exception:
        # No unverified hospital identity may suppress or authorize an alternative.
        trace['reason_codes'].append('hospital_identity_unavailable')
        return [], trace
    candidates = []
    from app.services.runtime_limit_visibility import safe_prefix_hit as prefix_hit
    for target_index, name in enumerate(names):
        choices = _matching_hospital_products(name, hospital)
        if len(choices) > 1:
            trace['reason_codes'].append('needs_product_confirmation')
            trace.setdefault('product_notices', []).append(f'{name}。{PRODUCT_CONFIRMATION_NOTICE}')
            continue
        local = choices[0] if choices else {}
        notices = ocr_notices(local, sections, document=f"本院说明书《{local['title']}》" if local else '本院说明书')
        if notices:
            trace.setdefault('ocr_notices', []).extend(notices.values())
        query = package_query(local, {'name': name}, sections)
        if not query:
            trace['reason_codes'].append('hospital_confirmed_source_delivered')
            continue
        product, drug_sections, exact = query
        found = package.find(product, drug_sections, **({'exact_approval': True} if exact else {}))
        # A delivered section that only points elsewhere ("请参见【用法用量】") brings that section along.
        if not exact:
            wanted = list(sections)
            for result in found['results'][:MAX_SECTIONS]:
                wanted += [ref for ref in label_library.section_references(result['text']) if ref not in wanted]
            if wanted != sections:
                drug_sections = wanted
                found = package.find(product, drug_sections)
        trace['reason_codes'].extend(found['reason_codes'])
        pairings = []
        if found['selection']:
            chosen = package.conn.execute('SELECT generic_name FROM labels WHERE label_id=?',
                                            (found['selection']['label_id'],)).fetchone()
            if chosen and pair_hospital_versions and not exact:
                pairings = unconfirmed.get(label_catalog.norm(chosen['generic_name']), [])
        results = found['results']
        if sections == list(label_library.QA_DEFAULT_SECTIONS):
            results = sorted(results, key=lambda r: len(r['text']))
        section_limit = MAX_SECTIONS + max(0, len(drug_sections) - len(sections))
        trace['limit_hits'].extend(prefix_hit(key='reference.sections', original=len(results),
            delivered=min(len(results), section_limit), maximum=section_limit, unit='units',
            scope=dict(target_index=target_index)))
        for result in results[:section_limit]:
            for item_no, text in _parts(package, result['locator']['label_id'], result['section']):
                if text.strip():
                    candidates.append(dict(label_id=result['locator']['label_id'], section=result['section'],
                        item_no=item_no, match_level=result['locator']['level'], title=result['title'],
                        query_name=product['name'], selected_sections=drug_sections,
                        **(dict(query_approval_number=product['approval_number'],
                            hospital_ocr_notice=notices[result['section']]) if exact else {}),
                        **({'hospital_pairings': pairings} if pairings else {})))
    # The same text found through two names keeps its strongest match level, never the weaker one.
    rank = {level: n for n, level in enumerate(label_library.LEVEL_LABEL)}
    best = {}
    for c in candidates:
        key = (c['label_id'], c['section'], c['item_no'])
        if key not in best or rank[c['match_level']] < rank[best[key]['match_level']]:
            best[key] = c
    candidates = list(best.values())
    # Share the text budget fairly: one item per named drug in turn, so a long first
    # label cannot leave a second named drug (e.g. an interaction partner) with nothing.
    queues = [[c for c in candidates if c['query_name'] == name] for name in dict.fromkeys(c['query_name'] for c in candidates)]
    candidates = [queue[i] for i in range(max(map(len, queues), default=0)) for queue in queues if i < len(queue)]
    trace['candidates'] = candidates
    trace['candidate_count'] = len(candidates)
    units, remaining = [], MAX_CHARS
    # Each named drug gets an equal share, so one long label cannot use up the whole budget.
    shares = {queue[0]['query_name']: MAX_CHARS // len(queues) for queue in queues if queue}
    for candidate_index, candidate in enumerate(candidates):
        allowance = min(remaining, shares[candidate['query_name']])
        if allowance <= 0:
            if 'text_budget_exhausted' not in trace['reason_codes']:
                trace['reason_codes'].append('text_budget_exhausted')
            trace['limit_hits'].extend(prefix_hit(key='reference.text_chars', original=None, delivered=0,
                maximum=MAX_CHARS, scope=dict(candidate_index=candidate_index)))
            continue
        # Admission binds the current package and locator before opening text.
        package = _current_package(snapshot, frozen.get('actor_user_id'))
        trace['admitted'].append(candidate)
        trace['admitted_count'] += 1
        text = dict(_parts(package, candidate['label_id'], candidate['section']))[candidate['item_no']]
        trace['limit_hits'].extend(prefix_hit(key='reference.text_chars', original=len(text),
            delivered=min(allowance, len(text)), maximum=allowance,
            scope=dict(candidate_index=candidate_index)))
        unit = _unit(package, candidate, length=min(allowance, len(text)))
        units.append(unit)
        for pairing in candidate.get('hospital_pairings', []):
            if pairing not in trace['hospital_pairings']:
                trace['hospital_pairings'].append(pairing)
        remaining -= len(unit['text'])
        shares[candidate['query_name']] -= len(unit['text'])
        trace['reads'].append({'locator': unit['paragraph_id'], 'text_hash': unit['evidence_text_hash'],
                               'read_chars': len(unit['text'])})
    trace.update(delivered_count=len(units), read_chars=MAX_CHARS-remaining)
    return units, trace


def revalidate_source(unit, *, snapshot, actor):
    if snapshot.get('policy') != POLICY or not snapshot.get('available'):
        raise ValueError('label_source_not_frozen')
    package = _current_package(snapshot, actor)
    metadata = unit.get('source_metadata') or {}
    try:
        candidate = {k: metadata[k] for k in ('label_id', 'section', 'item_no', 'match_level', 'title',
                                             'query_name', 'selected_sections')}
        if metadata.get('hospital_pairings'):
            candidate['hospital_pairings'] = metadata['hospital_pairings']
        # Product titles and matching must resolve from this package, not from
        # a stored display title. No PDF identity is fabricated for these rows.
        product = {'name': candidate['query_name']}
        if 'query_approval_number' in metadata:
            candidate.update(query_approval_number=metadata['query_approval_number'],
                             hospital_ocr_notice=metadata['hospital_ocr_notice'])
            product['approval_number'] = candidate['query_approval_number']
        found = package.find(product, candidate['selected_sections'],
                             **({'exact_approval': True} if 'approval_number' in product else {}))
        matching = [r for r in found['results'] if r['locator']['label_id'] == candidate['label_id']
                    and r['section'] == candidate['section']]
        if (not matching or candidate['title'] != matching[0]['title'] or
                candidate['match_level'] != matching[0]['locator']['level']):
            raise ValueError('label_source_identity_invalid')
        expected = _unit(package, candidate, length=metadata['text_length'])
        if any(unit.get(k) != v for k, v in expected.items()):
            raise ValueError('label_source_text_changed')
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError('label_source_identity_invalid') from exc
    return expected


def public_metadata(unit):
    metadata = unit['source_metadata']
    guidance = {k: metadata[k] for k in ('version_label', 'hospital_pairings', 'answer_guidance') if k in metadata}
    return dict(source_type=SOURCE_TYPE, match_label=metadata['match_label'],
        **({'source_metadata': guidance} if guidance else {}),
        package_version=metadata['package_version'], data_license=metadata['data_license'])
