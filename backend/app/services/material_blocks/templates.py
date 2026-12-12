"""Code-owned check-one-record skeletons; no alternate fetcher or publish gate."""
from copy import deepcopy
from dataclasses import dataclass
from app.services.material_blocks.run_budget import LIMITS

# Keep trial until real acceptance; changing defaults never backfills stored plans.
CHECK_ONE_RECORD_STATUS = 'trial'
ORDER_GUIDANCE = '先写的材料优先保留；材料太多时，从最后一块开始减少。'
TOPICS_JUDGEMENT = '先列出最多三个要查的指南主题，系统查好后一次交报告；不能调用工具，没有依据写“依据未核实”。'
SKILL_LOOP_JUDGEMENT = '系统准备默认材料包；缺材料时在同一工具循环内按页补读本次病历、查询绑定依据。预算到限交已有结果，未读和未查项目明确留下状态。'
MEDICATION_TOPIC_QUERY = '用药检查 指南 适应证 给药时机 疗程'
JUDGEMENT = (
    '只检查这次交付的材料，先看完整程度、质量和缺口；冲突并列，不替原病历作决定。',
    '按专业要点逐项检查；系统核对来源和覆盖，不代表临床判断正确。',
    TOPICS_JUDGEMENT,
    '按系统报告填事实ID和原文引用，原文、页码由系统补齐，临床提示待药师审核。',
    '系统要求停止时交当前报告；未检查项目写清原因，不能说成“无明显问题”。',
)
SKILL_LOOP_INSTRUCTIONS = tuple(SKILL_LOOP_JUDGEMENT if s == TOPICS_JUDGEMENT else s for s in JUDGEMENT)
INPUT = {'fields': [
    {'key':'encounter', 'label':'一次就诊', 'type':'encounter', 'required':True},
    {'key':'focus_scope', 'label':'关注范围', 'type':'textarea', 'required':False},
]}
REPORT = {'fields': [], 'result_contract': {'kind':'patient_record_report',
    'description':'系统核对事实来源和逐项检查台账，所有临床提示待药师审核。', 'required_keys':[]}}


def declaration(key, block, **params):
    return dict(key=key, block=block, version=1, params=params)


def facts_enabled():
    from app.services.patient_record_facts_storage import facts_enabled as enabled
    return enabled()


# Classification paused: defaults read originals only, so new records can run.
ADMISSION_ORIGINAL = declaration('admission', 'record.original_pages', document_types=['入院记录'], max_packages=1)
ORIGINAL_ONLY_DESCRIPTION = '系统先给出入院记录原文，其余原文由模型按需读取'


@dataclass(frozen=True)
class Template:
    variant: str
    label: str
    full_ledger_mode: str
    full_blocks: tuple
    full_description: str
    when_to_use: str
    when_not_to_use: str
    example: str
    profiles: dict = None
    paused_blocks: tuple = (ADMISSION_ORIGINAL,)
    paused_description: str = ORIGINAL_ONLY_DESCRIPTION + '。'
    id: str = 'check_one_record'
    version: int = 1

    # Effective values: identical to the classification-backed skeleton unless paused.
    @property
    def ledger_mode(self):
        return self.full_ledger_mode if facts_enabled() else 'not_applicable'

    @property
    def blocks(self):
        return self.full_blocks if facts_enabled() else self.paused_blocks

    @property
    def description(self):
        return self.full_description if facts_enabled() else self.paused_description

    def reference(self):
        return dict(id=self.id, version=self.version, variant=self.variant)

    def default_plan(self):
        plan = deepcopy(dict(schema_version='material_plan_v1', blocks=list(self.blocks),
            profiles=self.profiles or {}, ledger_mode=self.ledger_mode, limits=LIMITS))
        if self.variant == 'medication_review' and self.ledger_mode == 'medication_entries':
            plan['medication_kb_lookup'] = True
        return plan

    def catalog(self, *, privileged=False):
        return dict(**self.reference(), label=self.label, status=CHECK_ONE_RECORD_STATUS,
            available=CHECK_ONE_RECORD_STATUS == 'accepted' or privileged,
            description=self.description, when_to_use=self.when_to_use,
            when_not_to_use=self.when_not_to_use, example=self.example,
            order_guidance=ORDER_GUIDANCE, input_schema=deepcopy(INPUT), output_schema=deepcopy(REPORT),
            judgement_instructions=list(SKILL_LOOP_INSTRUCTIONS), limits=dict(LIMITS),
            default_material_plan=self.default_plan(), ledger_mode=self.ledger_mode,
            acceptance='real_acceptance_pending_L7')


