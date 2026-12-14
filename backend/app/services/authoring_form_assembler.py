"""One deterministic owner for form prose and form-only package serialization."""
from __future__ import annotations

from copy import deepcopy
from pathlib import PurePosixPath
import re
import yaml

from app.schemas.authoring_form import AuthoringFormInput
from app.services.check_runner.contract import authoring_enabled
from app.services.skill_brief import digest, check_runner_declaration

ASSEMBLER_VERSION = 'authoring_form_assembler_v2'
SECTIONS = (
    ('purpose', '用途 · 什么时候用'), ('input', '输入说明'),
    ('checks', '检查项和判断规则'), ('steps', '处理步骤'),
    ('output', '输出要求'), ('basis', '依据资料说明'), ('notes', '注意事项和举例'),
)
# The only uploads a "一份材料" capability reads at run time; tables need the table processing.
MATERIAL_FILE_TYPES = ('.pdf', '.docx', '.txt', '.md')
ROLE_PATHS = {'input_sample': 'assets/samples/input', 'output_sample': 'assets/samples/output',
              'template': 'assets/templates', 'reference': 'references', 'script': 'scripts'}


def assemble_body(form: AuthoringFormInput, *, author_text: str | None = None) -> str:
    # Workflow forms share this assembler but have no questionnaire field.
    if getattr(form, 'authoring_questions', None) is not None:
        raise ValueError('questionnaire_runtime_not_open')
    if author_text is not None:
        return author_text
    from app.services.authoring_writing import is_writing_form
    if is_writing_form(form):
        # The author supplies all business rules in the section requirements.
        # Do not add the checking questionnaire or template judgement prompts.
        titles = (('purpose', '用途'), ('input', '材料与内容范围'), ('output', '章节与逐节要求'),
                  ('basis', '参考资料使用要求'), ('notes', '信息缺失时的表达与其他要求'))
        return '# ' + form.name + ''.join('\n\n## ' + title + '\n' + getattr(form, key)
            for key, title in titles if getattr(form, key).strip())
    return render_confirmed_draft(form.name, {key: getattr(form, key) for key, _ in SECTIONS})


def render_confirmed_draft(name: str, sections: dict[str, str]) -> str:
    """Pure rendering; the questionnaire owner supplies only effective receipt text."""
    if set(sections) != {key for key, _ in SECTIONS}:
        raise ValueError('questionnaire_body_sections_invalid')
    return '# ' + name + ''.join('\n\n## ' + title + '\n' + sections[key] for key, title in SECTIONS if sections[key].strip())


def form_choices(form: AuthoringFormInput) -> dict:
    obj, source, result = {'material': ('question', 'runtime', 'text'),
        'table': ('table', 'runtime', 'json'), 'document': ('document', 'bound', 'json'), 'encounter': ('single', 'records', 'report')}[form.processing]
    return dict(object=obj, source='operation' if form.operation and form.processing != 'document' else source, result=result, multiple_steps=False,
                template_variant=form.record_variant if obj == 'single' else None,
                operation=form.operation.model_dump() if form.operation else None)


def serialize_form_skill_md(name: str, body: str) -> str:
    # Safe YAML only wraps the body; user text can never supply runtime metadata.
    header = yaml.safe_dump(dict(name=name, execution_profile='general_flexible', runtime_mode='deep_agent',
                                execution_protocol='tool_runtime_v1'), allow_unicode=True, sort_keys=False)
    return '---\n' + header + '---\n\n' + body


_FRONTMATTER = re.compile(r'---[ \t]*\r?\n(?:.*?\r?\n)?---[ \t]*(?:\r?\n|$)(?:[ \t]*\r?\n)*', re.S)


def split_prose(text: str) -> tuple[str, str]:
    """(frontmatter block, body) of a stored SKILL.md prompt; head + body is always the input."""
    match = _FRONTMATTER.match(text)
    return (text[:match.end()], text[match.end():]) if match else ('', text)


def safe_asset_path(name: str, role: str) -> str:
    path = PurePosixPath(name)
    if (not name or path.is_absolute() or '\\' in name or len(path.parts) != 1
            or name != path.name or name.strip() != name or name in {'.', '..'}
            or name.startswith('.') or path.stem.lower() in {'skill', 'config', 'secrets', 'credentials'}):
        raise ValueError('form_asset_name_invalid')
    return 'README.md' if role == 'readme' else ROLE_PATHS[role] + '/' + name


def form_input_schema(form):
    """The selected form's actual runtime contract, also consumed by analysis."""
    if form.processing == 'document':
        from app.services.skill_brief import document_section_candidate
        return document_section_candidate('', resources=[])['skill_spec']['input_schema']
    if form.processing == 'encounter':
        from app.services.material_blocks.templates import resolve_template
        schema = resolve_template(dict(id='check_one_record', version=1, variant=form.record_variant)).catalog(privileged=True)['input_schema']
        for field in schema['fields']:
            if field['key'] == 'focus_scope':
                field['label'] = form.focus_scope_label.strip() or '关注范围'
        return schema
    from app.services.general_authoring_service import _input_schema
    table = form.processing == 'table'
    schema = {'fields': [dict(key='input', label='本次输入文字',
                            type='text' if table else 'textarea', required=table)]}
    if table and form.table_columns:
        schema['table_columns'] = [column.model_dump() for column in form.table_columns]
    return _input_schema(schema)


