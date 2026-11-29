"""Owner-only card projection/edit on the existing unpublished V2 version."""
from copy import deepcopy
from app.core.database import fetch_one, loads_json, dumps_json
from app.services import general_workflow_v2_service as v2
from app.services import workflow_cards_service as card_service
from app.services.skill_brief import digest


def _row(conn, skill_id, version_id, user_id, is_admin, *, lock=False):
    v2.require_workflow_v2_enabled()
    row = fetch_one(conn, '''SELECT sv.*,s.owner_user_id,s.updated_by,s.visibility_scope
        FROM skill_versions sv JOIN skills s ON s.skill_id=sv.skill_id
        WHERE sv.skill_id=%s AND sv.skill_version_id=%s''' + (' FOR UPDATE' if lock else ''), (skill_id, version_id))
    if not row:
        raise v2.WorkflowV2Error('version_not_found', '流程版本不存在')
    if not (is_admin or str(row.get('owner_user_id') or row.get('updated_by') or '') == user_id):
        raise v2.WorkflowV2Error('resource_access_denied', '只有所有者可以查看或编辑卡片草稿')
    if lock:
        from app.services.managed_workflow import reject_independent_edit
        try:
            reject_independent_edit(row)
        except ValueError as exc:
            raise v2.WorkflowV2Error('workspace_workflow_edit_in_workspace', '请在创建助手中修改此流程') from exc
    if row['is_published']:
        raise v2.WorkflowV2Error('version_immutable', '已发布版本不能编辑，请创建改稿')
    definition = loads_json(row.get('compiled_dsl_json'), {})
    if not v2.is_workflow_v2_definition(definition):
        raise v2.WorkflowV2Error('workflow_format_invalid', '此版本不是 V2 流程')
    return row, definition, loads_json(row.get('authoring_meta_json'), {})


def read_cards(conn, *, skill_id, version_id, user_id, is_admin=False):
    row, definition, meta = _row(conn, skill_id, version_id, user_id, is_admin)
    return card_service.project_workflow_cards(conn, definition, meta.get('workflow_cards'),
        user_id=user_id, is_admin=is_admin, parent_skill=row)


def save_cards(conn, *, skill_id, version_id, expected_draft_etag_hash, expected_cards_hash,
               cards: object, user_id, is_admin=False):
    row, definition, meta = _row(conn, skill_id, version_id, user_id, is_admin, lock=True)
    projection = card_service.project_workflow_cards(conn, definition, meta.get('workflow_cards'),
        user_id=user_id, is_admin=is_admin, parent_skill=row)
    if projection['draft_etag_hash'] != expected_draft_etag_hash or projection['cards_hash'] != expected_cards_hash:
        raise v2.WorkflowV2Error('cards_revision_conflict', '流程已被其他页面修改，请重新读取')
    if not projection['reversible']:
        raise v2.WorkflowV2Error('cards_projection_read_only', projection['message'])
    value = cards.model_dump() if hasattr(cards, 'model_dump') else deepcopy(cards)
    assembled = card_service.assemble_workflow_cards(conn, value, user_id=user_id, is_admin=is_admin, parent_skill=row)
    if assembled['issues']:
        raise v2.WorkflowV2Error('cards_invalid', '请先修正卡片的平台检查问题')
    _, actual_map, root_ids = card_service._recognizer_seed(definition, dict(cards=projection['cards'], step_node_map=projection['step_node_map']))
    assembled = card_service.restore_card_node_ids(assembled, actual_map, root_ids)
    new = assembled['projection']
    # Retain presentation positions for surviving stable IDs, including body helpers.
    def positions(old, target):
        mapping = {n['id']: n for n in old['nodes']}
        for n in target['nodes']:
            previous = mapping.get(n['id'])
            if previous:
                n['position'] = deepcopy(previous['position'])
                if n['type'] == previous['type'] == 'iteration':
                    positions(previous['config']['body'], n['config']['body'])
    positions(definition, new)
    result = v2.autosave_workflow_v2_draft(conn, skill_id=skill_id, version_id=version_id,
        workflow_definition=new, expected_draft_etag_hash=expected_draft_etag_hash, user_id=user_id, is_admin=is_admin)
    from app.schemas.workflow_cards import WorkflowCards
    value = WorkflowCards.model_validate(value).model_dump()
    meta['workflow_cards'] = dict(schema_version='workflow_cards/v1', cards=value,
        step_node_map=assembled['step_node_map'], execution_definition_hash=assembled['execution_definition_hash'])
    conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_id=%s AND skill_version_id=%s',
                 (dumps_json(meta), skill_id, version_id))
    return dict(**result, cards_hash=digest(value), cards=value, step_node_map=assembled['step_node_map'])
