"""Source-bound HIS confirmation. Never exposed as a public matching override."""
from __future__ import annotations

import json
from fastapi import HTTPException
from app.core.database import fetch_all, fetch_one
from app.services import patient_record_identity as identity
from app.services import patient_record_versions as versions
from app.services.patient_record_access import version as load_version
from app.services.patient_record_snapshots import read_original


def confirm_snapshot(conn, job, user):
    versions.lock_owner(conn, user.user_id)
    row = load_version(conn, job['version_id'], user, lock=True)
    if row['uploaded_by'] != user.user_id or row['status'] != 'active':
        raise HTTPException(409, 'AUTO_READ_VERSION_VOIDED')
    source = row['source_metadata_json'].get('source', {})
    if (row['source_kind'] != 'mda_medcase' or source.get('inst_id') != job['inst_id']
            or source.get('source_record_key') != job['source_record_id']):
        raise HTTPException(409, 'AUTO_READ_SOURCE_CONFLICT')
    payload = read_original(row)
    if row['encounter_id']:
        # A manual confirmation or a previous committed attempt already did it.
        return versions.resolve(conn, row['encounter_id'])
    previous = fetch_all(conn, """SELECT v.*, f.stored_path,f.storage_backend,f.storage_key,
        c.confirmation_id,c.confirmed_values_json,c.modification_basis
        FROM encounter_versions v JOIN files f ON f.file_id=v.file_id
        JOIN encounter_identity_confirmations c ON c.version_id=v.version_id
        WHERE v.uploaded_by=%s AND v.source_kind='mda_medcase'
        AND v.source_metadata_json->'source'->>'inst_id'=%s
        AND v.source_metadata_json->'source'->>'source_record_key'=%s
        AND v.version_id<>%s ORDER BY v.created_at DESC,v.version_id DESC""",
        (user.user_id, job['inst_id'], job['source_record_id'], row['version_id']))
    roots = {versions.resolve(conn, p['encounter_id']) for p in previous if p['status'] == 'active'}
    if len(roots) > 1:
        raise HTTPException(409, 'AUTO_READ_MULTIPLE_ENCOUNTERS')
    if previous and not roots:
        raise HTTPException(409, 'AUTO_READ_VERSION_VOIDED')
    target = None
    inherited = []
    prior = next((p for p in previous if p['status'] == 'active'), None)
    if prior:
        target = fetch_one(conn, 'SELECT * FROM encounters WHERE encounter_id=%s FOR UPDATE', (next(iter(roots)),))
        if not target or target['uploaded_by'] != user.user_id:
            raise HTTPException(409, 'AUTO_READ_OWNER_CONFLICT')
        if not any(v['status'] == 'active' for v in versions.versions(conn, target['encounter_id'], user.user_id)):
            raise HTTPException(409, 'AUTO_READ_VERSION_VOIDED')
        old = read_original(prior).raw['info']
        new = payload.raw['info']
        # Compare source fields against the previous frozen source, not a user's
        # corrected identity. A legitimate manual correction must survive reimport.
        for key in ('mc_code', 'patient_code', 'patient_name', 'visit_type', 'visit_number'):
            a, b = old.get(key), new.get(key)
            if a not in (None, '') and b not in (None, '') and str(a) != str(b):
                raise HTTPException(409, 'AUTO_READ_IDENTITY_CONFLICT')
        inherited = json.loads(prior['confirmed_values_json'])
    candidates = identity.identity_state(conn, row['version_id'])['candidates']
    confirmed = [dict(field=c['field'], value=c['value'], candidate_id=c['candidate_id'],
                      manual=False, source_ref=c) for c in candidates]
    # Preserve explicitly corrected fields and fields not present in the new
    # source. Keep their genuine old source refs; never fabricate candidate IDs.
    carried = [v for v in inherited if v.get('manual') or
               not any(c['field'] == v['field'] for c in confirmed)]
    if carried:
        fields = {v['field'] for v in carried}
        confirmed = [v for v in confirmed if v['field'] not in fields] + [
            {**v, 'inherited_from_confirmation_id': prior['confirmation_id']} for v in carried]
    if not any(v['field'] in identity.NUMBER_FIELDS and v['value'].strip() for v in confirmed):
        raise HTTPException(422, 'IDENTIFIER_REQUIRED')
    body = identity.ConfirmationBody(revision=row['revision'], action='append' if target else 'new',
        values=[identity.IdentityValue(field=v['field'], value=v['value'], candidate_id=v.get('candidate_id'))
                for v in confirmed],
        modification_basis=prior['modification_basis'] if prior else None)
    config = identity.identity_config(conn)
    matches = identity.matching_encounters(conn, user.user_id, body.values, config)
    if not target and matches:
        # Same numbers without a same-source binding do not prove the same visit.
        raise HTTPException(409, 'AUTO_READ_IDENTITY_CONFLICT')
    return identity.persist_confirmation(conn, row, user, body, candidates, confirmed, config, matches, target,
        audit={'automatic': True, 'auto_read_job_id': job['job_id'],
               'matched_by': 'his_source_identity' if target else 'new_source',
               'previous_confirmation_id': prior['confirmation_id'] if prior else None})
