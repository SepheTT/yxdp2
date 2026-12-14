"""Form confirmation and projection into the writing runtime's declaration."""
from copy import deepcopy

from app.schemas.author_shape import confirmed_shape
from app.schemas.authoring_writing import WRITING_FIELDS as WRITING_FIELDS, writing_confirmation_inputs


def is_writing_form(form) -> bool:
    intent = getattr(form, 'creation_intent', None)
    return intent is not None and intent.kind == 'writing'


def has_writing_data(value: dict) -> bool:
    from app.services.material_blocks.record_writing import has_declaration
    return has_declaration(_version(value))


def _version(spec: dict) -> dict:
    return dict(spec, skill_config=spec)


def writing_entry_block_code(value: dict) -> str | None:
    intent = value.get('creation_intent')
    if isinstance(intent, dict) and intent.get('kind') == 'clarify':
        return 'writing_intent_required'
    from app.services.material_blocks.record_writing import declaration
    try:
        declaration(_version(value), complete=True)
    except ValueError as exc:
        return str(exc)
    return None


def require_writing_declaration(spec: dict) -> None:
    code = writing_entry_block_code(spec)
    if code:
        raise ValueError(code)


def writing_form_issue(form, *, require_confirmation=True) -> str | None:
    if not is_writing_form(form):
        return 'writing_intent_required' if (form.writing_section_requirements is not None
            or form.writing_section_source_priorities or form.writing_section_date_slices
            or (form.creation_intent is not None and form.creation_intent.kind == 'clarify')) else None
    if form.processing != 'encounter' or form.operation is not None or form.body is not None:
        return 'writing_one_bound_record_required'
    shape = form.author_shape
    code = writing_entry_block_code(_project(form))
    if code:
        return code
    if require_confirmation and confirmed_shape(shape, form.author_shape_confirmation, form.output, form.batch_report,
            **writing_confirmation_inputs(form)) is None:
        return 'form_shape_unconfirmed'
    return None


def require_writing_form(form, *, require_confirmation=True) -> None:
    code = writing_form_issue(form, require_confirmation=require_confirmation)
    if code:
        raise ValueError(code)


def writing_declarations(form) -> dict:
    """Project only author-confirmed content; the runtime owns acceptance."""
    require_writing_form(form)
    if not is_writing_form(form):
        raise ValueError('writing_intent_required')
    spec = _project(form)
    require_writing_declaration(spec)
    return spec


def _project(form) -> dict:
    from app.services.material_blocks.templates import resolve_template
    from app.services.authoring_form_assembler import assemble_body
    template = resolve_template(dict(id='check_one_record', version=1, variant='general_record_check'))
    plan = template.default_plan()
    # The bound-source reader owns material delivery for writing.
    plan.update(blocks=[], reading_scope=dict(mode='full_bound_source'), ledger_mode='not_applicable')
    catalog = template.catalog(privileged=True)
    output = deepcopy(catalog['output_schema'])
    output['result_contract']['description'] = form.output
    output['author_shape'] = form.author_shape.model_dump() if form.author_shape else None
    spec = dict(runtime_mode='deep_agent', execution_protocol='tool_runtime_v1', evidence_required=True,
        input_schema=deepcopy(catalog['input_schema']), output_schema=output, system_prompt=assemble_body(form),
        tool_runtime_tools=['search_skill_kb', 'check_drug_interactions', 'read_drug_label'], bundle_files=[],
        creation_intent=dict(kind='writing'), record_reading_contract='bound_document_v1',
        writing_section_requirements=deepcopy(form.writing_section_requirements),
        template=template.reference(), material_plan=plan)
    if form.writing_section_source_priorities:
        spec['writing_section_source_priorities'] = deepcopy(form.writing_section_source_priorities)
    if form.writing_section_date_slices:
        spec['writing_section_date_slices'] = deepcopy(form.writing_section_date_slices)
    return spec


def retained_shape_confirmation(old, new):
    """Public PUT may retain an unchanged receipt, never invent a new one."""
    if old is None or old.author_shape_confirmation is None:
        return None
    if has_writing_data(old.model_dump()) or has_writing_data(new.model_dump()):
        keys = ('name', 'purpose', 'input', 'basis', 'notes', 'basis_file_ids', 'assets', 'authoring_entry',
                'creation_intent', 'writing_section_requirements', 'writing_section_source_priorities',
                'writing_section_date_slices',
                'checks', 'steps', 'operation', 'processing')
        before, after = old.model_dump(), new.model_dump()
        if any(before.get(key) != after.get(key) for key in keys):
            return None
    shape = confirmed_shape(new.author_shape, old.author_shape_confirmation, new.output, new.batch_report,
        **writing_confirmation_inputs(new))
    return old.author_shape_confirmation if shape is not None else None
