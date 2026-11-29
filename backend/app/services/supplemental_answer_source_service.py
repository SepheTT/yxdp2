"""Independent answer sources at the Host read and publication boundaries."""
from app.services import label_qa_source_service as provider
from app.services.agent_runtime_contracts import canonical_sha256

KEY = 'supplemental_answer_sources'
CONTEXT_TYPE = 'independent_answer_source'


def freeze_sources(*, actor_user_id, scope, context, question):
    snapshot = provider.freeze_source(actor_user_id=actor_user_id, scope=scope, context=context)
    frozen = dict(actor_user_id=actor_user_id, question=question, package_source=snapshot)
    units, trace = provider.read_sources(None, frozen=frozen, delivered_units=[])
    return dict(source_type=provider.SOURCE_TYPE, frozen=frozen,
        registered_sources=[provider.source_identity(unit) for unit in units], trace=trace)


def source_contexts(context):
    registration = context.get(KEY) or {}
    if registration.get('source_type') != provider.SOURCE_TYPE:
        return []
    documents = {}
    for unit in registration.get('registered_sources') or []:
        metadata = unit['source_metadata']
        identity = dict(document_id=unit['doc_id'], document_title=unit['doc_title'],
            source_type=provider.SOURCE_TYPE, package_version=metadata['package_version'],
            sqlite_sha256=metadata['sqlite_sha256'], data_license=metadata['data_license'],
            source=metadata['source'])
        documents[unit['doc_id']] = dict(context_type=CONTEXT_TYPE,
            source_document_id=unit['doc_id'], document_title=unit['doc_title'],
            document_identity=identity)
    return list(documents.values())


def owns(unit):
    return unit.get('source_type') == provider.SOURCE_TYPE


def revalidate_unit(context, unit, *, actor=None):
    registration = context.get(KEY) or {}
    frozen = registration.get('frozen') or {}
    if registration.get('source_type') != provider.SOURCE_TYPE or not owns(unit):
        raise ValueError('independent_source_not_registered')
    actor = frozen.get('actor_user_id') if actor is None else actor
    if not actor or actor != frozen.get('actor_user_id'):
        raise ValueError('reading_permission_denied')
    identity = provider.source_identity(unit)
    if identity not in registration.get('registered_sources', []):
        raise ValueError('independent_source_not_registered')
    expected = provider.revalidate_source(unit, snapshot=frozen['package_source'], actor=actor)
    return {**expected, **({'candidate_id': unit['candidate_id']} if 'candidate_id' in unit else {})}


def read_sources(conn, *, context, delivered_units):
    registration = context.get(KEY) or {}
    # Enhanced verification binds source identities before KB delivery. Keep
    # Source QA's later, contextual version pairing out of that frozen contract.
    units, trace = provider.read_sources(conn, frozen=registration.get('frozen') or {},
        delivered_units=delivered_units, pair_hospital_versions=False)
    registered = {u['source_unit_id']: u for u in registration.get('registered_sources') or []}
    delivered = []
    for unit in units:
        if unit['source_metadata'].get('query_approval_number'):
            # The exact approval lookup supplies eligibility. Delivery still
            # uses the same version, locator and bytes registered at acceptance.
            pinned = registered.get(unit['source_unit_id'])
            if pinned is None or pinned['source_metadata']['text_length'] > len(unit['text']):
                trace['reason_codes'].append('hospital_exact_approval_source_not_registered')
                continue
            unit = {**pinned, 'text': unit['text'][:pinned['source_metadata']['text_length']]}
        revalidate_unit(context, unit)
        delivered.append(unit)
    if units != delivered:
        trace.update(delivered_count=len(delivered), read_chars=sum(len(u['text']) for u in delivered),
            reads=[dict(locator=u['paragraph_id'], text_hash=u['evidence_text_hash'], read_chars=len(u['text']))
                   for u in delivered])
    return delivered, trace


def public_metadata(unit):
    return provider.public_metadata(unit) if owns(unit) else {}


def excerpt(context, unit):
    checked = revalidate_unit(context, unit)
    ref = str(unit.get('candidate_id') or '')
    if not ref:
        raise ValueError('independent_source_not_delivered')
    document = next(doc['document_identity'] for doc in source_contexts(context)
                    if doc['source_document_id'] == checked['doc_id'])
    value = dict(unit_ref=ref, chunk_id=checked['chunk_id'], source_unit_id=checked['source_unit_id'],
        page_no=None, locator=checked['paragraph_id'], text=checked['text'],
        content_hash=checked['evidence_text_hash'], context_completeness='not_evaluated',
        source_type=checked['source_type'], source_metadata=checked['source_metadata'], document=document)
    value['source_ref'] = 'sha256:' + canonical_sha256(value)
    return value


def revalidate_excerpt(context, value, *, actor=None):
    registration = context.get(KEY) or {}
    matches = [u for u in registration.get('registered_sources') or []
               if u['source_unit_id'] == value.get('source_unit_id')]
    if len(matches) != 1:
        raise ValueError('independent_source_not_registered')
    unit = {**matches[0], 'text': value.get('text'), 'candidate_id': value.get('unit_ref')}
    revalidate_unit(context, unit, actor=actor)
    expected = excerpt(context, unit)
    if value != expected:
        raise ValueError('independent_source_identity_invalid')
    return unit


def source_row(value):
    owner = value['document']
    return dict(source_ref=value['source_ref'], document_id=owner['document_id'],
        document_title=owner['document_title'], page_no=None, locator=value['locator'],
        content_hash=value['content_hash'], source_type=value['source_type'],
        source_metadata=value['source_metadata'])


def load_published_source(conn, *, session_id, message_id, source_ref, actor):
    from app.core.database import fetch_one
    # The run belongs to this chat through its turn; agent_host_runs has no session column.
    row = fetch_one(conn, """SELECT m.artifact_json,h.frozen_target_json
        FROM chat_messages m JOIN agent_host_runs h
          ON m.runtime_ref_id='run:' || h.runtime_run_id || ':final'
        JOIN chat_agent_turns t ON t.runtime_run_id=h.runtime_run_id
        WHERE m.message_id=%s AND m.session_id=%s AND t.chat_session_id=%s
          AND m.role='assistant'""", (message_id, session_id, session_id))
    if not row:
        raise ValueError('independent_source_not_found')
    import json
    artifact = row['artifact_json']
    if isinstance(artifact, str):
        artifact = json.loads(artifact)
    frozen = row['frozen_target_json']
    context = (frozen.get('composable_qfo_contract') or {}).get('document_context') or {}
    publications = list(artifact.get('composable_evidence_publications') or [])
    if artifact.get('controlled_excerpt_publication'):
        publications.append(artifact['controlled_excerpt_publication'])
    matches = [value for publication in publications for value in publication.get('excerpts') or []
               if value.get('source_ref') == source_ref and owns(value)]
    if not matches or any(value != matches[0] for value in matches):
        raise ValueError('independent_source_not_found')
    unit = revalidate_excerpt(context, matches[0], actor=actor)
    return dict(text=unit['text'], title=unit['doc_title'], page=None,
        locator=unit['paragraph_id'], **public_metadata(unit))
