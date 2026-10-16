"""Module column declarations and defaults for the pinned table reviewer."""
from app.core.database import fetch_one, loads_json


def _pinned(conn, definition):
    """The check_runner reviewer version this table workflow pins, with its declared module inputs."""
    from app.services.check_runner.contract import declaration
    from app.services.check_runner.tools import REGISTRY
    from app.services.user_table_review import ITERATION_ID, qualified_definition

    if not qualified_definition(definition):
        return None
    loop = next(n for n in definition['nodes'] if n['id'] == ITERATION_ID)
    judge = next(n for n in loop['config']['body']['nodes'] if n['id'] == 'judge')
    config = judge['config']
    # Older unpinned workflows keep their existing inspect contract.
    if judge['type'] != 'skill' or not config.get('skill_version_id'):
        return None
    version = fetch_one(conn, '''SELECT * FROM skill_versions
        WHERE skill_id=%s AND skill_version_id=%s''',
        (config['skill_id'], config['skill_version_id']))
    if not version or (declared := declaration(dict(version))) is None:
        return None
    enabled = sorted({name for check in declared['checks'] for name in check['tools']})
    inputs = [dict(tool=name, label=REGISTRY[name].label,
                   inputs=[dict(key=key, label=label, required=required)
                           for key, label, required in REGISTRY[name].inputs]) for name in enabled]
    return config, version, inputs


def pinned_tool_definitions(conn, definition):
    """Module input declarations used to validate a batch mapping; None for workflows without them."""
    pinned = _pinned(conn, definition)
    if pinned is None:
        return None
    return [dict(tool=t['tool'], inputs=[dict(key=i['key'], required=i['required']) for i in t['inputs']])
            for t in pinned[2]]


def inspect_tool_inputs(conn, definition, inspection):
    from app.services.check_runner.model import binding_column
    pinned = _pinned(conn, definition)
    if pinned is None:
        return {}
    config, version, inputs = pinned
    skill_config = loads_json(version.get('skill_config') or version.get('skill_config_json'), {})
    bindings = skill_config.get('tool_bindings') or {}
    if not bindings:
        trial = fetch_one(conn, '''SELECT options_json FROM general_runs
            WHERE skill_id=%s AND skill_version_id=%s AND status='success'
            AND run_purpose='studio_eval'
            AND options_json::jsonb->'check_runner_trial'->>'stage' IN ('fill','list')
            ORDER BY CASE options_json::jsonb->'check_runner_trial'->>'stage'
                WHEN 'fill' THEN 0 ELSE 1 END, created_at DESC, run_id DESC LIMIT 1''',
            (config['skill_id'], config['skill_version_id']))
        if trial:
            options = loads_json(trial['options_json'], {})['check_runner_trial']
            bindings = options.get('mapping', {}).get('tool_inputs') or {}
    # Bindings name logical header fields, not spreadsheet coordinates.
    fields = inspection['fields']
    defaults = {}
    for tool in inputs:
        selected = bindings.get(tool['tool'], {})
        columns = {}
        for item in tool['inputs']:
            value = selected.get(item['key'])
            try:
                column = binding_column(value)
            except ValueError:
                continue
            if column in fields:
                columns[item['key']] = value
        if columns:
            defaults[tool['tool']] = columns
    return dict(tool_inputs=inputs, tool_bindings_default=defaults)