def form_shape(form: AuthoringFormInput):
    """The author-confirmed result shape, or None while unconfirmed or stale."""
    from app.schemas.author_shape import confirmed_shape
    from app.schemas.authoring_writing import writing_confirmation_inputs
    return confirmed_shape(form.author_shape, form.author_shape_confirmation, form.output, form.batch_report,
        **writing_confirmation_inputs(form))


def document_columns(form: AuthoringFormInput) -> list[str]:
    """Fixed columns of a document form: the confirmed shape's, else the legacy "栏目：" line."""
    shape = form_shape(form)
    if shape is None:
        from app.services.document_section_organize import columns_from_text
        return columns_from_text(form.output)
    if shape.kind != 'row':
        raise ValueError('form_document_shape_rows_only')
    return ([shape.conclusion.label] if shape.conclusion else []) + [f.label for f in shape.fields]


def assemble_form_candidate(form: AuthoringFormInput, *, checks: list, bundle_files: list, resources: list,
                            inherited_bundle=False, author_text=None, confirmed_checklist=None, workspace_material=None) -> dict:
    if getattr(form, 'authoring_questions', None) is not None:
        raise ValueError('questionnaire_runtime_not_open')
    from app.services.authoring_writing import require_writing_form, is_writing_form, writing_declarations
    require_writing_form(form)
    from app.services.general_authoring_service import _output_schema, _normalized_draft_tools
    from app.services.general_authoring_session_service import validate_skill_candidate
    from app.services.material_blocks.templates import resolve_template
    from app.services.decision_rules_lifecycle import require_confirmed, compile_rules
    require_confirmed(form)
    if form.run_fields and not is_writing_form(form):
        raise ValueError('run_fields_unsupported')
    shape = form_shape(form)
    if is_writing_form(form):
        spec = writing_declarations(form)
        spec['system_prompt'] = assemble_body(form, author_text=author_text)
        spec['bundle_files'] = deepcopy(bundle_files)
        spec['tool_runtime_tools'] = (_normalized_draft_tools(spec) or {}).get('enabled_tools', [])
        candidate = dict(object_type='skill', display_name=form.name, description=form.purpose, skill_spec=spec,
            resources=deepcopy(resources), environment_requirements=[], open_questions=[])
        compile_rules(form, spec)
        # Questions asked at run time join after rule fields; only writing compiles them in this release.
        from app.services.run_fields import compile_form as compile_run_fields
        compile_run_fields(form, spec)
        blocking = validate_skill_candidate(candidate, inherited_bundle=inherited_bundle)
        if blocking:
            raise ValueError('candidate_invalid: ' + '; '.join(blocking))
        return candidate
    if form.processing == 'document':
        from app.services.skill_brief import document_section_candidate
        candidate = document_section_candidate(assemble_body(form, author_text=author_text), resources=resources)
        candidate.update(display_name=form.name, description=form.purpose)
        # The confirmed shape only fixes the columns here (document_columns); each section's own
        # structured table is already the author's columns, so nothing is arranged per section.
        candidate['skill_spec']['bundle_files'] += deepcopy(bundle_files)
        compile_rules(form, candidate['skill_spec'])
        blocking = validate_skill_candidate(candidate, inherited_bundle=inherited_bundle)
        if blocking:
            raise ValueError('candidate_invalid: ' + '; '.join(blocking))
        return candidate
    use_checker = confirmed_checklist is None and form.processing == 'table' and authoring_enabled()
    body_text = author_text
    execution_checks = checks
    if confirmed_checklist is not None:
        from app.services.authoring_workspace_table import effective_author_text, effective_checks
        body_text = effective_author_text(author_text, confirmed_checklist)
        execution_checks = effective_checks(checks, confirmed_checklist, author_text)
    spec = dict(runtime_mode='deep_agent', execution_protocol='tool_runtime_v1', system_prompt=assemble_body(form, author_text=body_text),
                evidence_required=True, bundle_files=deepcopy(bundle_files), tool_runtime_tools=['search_skill_kb'])
    spec['input_schema'] = form_input_schema(form)
    if form.operation:
        spec['external_operations'] = [form.operation.model_dump()]
    if form.processing == 'encounter':
        template = resolve_template(dict(id='check_one_record', version=1, variant=form.record_variant))
        spec.update(template=template.reference(), material_plan=template.default_plan(),
                    output_schema=template.catalog(privileged=True)['output_schema'])
    else:
        if form.processing != 'table':
            contract = dict(kind='text', description=form.output)
        elif use_checker:
            contract = check_runner_declaration(checks, source_text=form.checks)
        else:
            from app.services.check_items_contract import table_declaration
            contract = table_declaration(execution_checks, description=form.output.strip() or '逐项检查结果')
            # Explicit version opt-in; saved/preserved versions never acquire it
            # merely by being loaded after this release.
            if not form.basis_file_ids and not resources and not any(a.role == 'reference' for a in form.assets):
                from app.services.skill_rule_basis_service import SKILL_RULE_BASIS, SKILL_RULE_BASIS_V2, AUTHOR_CHECKS_PATH, author_check_rules
                if any(f['path'] == AUTHOR_CHECKS_PATH for f in spec['bundle_files']):
                    raise ValueError('skill_rule_original_path_conflict')
                from app.services.authoring_workspace_table import judgment_source_text

                rule_text = (judgment_source_text(author_text, confirmed_checklist)
                             if confirmed_checklist is not None else form.checks)
                spec['local_rules'] = author_check_rules(execution_checks, rule_text)
                spec['bundle_files'].append(dict(path=AUTHOR_CHECKS_PATH, content=rule_text))
                contract['skill_rule_basis'] = (SKILL_RULE_BASIS_V2
                    if any(c.get('supplemental_source_quotes') for c in execution_checks) else SKILL_RULE_BASIS)
        spec['output_schema'] = _output_schema(dict(input_schema=spec['input_schema'], output_schema=dict(result_contract=contract)))
    from app.services.result_display import normalize_display, is_check_contract
    contract = spec['output_schema']['result_contract']
    # Explicit check instructions on material prose also opt into the presentation policy.
    if form.checks.strip() and not is_check_contract(contract) and (shape is None or shape.conclusion is not None):
        contract['display'] = {}
    if is_check_contract(contract):
        normalize_display(contract)
        if form.show_normal_items or (shape and shape.show == 'all'):
            contract['display']['counts'].remove('no_concern')
            contract['display']['shown'].append('no_concern')
    if use_checker:
        spec['check_runner'] = {'version': 1}
    if confirmed_checklist is not None:
        from app.services.authoring_workspace_table import POLICY_KEY
        spec['output_schema'][POLICY_KEY] = deepcopy(confirmed_checklist['policy'])
        contract['display']['labels'] = deepcopy(confirmed_checklist['labels'])
    # Label and interaction data are generic tools: a material (a discharge list, a prescription text) may
    # need them as much as a table row or a record; the model calls them only when the work needs them.
    if form.processing in ('table', 'encounter', 'material'):
        from app.services.tool_runtime.reference_data_tools import DRUG_INTERACTION_TOOL, DRUG_LABEL_TOOL
        spec['tool_runtime_tools'] += [DRUG_INTERACTION_TOOL, DRUG_LABEL_TOOL]
    spec['tool_runtime_tools'] = (_normalized_draft_tools(spec) or {}).get('enabled_tools', [])
    if shape:
        spec['output_schema']['author_shape'] = shape.model_dump()
    if workspace_material is not None:
        from app.services.workspace_material_binding import provider

        adapter, declaration = provider(None, saved_declaration=workspace_material)
        adapter.compile_candidate(spec, declaration)
    candidate = dict(object_type='skill', display_name=form.name, description=form.purpose, skill_spec=spec,
                     resources=deepcopy(resources), environment_requirements=[], open_questions=[])
    compile_rules(form, candidate['skill_spec'])
    blocking = validate_skill_candidate(candidate, inherited_bundle=inherited_bundle)
    if blocking:
        raise ValueError('candidate_invalid: ' + '; '.join(blocking))
    return candidate