TEMPLATES = (
    Template('medication_review', '检查一份病历：用药检查', 'medication_entries', (
        declaration('medications', 'record.medications', partitions=['order','discharge_medication']),
        declaration('basics', 'record.basics', names=['年龄','性别','体重','过敏']),
        declaration('diagnoses', 'record.diagnoses'),
        declaration('procedures', 'record.procedures'),
        declaration('labs', 'record.key_labs', profile='medication_review_core', focus={'input_ref':'focus_scope'}),
        declaration('math', 'compute.medication_math'),
        declaration('guidelines', 'knowledge.topic_search', queries=[MEDICATION_TOPIC_QUERY],
                    focus_ref={'input_ref':'focus_scope'}, max_queries=1, top_k=3),
    ), '系统先备好一次就诊的用药、基本信息、诊断、手术和检验，算好用药时长和每公斤剂量，按药名和草稿中声明的关注主题查已绑定资料，最后按你填写的专业要点检查。',
       '逐药检查一次就诊的医嘱和出院带药。', '不用于多位病人、医保费用或自动判定治疗对错。',
       '选择一次住院就诊，检查剂量和疗程；需要指定页原文时，把它放在最后。',
       {'medication_review_core':['肌酐','尿素','肾小球','ALT','AST','转氨酶','钾','钠','血常规','CRP','培养']},
       (ADMISSION_ORIGINAL, declaration('guidelines', 'knowledge.topic_search', queries=[MEDICATION_TOPIC_QUERY],
                    focus_ref={'input_ref':'focus_scope'}, max_queries=1, top_k=3)),
       ORIGINAL_ONLY_DESCRIPTION + '，按草稿中声明的关注主题查已绑定资料，最后按你填写的专业要点检查。'),
    Template('general_record_check', '检查一份病历：通用病历检查', 'not_applicable', (
        declaration('basics', 'record.basics'), declaration('diagnoses', 'record.diagnoses'),
    ), '系统先备好一次就诊的基本信息和诊断，你可添加目录中需要的材料，再填写检查要点；没有用药台账。',
       '核对不同文书的记载或指定检验是否有记录。', '不用于逐药检查或自动判定临床正确。',
       '比较入院与出院诊断，添加手术和指定页原文，提示字面差异或缺时间。'),
)


def resolve_template(reference):
    if not isinstance(reference, dict) or set(reference) - {'id','version','variant'}:
        raise ValueError('material_template_invalid:shape')
    if type(reference.get('version')) is not int:
        raise ValueError('material_template_invalid:version')
    variant = reference.get('variant', 'medication_review')
    for template in TEMPLATES:
        if (reference.get('id'), reference['version'], variant) == (template.id, template.version, template.variant):
            return template
    raise ValueError('material_template_invalid:unknown_template_or_version')


def assert_template_selection(config, *, privileged):
    from app.services.runtime_capability_catalog_service import assert_packet_v2_catalog_selection
    if assert_packet_v2_catalog_selection(config, privileged=privileged):
        return
    if config.get('material_plan') is not None and config.get('template') is None and not privileged:
        raise ValueError('material_blocks_trial_admin_required')
    if config.get('template') is not None:
        template = resolve_template(config['template'])
        if not privileged:
            from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog
            catalog = build_runtime_capability_catalog(role='member', include_resources=False)
            if not any(t.get('catalog_entry_ref') == dict(id='template.' + template.id,
                    version=template.version, variant=template.variant) and t.get('selectable')
                    for t in catalog['templates']):
                raise ValueError('material_template_trial_admin_required')


