"""Deterministic PDF source rows, independent of facts/generations and models.

Stage 1 API: load_material (authorized, live version) -> enumerate_source_rows.
The run-context owner must revalidate permissions before loading or replaying.
Locators here are navigation, never registered citation receipts.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path

from app.services.patient_record_pdf_table_headers import bind_headers, row_fields
from app.services.patient_record_table_rows import digest, document_tables, physical_rows

ADAPTER_VERSION = 'pdf_source_rows/v1'
SOURCE_TYPE = 'PDF_TABLE_ROW'


def supported(declaration):
    """The same explicit opt-in for launch, bind, preview and execution."""
    # Prerequisite checks probe older scopes that have no source selection.
    if declaration is None or (isinstance(declaration, dict)
            and declaration.get('selections', []) == []):
        return False
    from app.services.packet_fact_preparation import SourceRows
    spec = SourceRows.model_validate(declaration).model_dump()
    from app.services.patient_record_pdf_text_entries import declared_document_types
    return bool(declared_document_types(spec) or spec.get('pdf_tables')
        and any(SOURCE_TYPE in s['data_types'] for s in spec['selections']))


def enumerate_declared_source_rows(material, declaration, *, expected_identity=None):
    from app.services.packet_fact_preparation import SourceRows, selected_fields
    spec = SourceRows.model_validate(declaration).model_dump()
    if not supported(spec):
        raise ValueError('pdf_table_mapping_required')
    from app.services.patient_record_pdf_text_entries import text_selection, enumerate_entries
    if text_selection(spec) is not None:
        result = enumerate_entries(material, spec)
        if spec.get('pdf_tables'):
            table_selections = [s for s in spec['selections'] if SOURCE_TYPE in s['data_types']]
            if table_selections:
                tables = enumerate_declared_source_rows(material,
                    dict(selections=table_selections,pdf_tables=spec['pdf_tables']))
                result['objects'].update(tables['objects'])
            else:
                tables = enumerate_source_rows(material, spec['pdf_tables'])
                for decision in tables['decisions']:
                    decision.update(status='excluded',reason='source_type_not_selected')
                tables['counts'][SOURCE_TYPE] = dict(total=len(tables['decisions']),included=0,
                    unknown=0,excluded=len(tables['decisions']))
            result['all_rows'].extend(tables['all_rows'])
            result['decisions'].extend(tables['decisions'])
            result['coverage_gaps'].extend(tables['coverage_gaps'])
            result['complete'] = result['complete'] and tables['complete']
            result['available_data_types'].append(SOURCE_TYPE)
            result['counts'].update(tables['counts'])
            result['identity']['tables'] = tables['identity']
            result['identity'].pop('sha256', None)
            result['identity']['sha256'] = digest(result['identity'])
            result['rows_before_merge'] = result['objects_after_merge'] = len(result['objects'])
        if expected_identity is not None and result['identity'] != expected_identity:
            raise ValueError('record_source_rows_identity_changed')
        return result
    result = enumerate_source_rows(material, spec['pdf_tables'])
    # PDF pages provide original table rows, never an empty HIS execution or
    # structured case-information feed. Keep this distinct from a complete zero.
    result['available_data_types'] = [SOURCE_TYPE]
    selection = next(s for s in spec['selections'] if SOURCE_TYPE in s['data_types'])
    decisions = {d['row_id']:d for d in result['decisions']}
    result['objects'] = {}
    for row in result['all_rows']:
        fields = row['raw_fields']
        state, normalized, missing, mismatched = selected_fields(fields, selection)
        name = fields.get(selection.get('name_field'))
        issues = [] if row['verified'] else ['source_fields_or_original_unverified']
        if selection.get('name_field') and (not isinstance(name, str) or not name.strip()):
            issues.append('source_name_missing')
        if state == 'unknown':
            issues.append('source_field_unknown')
        decision = decisions[row['row_id']]
        if state == 'excluded' and not issues and not missing:
            decision.update(status='excluded', reason='exact_value_not_selected', fields=mismatched)
            continue
        state = 'unknown' if issues else 'included'
        decision.update(status=state, reason=issues[0] if issues else 'exact_selection', object_id=row['row_id'])
        result['objects'][row['row_id']] = dict(entry_id=row['row_id'], name=name or '未识别来源条目',
            source_role='source_row', source_status=state, members=[deepcopy(row)], raw_fields=deepcopy(fields),
            sources=deepcopy(row['sources']), field_sources=deepcopy(row['field_sources']),
            verification=deepcopy(row['verification']), issues=issues)
    result['counts'][SOURCE_TYPE] = dict(total=len(result['decisions']),
        **{s:sum(d['status']==s for d in result['decisions']) for s in ('included','excluded','unknown')})
    result['rows_before_merge'] = result['objects_after_merge'] = len(result['objects'])
    result['identity'].pop('sha256', None)
    def semantic(value):
        if isinstance(value, dict):
            return {k:semantic(v) for k,v in value.items() if k != 'source_locator'}
        return [semantic(v) for v in value] if isinstance(value, list) else value
    # Preview uses a provisional author-quote locator. The packet contract
    # separately freezes that quote; physical selection identity binds semantics.
    result['identity']['declaration_sha256'] = digest(semantic(spec))
    result['identity']['sha256'] = digest(result['identity'])
    if expected_identity is not None and result['identity'] != expected_identity:
        raise ValueError('record_source_rows_identity_changed')
    return result


def validate_mappings(mappings):
    frozen = deepcopy(mappings)
    types = []
    for m in frozen:
        if (not isinstance(m.get('version'), str) or not m['version']
                or not m.get('document_types') or not m.get('field_bindings')):
            raise ValueError('pdf_table_mapping_invalid')
        for field, alternatives in m['field_bindings'].items():
            if (not isinstance(field, str) or field in {'document_type', 'cells', 'header_cells', 'raw_row_text'}
                    or not alternatives or any(
                    not isinstance(path, list) or not path or any(not isinstance(t, str) or not t.strip() for t in path)
                    for path in alternatives)):
                raise ValueError('pdf_table_mapping_invalid')
        if any(not isinstance(t, str) or not t.strip() for t in m['document_types']):
            raise ValueError('pdf_table_mapping_invalid')
        types.extend(m['document_types'])
    if not frozen or len(types) != len(set(types)):
        raise ValueError('pdf_table_mapping_ambiguous')
    return frozen


def load_material(conn, version, mappings):
    """Pure read path. No manifest/schedule/fact generation lifecycle calls.

    Caller owns access checks/transaction. Only declared document pages are
    loaded, using page_reading_view as the sole blocks/tables/source selector.
    """
    mappings = validate_mappings(mappings)
    return _load_material(conn, version, {t for m in mappings for t in m['document_types']})


def load_declared_material(conn, version, declaration):
    """One authorized native PDF load for declared text and/or table sources."""
    from app.services.packet_fact_preparation import SourceRows
    from app.services.patient_record_pdf_text_entries import declared_document_types
    spec = SourceRows.model_validate(declaration).model_dump()
    text_types = declared_document_types(spec)
    if not text_types:
        return load_material(conn, version, spec.get('pdf_tables') or [])
    table_types = {t for m in spec.get('pdf_tables') or [] for t in m['document_types']}
    return _load_material(conn, version, text_types | table_types)


def _load_material(conn, version, declared):
    from app.core.database import fetch_all, fetch_one
    from app.services import patient_record_processing as parsing
    from app.services import patient_record_structure_storage as structures
    from app.services.patient_record_reading import page_reading_view

    live = fetch_one(conn, '''SELECT v.version_id,v.parse_run_id,v.file_id,v.document_id,
        v.file_sha256,v.source_kind,v.status,f.stored_path FROM encounter_versions v
        JOIN files f ON f.file_id=v.file_id WHERE v.version_id=%s''', (version['version_id'],))
    if not live or live['status'] != 'active' or live['source_kind'] != 'pdf':
        raise ValueError('pdf_source_version_unavailable')
    if any(live[k] != version[k] for k in ('parse_run_id', 'file_id', 'document_id', 'file_sha256')):
        raise ValueError('record_source_rows_identity_changed')
    parsing.bound_run(conn, live)
    structure = structures.current_row(conn, live['version_id'], live['parse_run_id'])
    if not structure or structure['status'] != 'complete':
        raise ValueError('pdf_directory_incomplete')
    structures.read_artifact(structure)
    if parsing.file_hash(Path(live['stored_path'])) != live['file_sha256']:
        raise ValueError('pdf_original_changed')
    documents = [d for d in json.loads(structure['result_json'])['items'] if d['document_type'] in declared]
    pages = sorted({p for d in documents for p in range(d['start_page'], d['end_page']+1)})
    units, manifest = [], []
    for page in fetch_all(conn, '''SELECT page_no,status,artifact_path,artifact_sha256,
        recognition_method,quality_grade FROM document_parse_pages
        WHERE parse_run_id=%s AND page_no=ANY(%s) ORDER BY page_no''', (live['parse_run_id'], pages)):
        transcript = {}
        if page['artifact_path']:
            path = Path(page['artifact_path'])
            if parsing.file_hash(path) != page['artifact_sha256']:
                raise ValueError('PAGE_ARTIFACT_MISSING_OR_CORRUPT')
            transcript = json.loads(path.read_text())
        raw = fetch_all(conn, '''SELECT unit_id,page_no,order_index,unit_type,full_text,
            table_ref_json,coordinates_json,quality_json,usage_restrictions_json,source_json,content_json
            FROM document_content_units WHERE parse_run_id=%s AND page_no=%s
            ORDER BY order_index,unit_id''', (live['parse_run_id'], page['page_no']))
        decoded = [{k[:-5] if k.endswith('_json') else k:
                    json.loads(v) if k.endswith('_json') and isinstance(v, str) else v
                    for k, v in u.items()} for u in raw]
        view = page_reading_view(transcript, decoded)
        units.extend(view['units'])
        manifest.append({k: page[k] for k in ('page_no', 'status', 'artifact_sha256', 'recognition_method', 'quality_grade')}
                        | {'selected_source':view['selected_source']})
    return {k:live[k] for k in ('version_id', 'parse_run_id', 'file_sha256', 'source_kind', 'status')} | dict(
        structure_id=structure['structure_id'], structure_sha256=structure['artifact_sha256'],
        original_verified=True, directory_complete=True, documents=documents, units=units, pages=manifest)


def enumerate_source_rows(material, mappings, *, expected_identity=None):
    """Freeze physical rows and structural decisions. Unknown is never excluded.

    Field binding is source transcription, not drug-name identity or clinical
    verification. No ValueSet/business filtering is performed in this adapter.
    """
    if material.get('source_kind') != 'pdf':
        raise ValueError('pdf_source_required')
    mappings = validate_mappings(mappings)
    by_type = {t:m for m in mappings for t in m['document_types']}
    docs = sorted((d for d in material['documents'] if d['document_type'] in by_type),
                  key=lambda d:(d['start_page'], d['document_id']))
    pages = {p['page_no']:p for p in material['pages']}
    expected_pages = sorted({p for d in docs for p in range(d['start_page'], d['end_page']+1)})
    tables = list(document_tables(material, docs))
    identity = dict(kind='pdf_source_rows', adapter_version=ADAPTER_VERSION,
        **{k:material[k] for k in ('version_id', 'file_sha256', 'parse_run_id', 'structure_id', 'structure_sha256')},
        mapping_sha256=digest(mappings), mappings=mappings, directory_sha256=digest(docs),
        pages=[pages.get(p, dict(page_no=p, status='missing')) for p in expected_pages],
        selected_units=[dict(unit_id=u['unit_id'], page_no=u['page_no'], sha256=digest(u)) for _, u in tables])
    identity['sha256'] = digest(identity)
    if expected_identity is not None and identity != expected_identity:
        raise ValueError('record_source_rows_identity_changed')
    original_ok = bool(material.get('original_verified')) and material.get('status') == 'active'
    gaps, objects, all_rows, decisions = [], {}, [], []
    def gap(code, **where):
        gaps.append(dict(code=code, **where))
    if not original_ok:
        gap('original_identity_unverified')
    if not material.get('directory_complete'):
        gap('directory_incomplete')
    if not docs:
        gap('declared_documents_unavailable')
    for p in expected_pages:
        page = pages.get(p, {})
        if page.get('status') not in ('success', 'low_confidence', 'suspected_blank') or not page.get('artifact_sha256'):
            gap('page_unavailable', page_no=p)
        if not page.get('selected_source'):
            gap('selected_source_unavailable', page_no=p)
        if not any(u['page_no'] == p for _, u in tables):
            gap('no_table_units', page_no=p)
    seen_units = set()
    for doc, unit in tables:
        uid, pg = unit['unit_id'], unit['page_no']
        if uid in seen_units:
            gap('table_multiple_document_owners', page_no=pg, unit_id=uid)
            continue
        seen_units.add(uid)
        table = physical_rows(unit)
        page = pages.get(pg, {})
        selected_ok = (unit.get('source') or {}).get('method') == page.get('selected_source') and bool(page.get('selected_source'))
        if not selected_ok:
            gap('selected_source_mismatch', page_no=pg, unit_id=uid)
        if not table['rows']:
            gap('table_rows_unavailable', page_no=pg, unit_id=uid)
        if unit.get('structure_defect') or table['issues']:
            gap('table_structure_unverified', page_no=pg, unit_id=uid)
        headers = bind_headers(table, by_type[doc['document_type']])
        for physical in table['rows']:
            number = physical['row_no']
            source_hash = hashlib.sha256(table['text'].encode()).hexdigest()
            locator = dict(page_no=pg, unit_id=uid, representation='table_text', row_no=number,
                char_start=physical['char_start'], char_end=physical['char_end'], source_hash=source_hash,
                record_document_id=doc['document_id'], citation_eligible=False)
            row_id = 'rs_'+digest([material['version_id'], material['file_sha256'], material['parse_run_id'],
                material['structure_id'], pages.get(pg, {}).get('artifact_sha256'), uid, 'table_text', number,
                digest(physical['raw_cells'])])[:32]
            decision = dict(row_id=row_id, data_type=SOURCE_TYPE, source=locator)
            decisions.append(decision)
            if not any(c.strip() for c in physical['cells']):
                decision.update(status='excluded', reason='empty_physical_row')
                continue
            if number in headers['header_rows']:
                decision.update(status='excluded', reason='declared_table_header')
                continue
            fields, anchors, unresolved = row_fields(physical, headers)
            field_sources = {field:[dict(locator, row_no=c['row_no'], char_start=c['char_start'],
                                        char_end=c['char_end'])] for field, c in anchors.items()}
            quality = list(physical['structure_issues'])
            if unit.get('structure_defect'):
                quality.append('source_structure_defect')
            reference_only = (unit.get('table_ref') or {}).get('ocr_structure_reference') or {}
            raw = (unit.get('table_ref') or {}).get('raw_structure') or {}
            if reference_only and not (raw.get('rows') or raw.get('html')):
                quality.append('reference_only_values')
            if not original_ok:
                quality.append('original_identity_unverified')
            if not selected_ok:
                quality.append('selected_source_mismatch')
            if page.get('status') not in ('success', 'low_confidence', 'suspected_blank') or not page.get('artifact_sha256'):
                quality.append('page_identity_unverified')
            if quality:
                unresolved.update({f:'source_unverified' for f in fields})
            verification = dict(original_identity=original_ok, row_structure=not bool(quality),
                field_alignment={f:'unverified' if f in unresolved else 'source_aligned' for f in fields},
                recognition_method=unit.get('table_recognition') or unit.get('recognition'),
                selected_source=pages.get(pg, {}).get('selected_source'), quality_flags=quality,
                unresolved_fields=unresolved, header_bindings=headers['fields'],
                source_quality=deepcopy(unit.get('quality') or {}),
                usage_restrictions=list(unit.get('usage_restrictions') or []))
            row = dict(row_id=row_id, detail_id='pdf:'+row_id, data_type=SOURCE_TYPE, source_order=len(all_rows),
                raw_cells=deepcopy(physical['raw_cells']), cell_topology=deepcopy(physical['anchors']),
                raw_fields={**dict(document_type=doc['document_type'], cells=physical['cells'],
                    header_cells=headers['column_paths'], raw_row_text=physical['text']), **fields},
                sources=[locator], field_sources=field_sources, verification=verification,
                # Missing/unbound fields are not invented. Other aligned source
                # fields remain usable; required-field policy belongs to the consumer.
                verified=original_ok and not quality, transformations=[])
            all_rows.append(row)
            state = 'unknown' if unresolved or quality else 'included'
            decision.update(status=state, reason='field_unverified' if state == 'unknown' else 'source_aligned')
            objects[row_id] = dict(entry_id=row_id, name=fields.get('order_text') or physical['text'],
                source_role='source_row', source_status=state, members=[deepcopy(row)], raw_fields=row['raw_fields'],
                sources=[locator], field_sources=field_sources, issues=sorted(set(quality+list(unresolved))))
    tally = dict(total=len(decisions), **{s:sum(d['status']==s for d in decisions) for s in ('included', 'excluded', 'unknown')})
    return dict(objects=objects, all_rows=all_rows, decisions=decisions, counts={SOURCE_TYPE:tally},
        complete=not gaps, coverage_gaps=gaps, identity=identity,
        expected_pages=expected_pages, expected_units=sorted(seen_units),
        rows_before_merge=len(objects), objects_after_merge=len(objects))