def form_candidate_hash(candidate: dict) -> str:
    # Exclude only live resource projections; every prose/config/file byte is bound.
    keys = ('display_name', 'description', 'skill_spec', 'environment_requirements')
    if candidate.get('workflow_spec') is not None:
        keys += ('workflow_spec',)
    return digest({k: candidate.get(k) for k in keys})


def validate_form_source(session: dict, candidate: dict) -> list[str]:
    source = session.get('form_source')
    if not source:
        return []
    if source.get('authoring_flow') == 'questions_v1' or source.get('authoring_questions'):
        return ['questionnaire_runtime_not_open']
    if not source.get('confirmed'):
        return ['form_review_required']
    if source.get('prepared_asset_digest') and source['prepared_asset_digest'] != (session.get('bundle_asset_state') or {}).get('prepared_asset_digest'):
        return ['form_source_changed']
    if source.get('candidate_hash') != form_candidate_hash(candidate):
        return ['form_source_changed']
    return []


def behavior_meta(meta):
    """The authoring markers run/publish behaviour is decided by.

    A form edit that kept an earlier version's runtime behaves exactly like that
    version: no form provenance and the earlier version's authoring schema.
    Provenance readers (editor routing, replay lookup) keep reading the raw meta.
    """
    source = meta.get('form_source') if isinstance(meta, dict) else None
    kept = source.get('preserved_runtime') if isinstance(source, dict) else None
    if not isinstance(kept, dict):
        return meta
    result = {k: v for k, v in meta.items() if k not in ('form_source', 'schema_version')}
    if kept.get('schema_version'):
        result['schema_version'] = kept['schema_version']
    return result
