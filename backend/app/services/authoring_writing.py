"""Writing form projection and the explicit, temporary entry integration boundary.

This module does not validate the writing runtime. That owner has not landed on
main: material_plan.reading_scope and the complete writing declaration still
need its validator. Keeping a draft or confirming its content never opens runs.
"""
from copy import deepcopy

from app.schemas.author_shape import confirmed_shape

WRITING_FIELDS = ('creation_intent', 'record_reading_contract', 'writing_section_requirements')
NOT_READY = 'form_writing_runtime_not_ready'
NOT_READY_MESSAGE = '成文要求已保留；整份病历写作的核对能力尚未接通，暂时不能生成技能或试跑。'


def is_writing_form(form) -> bool:
    intent = getattr(form, 'creation_intent', None)
    return intent is not None and intent.kind == 'writing'


def has_writing_data(value: dict) -> bool:
    intent = value.get('creation_intent')
    plan = value.get('material_plan') or {}
    scope = plan.get('reading_scope') if isinstance(plan, dict) else None
    return ((isinstance(intent, dict) and intent.get('kind') == 'writing')
        or value.get('writing_section_requirements') is not None
        or (isinstance(scope, dict) and scope.get('mode') == 'full_bound_source'))


def writing_entry_block_code(value: dict) -> str | None:
    intent = value.get('creation_intent')
    if isinstance(intent, dict) and intent.get('kind') == 'clarify':
        return 'writing_intent_required'
    return NOT_READY if has_writing_data(value) else None


def require_writing_entry_closed(spec: dict) -> None:
    # Deliberate stage lock, not an import/feature probe. Integrating the actual
    # validator and accepting its evidence is a separate, reviewed change.
    code = writing_entry_block_code(spec)
    if code:
        raise ValueError(code)


def writing_form_issue(form, *, require_confirmation=True) -> str | None:
    if not is_writing_form(form):
        return 'writing_intent_required' if (form.writing_section_requirements is not None
            or (form.creation_intent is not None and form.creation_intent.kind == 'clarify')) else None
    if form.processing != 'encounter' or form.operation is not None or form.body is not None:
        return 'writing_one_bound_record_required'
    shape = form.author_shape
    if shape is None or shape.kind != 'sections' or shape.show != 'all' or shape.conclusion is not None or any(not s.cited for s in shape.sections):
        return 'writing_sections_shape_required'
    requirements = form.writing_section_requirements or {}
    if set(requirements) != {s.key for s in shape.sections} or any(not value.strip() for value in requirements.values()):
        return 'writing_section_requirements_invalid'
    if require_confirmation and confirmed_shape(shape, form.author_shape_confirmation, form.output, form.batch_report) is None:
        return 'form_shape_unconfirmed'
    return None


def require_writing_form(form, *, require_confirmation=True) -> None:
    code = writing_form_issue(form, require_confirmation=require_confirmation)
    if code:
        raise ValueError(code)


def writing_declarations(form) -> dict:
    """Pure reviewed projection, NOT an accepted candidate or runtime validator.

    Integration TODO: after yaoli's owner lands, validate the complete spec with
    that owner and ordinary candidate validation before removing stage locks.
    Never omit reading_scope to make today's material validator accept it.
    """
    require_writing_form(form)
    if not is_writing_form(form):
        raise ValueError('writing_intent_required')
    from app.services.material_blocks.templates import resolve_template
    from app.services.authoring_form_assembler import assemble_body
    template = resolve_template(dict(id='check_one_record', version=1, variant='general_record_check'))
    plan = template.default_plan()
    plan.update(reading_scope=dict(mode='full_bound_source'), ledger_mode='not_applicable')
    catalog = template.catalog(privileged=True)
    output = deepcopy(catalog['output_schema'])
    output['result_contract']['description'] = form.output
    output['author_shape'] = form.author_shape.model_dump()
    return dict(runtime_mode='deep_agent', execution_protocol='tool_runtime_v1', evidence_required=True,
        input_schema=deepcopy(catalog['input_schema']), output_schema=output, system_prompt=assemble_body(form),
        tool_runtime_tools=['search_skill_kb', 'check_drug_interactions', 'read_drug_label'], bundle_files=[],
        creation_intent=dict(kind='writing'), record_reading_contract='bound_document_v1',
        writing_section_requirements=deepcopy(form.writing_section_requirements),
        template=template.reference(), material_plan=plan)


def retained_shape_confirmation(old, new):
    """Public PUT may retain an unchanged receipt, never invent a new one."""
    if old is None or old.author_shape_confirmation is None:
        return None
    if has_writing_data(old.model_dump()) or has_writing_data(new.model_dump()):
        keys = ('name', 'purpose', 'input', 'basis', 'notes', 'basis_file_ids', 'assets', 'authoring_entry',
                'creation_intent', 'writing_section_requirements', 'checks', 'steps', 'operation', 'processing')
        before, after = old.model_dump(), new.model_dump()
        if any(before.get(key) != after.get(key) for key in keys):
            return None
    shape = confirmed_shape(new.author_shape, old.author_shape_confirmation, new.output, new.batch_report)
    return old.author_shape_confirmation if shape is not None else None