def normalize_material_config(config, input_schema, *, runtime_mode='deep_agent', execution_protocol='tool_runtime_v1', authoring=False, new_version=False):
    """Both package and Studio persist this exact declaration via skill_service."""
    from app.services.material_blocks.contracts import validate_plan
    result = deepcopy(config or {})
    from app.services.per_check_packet_contract import PacketExecution, LocalRule, ObjectScope
    if 'object_scope' in result:
        ObjectScope.model_validate(result['object_scope'])
    if 'packet_execution' in result:
        PacketExecution.model_validate(result['packet_execution'])
    if 'shared_instructions' in result and not isinstance(result['shared_instructions'], str):
        raise ValueError('packet_shared_instructions_invalid')
    if 'local_rules' in result:
        if not isinstance(result['local_rules'], list):
            raise ValueError('packet_local_rules_invalid')
        for rule in result['local_rules']:
            LocalRule.model_validate(rule)
    reference = result.get('template')
    template = resolve_template(reference) if reference is not None else None
    if template:
        from app.services.run_fields import is_asked_field
        # Author-declared run-time questions sit beside the skeleton and never feed the material plan.
        fields = {f.get('key'):f for f in input_schema.get('fields', []) if not is_asked_field(f)}
        if fields.get('encounter', {}).get('type') != 'encounter' or fields['encounter'].get('required') is not True:
            raise ValueError('material_template_invalid:encounter_skeleton')
        if set(fields) - {'encounter','focus_scope'} or ('focus_scope' in fields and
                (fields['focus_scope'].get('type') not in ('text','string','textarea') or fields['focus_scope'].get('required') is True)):
            raise ValueError('material_template_invalid:input_skeleton')
        result['template'] = template.reference()
    plan = result.get('material_plan')
    if template and plan is None:
        plan = template.default_plan()
    if authoring and template and template.variant == 'medication_review' and isinstance(plan, dict):
        # Generated candidates may copy the block list but omit the flag. Only
        # new authoring candidates inherit it; stored versions stay unchanged.
        # The flag requires a medication ledger, which a paused skeleton lacks.
        if template.ledger_mode == 'medication_entries':
            plan.setdefault('medication_kb_lookup', True)
        blocks = plan.get('blocks')
        if isinstance(blocks, list) and not any(isinstance(b, dict) and b.get('block') == 'knowledge.topic_search' for b in blocks):
            # Reuse the declarative host query owner; do not depend on the model
            # returning a topic list instead of jumping straight to a report.
            topic = deepcopy(template.blocks[-1])
            keys = {b.get('key') for b in blocks if isinstance(b, dict)}
            while topic['key'] in keys:
                topic['key'] += '_topic'
            if 'focus_scope' not in {f.get('key') for f in input_schema.get('fields', [])}:
                topic['params'].pop('focus_ref')
            blocks.append(topic)
    if plan is not None:
        plan = validate_plan(plan, input_schema, runtime_mode=runtime_mode, execution_protocol=execution_protocol)
        # Paused skeletons are original-only; versions saved with the classification
        # skeleton stay valid and still run wherever published facts exist.
        if template and plan['ledger_mode'] not in {template.ledger_mode, template.full_ledger_mode}:
            raise ValueError('material_template_invalid:ledger_mode_fixed')
        # LIMITS is the host ceiling for every template and free declaration.
        result['material_plan'] = plan
    # Host-owned version boundary. Read/validation of historical versions does
    # not upgrade them; every newly saved encounter version uses the skill loop.
    if new_version or authoring:
        if any(f.get('type') == 'encounter' for f in input_schema.get('fields', [])):
            marker = result.get('record_reading_contract')
            if marker == 'legacy':
                marker = None  # Preserve the pre-existing save compatibility value.
            if marker not in (None, 'skill_loop_v1', 'bound_document_v1', 'bound_document_items_v1', 'bound_document_items_per_object_v1'):
                raise ValueError('unsupported_record_reading_contract')
            result['record_reading_contract'] = marker or 'skill_loop_v1'
        else:
            result.pop('record_reading_contract', None)
    return result
