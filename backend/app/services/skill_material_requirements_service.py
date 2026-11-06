"""Public material metadata from the exact, authorized run-page projection."""
from __future__ import annotations

from app.services.skill_run_service import get_run_config_v2


def material_requirements(conn, *, skill_id, version_id, current_user) -> dict:
    config = get_run_config_v2(conn, skill_id, version_id=version_id,
        user_id=current_user.user_id, is_admin=current_user.role == 'admin')
    if (current_user.role not in {'member', 'admin'} or not config or not config.get('can_run')
            or not version_id or config.get('selected_version_id') != version_id
            or not config.get('selected_version_published')):
        raise ValueError('skill_material_requirements_unavailable')
    material_config = config
    table_entry = config.get('table_batch_entry')
    if table_entry:
        material_config = get_run_config_v2(conn, table_entry['skill_id'],
            version_id=table_entry['skill_version_id'], user_id=current_user.user_id,
            is_admin=current_user.role == 'admin')
        if (not material_config or not material_config.get('can_run')
                or material_config.get('selected_version_id') != table_entry['skill_version_id']
                or not material_config.get('selected_version_published')):
            raise ValueError('skill_material_requirements_unavailable')
    schema = material_config.get('input_schema') or {}
    fields = [dict(label=str(f.get('label') or '材料'), type=str(f.get('type') or 'text'),
                   required=bool(f.get('required')), multiple=str(f.get('type') or '').startswith('list<'))
              for f in schema.get('fields', []) if isinstance(f, dict)]
    contract = material_config.get('launch_contract') or {}
    if (material_config.get('workflow_format') != 'general_workflow_v2'
            and not any(f['type'] in {'file', 'list<file>'} for f in fields)
            and (contract.get('requires_upload') or contract.get('accepts_file_types'))):
        fields += [dict(label='输入文件', type='list<file>', required=bool(contract.get('requires_upload')), multiple=True)]
    return dict(description=config.get('description') or '', category=config.get('skill_category') or '',
        fields=fields,
        file_constraints={key: contract[key] for key in (
            'accepts_file_types', 'requires_upload', 'max_files_per_run', 'max_file_size_mb') if key in contract},
        chat_prepare_supported=(config.get('skill_scope') == 'general'
            and config.get('preferred_entry_shell') != 'case_workspace'))
