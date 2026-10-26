"""Recognise platform wrappers; calling a reviewer alone is not provenance."""
from app.core.database import fetch_all, loads_json


def _registered_wrapper(conn, child_skill_id, wrapper_skill_id, entry_key):
    if not child_skill_id or not wrapper_skill_id:
        return False
    # Historical entries can pin another wrapper version or omit single_version_id.
    # Ownership is skill-level; graph/frozen identity is checked separately below.
    rows = fetch_all(conn, 'SELECT authoring_meta_json FROM skill_versions WHERE skill_id=%s',
                     (child_skill_id,))
    for row in rows:
        meta = loads_json(row.get('authoring_meta_json'), {}) or {}
        entry = meta.get(entry_key) or {}
        if isinstance(entry, dict) and entry.get('skill_id') == wrapper_skill_id:
            return True
    return False


def platform_batch_wrapper_child(conn, version):
    if not version or version.get('runtime_mode') != 'workflow':
        return None
    graph = version.get('compiled_dsl') or loads_json(version.get('compiled_dsl_json'), {})
    if not isinstance(graph, dict):
        return None
    from app.services.batch_check_service import fixed_batch_child
    child = fixed_batch_child(conn, graph)
    if child:
        if _registered_wrapper(conn, child['skill_id'], version.get('skill_id'), 'record_batch_entry'):
            return child['skill_id'], child['skill_version_id']
        return None
    from app.services.user_table_review import qualified_definition, ITERATION_ID
    if not qualified_definition(graph):
        return None
    loop = next(n for n in graph['nodes'] if n['id'] == ITERATION_ID)
    judge = next(n for n in loop['config']['body']['nodes'] if n['id'] == 'judge')
    if judge.get('type') != 'skill':
        return None
    config = judge['config']
    frozen = (graph.get('frozen_dependencies') or {}).get('skills', {}).get('judge') or {}
    if (frozen.get('skill_id'), frozen.get('skill_version_id')) != (config.get('skill_id'), config.get('skill_version_id')):
        return None
    if not _registered_wrapper(conn, config.get('skill_id'), version.get('skill_id'), 'table_batch_entry'):
        return None
    return config['skill_id'], config['skill_version_id']


def processing_targets(version):
    from app.services.patient_record_skill_input import schema_fields
    fields = schema_fields(version or {})
    types = {field.get('type') for field in fields}
    meta = loads_json((version or {}).get('authoring_meta_json'), {}) or {}
    targets = []
    if types & {'encounter', 'list<encounter>'}:
        targets.append('病历')
    if meta.get('table_batch_entry') or meta.get('table_batch_intent') or types & {'table', 'list<row>'}:
        targets.append('表格')
    if meta.get('document_batch_intent') or meta.get('document_batch_entry') or types & {'file', 'list<file>', 'files', 'document', 'pdf'}:
        targets.append('文档')
    if types & {'text', 'textarea', 'string'} and not targets:
        targets.append('文字')
    return targets
