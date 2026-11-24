"""Upload-version selection and immutable encounter aliases.

Versions/identifiers retain their original encounter and upload sequence after a
merge. The merge graph is the membership authority; persisted encounter pointers
remain local caches, never the authority for reads of an aggregated encounter.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.core.database import execute, fetch_all, fetch_one
from app.core.private_file_sources import patient_source_pair


def lock_owner(conn, owner):
    # Shared by merge, append and lifecycle writes. Prevent graph/membership races
    # without taking run/page locks or interfering with background processing.
    key = int.from_bytes(hashlib.sha256(('patient-encounter:' + owner).encode()).digest()[:8], 'big', signed=True)
    execute(conn, 'SELECT pg_advisory_xact_lock(%s)', (key,))


def resolve(conn, eid):
    seen = set()
    while eid not in seen:
        seen.add(eid)
        row = fetch_one(conn, 'SELECT target_encounter_id FROM encounter_merges WHERE source_encounter_id=%s', (eid,))
        if not row:
            return eid
        eid = row['target_encounter_id']
    raise ValueError('ENCOUNTER_MERGE_CYCLE')


def members(conn, eid):
    return [r['encounter_id'] for r in fetch_all(conn, """WITH RECURSIVE family(encounter_id) AS (
        SELECT %s::varchar UNION SELECT m.source_encounter_id FROM encounter_merges m
        JOIN family f ON m.target_encounter_id=f.encounter_id)
        SELECT encounter_id FROM family""", (eid,))]


def versions(conn, eid, owner, *, aggregate=True):
    ids = members(conn, eid) if aggregate else [eid]
    rows = fetch_all(conn, f"""SELECT v.*,f.original_name,f.file_size_bytes,f.stored_path,f.storage_backend,f.storage_key,
        r.parse_status,
        (r.parse_status IN ('success','partial') AND r.source_document_id=v.document_id
         AND r.source_file_id=v.file_id AND r.source_file_sha256=v.file_sha256
         AND r.parse_strategy='complete_transcription'
         AND EXISTS (SELECT 1 FROM document_parse_pages p WHERE p.parse_run_id=v.parse_run_id
                     AND p.status IN ('success','low_confidence','suspected_blank') AND p.artifact_path IS NOT NULL)
         AND NOT EXISTS (SELECT 1 FROM document_parse_pages p WHERE p.parse_run_id=v.parse_run_id
                         AND p.status NOT IN ('success','low_confidence','suspected_blank','failed'))) AS layer2_readable
        FROM encounter_versions v JOIN files f ON f.file_id=v.file_id
        JOIN documents d ON d.document_id=v.document_id
        LEFT JOIN document_parse_runs r ON r.parse_run_id=v.parse_run_id
        WHERE v.encounter_id=ANY(%s) AND v.uploaded_by=%s
          AND d.owner_kind='encounter' AND {patient_source_pair()}
        ORDER BY v.created_at,v.encounter_id,v.upload_sequence,v.version_id""", (ids, owner))
    from app.services.patient_record_snapshots import version_presentation_summary
    for row in rows:
        if row.get("source_kind") == "mda_medcase":
            summary = version_presentation_summary(conn, row) or {}
            row["layer2_readable"] = bool(summary.get("is_readable"))
            row["empty_source"] = summary.get("total_details") == 0
    return rows


def selection(rows):
    active = [r for r in rows if r['status'] == 'active']
    readable = [r for r in active if r['layer2_readable']]
    return {'latest_uploaded_version_id': rows[-1]['version_id'] if rows else None,
            'latest_active_version_id': active[-1]['version_id'] if active else None,
            'default_readable_version_id': readable[-1]['version_id'] if readable else None}


def refresh_local(conn, eid, *, bump=True):
    row = fetch_one(conn, 'SELECT uploaded_by FROM encounters WHERE encounter_id=%s', (eid,))
    selected = selection(versions(conn, eid, row['uploaded_by'], aggregate=False))
    execute(conn, 'UPDATE encounters SET latest_active_version_id=%s,default_readable_version_id=%s' +
            (',revision=revision+1' if bump else '') + ' WHERE encounter_id=%s',
            (selected['latest_active_version_id'], selected['default_readable_version_id'], eid))


def list_processing_view(conn, row):
    """Persisted list readiness; content integrity is checked on detail/read/run paths.

    Match the facts gate's published-generation/paused-directory rules without
    source-QA progress or reading directory/snapshot artifacts. PDF uses the
    readable publication during rebuilds; HIS uses its SQL projection.
    """
    from app.services import patient_record_processing as parsing
    from app.services import patient_record_facts_storage as facts
    from app.services import patient_record_structure_storage as structures

    unavailable = {'recognition': {'status': 'missing'}, 'directory': {'status': 'unavailable'},
                   'classification': {'status': 'unavailable', 'has_published': False, 'run_ready': False}}
    try:
        run = parsing.bound_run(conn, row)
        recognition = {'status': run['parse_status']}
        if row.get('source_kind') == 'mda_medcase':
            from app.core.storage import require_local_path
            from app.services.patient_record_snapshots import presentation_structure, snapshot_detail_count
            structure = presentation_structure(conn, row, run)
            directory = structure or {'status': 'waiting'}
            paths = json.loads(run['artifact_paths_json'] or '{}')
            # A persisted complete row must not advertise a deleted snapshot as runnable.
            available = bool(structure and require_local_path(row).is_file()
                             and all(Path(paths[k]['path']).is_file() for k in ('normalized', 'manifest'))
                             and Path(structure['artifact_path']).is_file())
            coverage = (structure or {}).get('coverage') or {}
            directory_ready = available and bool(coverage.get('covered'))
            recognition['is_readable'] = bool(directory_ready)
            if (count := snapshot_detail_count(row, paths, coverage)) is not None:
                recognition['total_details'] = count
                recognition['empty_source'] = count == 0
        else:
            structure = (structures.readable_row(conn, row['version_id'], run['parse_run_id'])
                         or structures.current_row(conn, row['version_id'], run['parse_run_id']))
            directory = {'status': structure['status'], 'structure_id': structure['structure_id']} if structure else {'status': 'waiting'}
            directory_ready = directory['status'] == 'complete'
        # Frozen fact snapshots can be megabytes; the list needs only the binding.
        availability=facts.current_selection(conn,row,run,structure=structure,light=True)
        has_published=bool(availability.pop('generation'))
        if row.get('source_kind') == 'mda_medcase' and not available:
            has_published = False
        enabled = facts.facts_enabled()
        return {'recognition': recognition, 'directory': {'status': directory['status']},
                'classification': {**availability,'status': ('pending' if availability.get('maintenance_status')=='requested' else
                    'paused' if availability.get('maintenance_status') in ('cancelled','superseded') else
                    availability.get('maintenance_status') if availability.get('maintenance_status') in ('pending','running','failed') else
                    'published' if has_published else 'not_started' if enabled else 'paused'),
                                   'has_published': has_published,
                                   'run_ready': has_published or (not enabled and bool(directory_ready))}}
    except (ValueError, OSError, KeyError, TypeError):
        return unavailable


def processing_view(conn, row):
    from app.services import patient_record_processing as parsing
    try:
        run = parsing.bound_run(conn, row)
    except ValueError:
        return {'recognition': {'status': 'missing'}, 'directory': {'status': 'unavailable'},
                'classification': {'status': 'unavailable'}}
    try:
        progress = parsing.progress(conn, run)
    except (OSError,ValueError,KeyError):
        if row.get('source_kind')!='mda_medcase': raise
        from fastapi import HTTPException
        raise HTTPException(409,'SNAPSHOT_ARTIFACT_MISSING_OR_CORRUPT')
    from app.services.patient_record_facts_storage import current_for_run, run_ready
    try:
        has_published = bool(current_for_run(conn, row, run))
        ready = has_published or bool(run_ready(conn, row, run))
    except (ValueError, OSError, KeyError):
        # An unreadable snapshot means "not ready to run", never an unreadable progress page.
        has_published = ready = False
    classification = {**progress['facts'], 'has_published': has_published, 'run_ready': ready}
    if row.get('source_kind') == 'mda_medcase':
        return {'recognition': {'status':run['parse_status'], **progress},
                'directory':progress['document_structure'],'classification':classification}
    return {'recognition': {'status': run['parse_status'], **{k: progress[k] for k in
                ('total_pages', 'processed_pages', 'success_pages', 'failed_pages', 'pending_pages')}},
            'directory': progress['document_structure'], 'classification': classification}


def confirmations(conn, eid, owner, *, include_voided_initial=False):
    # Only the root's initial confirmation supplied its persisted location fallback.
    return fetch_all(conn, """SELECT c.confirmation_id,c.version_id,c.confirmed_values_json,v.status AS version_status
        FROM encounter_identity_confirmations c JOIN encounter_versions v ON v.version_id=c.version_id
        WHERE v.encounter_id=ANY(%s) AND v.uploaded_by=%s AND
          (v.status='active' OR (%s AND v.status='voided' AND v.encounter_id=%s AND v.upload_sequence=1))
        ORDER BY c.confirmed_at,c.confirmation_id""", (members(conn, eid), owner, include_voided_initial, eid))


def match_identity(left, right):
    """Never manufacture an identity by combining fields from different uploads."""
    from app.services.patient_record_identity import admission_date_match, namespace_match, normalize
    def fields(confirmation):
        values = {}
        for value in json.loads(confirmation['confirmed_values_json']):
            values.setdefault(value['field'], set()).add(normalize(value['field'], value['value']))
        return values

    evidence, conflicts = [], set()
    for a in left:
        av = fields(a)
        for b in right:
            bv = fields(b)
            eligible, unconfirmed = namespace_match(av, bv)
            if not eligible:
                continue
            namespace = next((k for k in ('hospital', 'source') if av.get(k, set()) & bv.get(k, set())),
                             'unconfirmed')
            same_chart = bool(av.get('medical_record_no', set()) & bv.get('medical_record_no', set()))
            same_inpatient = bool(av.get('inpatient_no', set()) & bv.get('inpatient_no', set()))
            if not (same_chart or same_inpatient):
                continue
            bad = [k for k in ('admission_count', 'admission_date') if av.get(k) and bv.get(k) and av[k] != bv[k]]
            conflicts.update(bad)
            rule = ('medical_record_no+admission_count' if same_chart and av.get('admission_count')
                    and av['admission_count'] == bv.get('admission_count') else 'inpatient_no' if same_inpatient
                    else 'medical_record_no+admission_date' if admission_date_match(av, bv) else None)
            warnings = (['hospital_unconfirmed'] if unconfirmed else [])
            if rule == 'medical_record_no+admission_date':
                warnings.append('admission_count_missing')
            evidence.append({'source_version_id': a['version_id'], 'target_version_id': b['version_id'],
                             'source_confirmation_id': a['confirmation_id'], 'target_confirmation_id': b['confirmation_id'],
                             'namespace': namespace, 'matched_by': rule, 'conflicts': bad,
                             'warnings': warnings})
    valid = [e for e in evidence if e['matched_by'] and not e['conflicts']]
    return {'can_merge': bool(valid) and not conflicts, 'evidence': evidence,
            'conflicts': sorted(conflicts) or ([] if valid else ['admission_not_established']),
            'warnings': [warning for warning in ('hospital_unconfirmed', 'admission_count_missing')
                         if valid and all(warning in e['warnings'] for e in valid)]}
