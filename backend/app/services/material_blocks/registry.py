"""Definitions bind executor, budgets and catalog projection in one place."""
from dataclasses import dataclass
from app.services.material_blocks.assembly import assemble
from app.services.material_blocks.compute import add_computations


def schema(properties):
    return dict(type='object', properties=properties, additionalProperties=False)

STR = {'type': 'string', 'maxLength': 300}
TERMS = {'type': 'array', 'items': {'type': 'string', 'minLength': 1, 'maxLength': 100}, 'maxItems': 30}
DATES = dict(date_from={'type': 'string', 'format': 'date'}, date_to={'type': 'string', 'format': 'date'})


@dataclass(frozen=True)
class Block:
    id: str
    label: str
    max_chars: int
    dependencies: tuple
    parameters: dict
    description: str
    when_to_use: str
    when_not_to_use: str
    example: str
    executor: object = assemble
    version: int = 1
    input_type: str = 'encounter'
    # Offline contracts qualify wiring only; L7 real-data acceptance is separate.
    acceptance: str = 'offline_contract; real_acceptance_pending_L7'
    # 'computation' blocks fetch nothing: they annotate earlier blocks' items.
    kind: str = 'material'
    # Block ids that must be declared before this one.
    requires: tuple = ()
    # One plain line for the model, added only when this block is declared, so the
    # shared host prompt stays free of domain wording.
    model_note: str = ''

    def catalog(self):
        from app.services.material_blocks.templates import CHECK_ONE_RECORD_STATUS
        return dict(id=self.id, version=self.version, label=self.label,
            category='computation' if self.kind == 'computation' else 'knowledge' if self.id.startswith('knowledge.') else 'material',
            requires_before=list(self.requires), model_note=self.model_note,
            input_type=self.input_type, parameters=self.parameters,
            output_shape=['items', 'coverage', 'gaps', 'source_refs', 'delivery'],
            max_chars=self.max_chars, tool_dependencies=list(self.dependencies),
            description=self.description, when_to_use=self.when_to_use,
            when_not_to_use=self.when_not_to_use, example=self.example,
            evidence_boundary='仅本运行实际交付的原文子范围可引用；导航字段与清单ID不是证据。',
            acceptance=self.acceptance, status=CHECK_ONE_RECORD_STATUS, order_guidance='先写的材料优先保留',
            ready=callable(self.executor), available=False,
            unavailable_reason='real_acceptance_pending_L7')


RECORD = ('patient_record_list_records', 'patient_record_read_original')
# An author who declares deliver_originals on record.original_pages asks for
# the selected pages' text in the first request, not navigation only. Only that
# declaration gets this larger cap; Block.max_chars and every other declaration
# keep their own. First-request admission still trims (skill_input).
DELIVER_ORIGINALS_MAX_CHARS = 96000
DELIVER_ORIGINALS_NOTE = ('默认不写：只给所选页的导航，模型按需读原文。只有判断必须逐行看到所选页全文时才写 true：'
    f'首轮直接送这些页的原文（本块上限升到 {DELIVER_ORIGINALS_MAX_CHARS} 字），首条明显变大、每轮输入成本随之上升；'
    '首条装不下时从末尾裁掉，未送的页与每页未读完的部分列为待读，由模型续读。')
DEFINITIONS = (
    Block('record.medications', '用药清单', 24000,
        ('patient_record_medication_list', 'patient_record_read_original'),
        schema(dict(partitions={'type':'array','items':{'enum':['order','discharge_medication']},'uniqueItems':True,'minItems':1},
                    include_reference_summary={'type':'boolean'}, focus=STR)),
        '医嘱和出院带药每个药品先交紧凑字段，再交原文；台账不适用须固定类别码和短理由，单列且不计已查/未查。', '逐药检查剂量、时机与疗程。',
        '收费、麻醉叙述不代表完整医嘱；附件用药不能并入台账。', '检查本次就诊全部医嘱与出院带药。',
        model_note='涉及剂量时，先在基本信息里找年龄、体重；材料里有就必须用，没有才写缺失。'
        '没有 record_refs 的用药条目只是台账导航：该条无原文，只能记台账，不能作为事实引用。'),
    Block('record.basics', '基本患者信息', 6000, RECORD,
        schema(dict(names=TERMS)), '取年龄、性别、体重、过敏信息，多时间值并列，缺失明示。',
        '特殊人群或按体重剂量检查。', '不能从生日推年龄，没取到过敏不等于无过敏。', '取年龄、性别、体重、过敏。'),
    Block('record.diagnoses', '诊断', 6000, RECORD, schema(dict(names=TERMS, **DATES)),
        '取诊断名称、类别、编码和疑似/否定/计划原文。', '核对用药理由或前后文书差异。',
        '不能代替疾病诊断或自动合成唯一诊断。', '列出入院与出院诊断及出处。'),
    Block('record.procedures', '操作与手术', 6000, RECORD, schema(dict(names=TERMS, **DATES)),
        '取手术/操作及记录时间，保留计划和已实施的原文。', '检查围术期时间。',
        '收费项目不能证明手术已完成，日期不等于精确时间。', '取手术名称、日期及缺失时间。'),
    Block('record.key_labs', '关键检验', 10000, RECORD,
        schema(dict(terms=TERMS, profile=STR, focus=STR, focus_areas={'type':'object','additionalProperties':TERMS},
                    abnormal_only={'type':'boolean'}, **DATES)),
        '先取指定项目词，再取标了异常的结果，再取其余检验，装满为止并写明剩余条数；保留单位、参考区间和重复测次。',
        '肝肾功能等重点项目随访，同时不漏其他相关检验。',
        '项目词只决定先后，不排除其他检验；不能猜同义词或用成人阈值自动判异常。', 'terms=[肌酐,尿素]，先列这两项的所有测次。'),
    Block('record.original_pages', '指定页原文', 16000, ('patient_record_read_original',),
        schema(dict(pages={'type':'array','items':{'type':'integer','minimum':1},'maxItems':30},
                    locations={'type':'array','maxItems':30,'items':schema(dict(page_no={'type':'integer','minimum':1},
                        start_unit_id=STR,end_unit_id=STR,unit_id=STR,record_document_id=STR))},
                    document_types=TERMS, max_packages={'type':'integer','minimum':1,'maximum':2},
                    deliver_originals={'type':'boolean', 'description': DELIVER_ORIGINALS_NOTE})),
        '取指定页或同页单元范围，交实际区间和续读缺口。', '核对文书原文或关键歧义。',
        '不能默认通读全文。', '取第3页的手术记录。'),
    Block('knowledge.topic_search', '按主题查知识库', 42000, ('search_skill_kb',),
        schema(dict(queries={'type':'array','items':{'type':'string','minLength':1,'maxLength':300},'minItems':1,'maxItems':10},
                    drug_names_ref={'type':'array','items':STR}, focus_ref=STR,
                    max_queries={'type':'integer','minimum':1,'maximum':3},top_k={'type':'integer','minimum':1,'maximum':3})),
        '按声明主题检索已绑定可读参考资料，只交可见短原文。', '寻找指南或说明书依据。',
        '不能证明患者事实，parent_context 不能引用。', '查围手术期预防给药时机，最多3条。',
        input_type='readable_bound_references'),
    Block('compute.medication_math', '用药时长与每公斤剂量', 2000, (), schema({}),
        '系统按本次用药清单和体重，算好每条医嘱用了多久、同一种药前后一共用了多久、单次和每日每公斤剂量，模型直接引用。',
        '检查疗程是否过长，或儿童、按体重给药的剂量。', '没有用药清单时不能用；只做算术，不判断剂量对不对。',
        '放在用药清单和基本信息后面：算出头孢噻肟钠前后共用 66.2 小时、单次 51.72 mg/kg。',
        executor=add_computations, kind='computation', requires=('record.medications',),
        model_note='时长和每公斤剂量照抄用药清单里的computed_facts，不要自己计算；fact_ids 为输入出处；missing 为缺失输入，不能猜。'),
)
BLOCKS = {block.id: block for block in DEFINITIONS}


def block_ceiling(block, params):
    if block.id == 'record.original_pages' and isinstance(params, dict) and params.get('deliver_originals') is True:
        return DELIVER_ORIGINALS_MAX_CHARS
    return block.max_chars


def block_budgets(block):
    """Catalog budgets: the default cap, plus the cap a deliver_originals declaration gets."""
    budgets = {'max_chars': block.max_chars}
    if block.id == 'record.original_pages':
        budgets['deliver_originals_max_chars'] = DELIVER_ORIGINALS_MAX_CHARS
    return budgets

FACT_TOOLS = frozenset(('patient_record_list_records', 'patient_record_medication_list'))


def plan_needs_facts(plan):
    """A medication ledger or any classification-backed block reads published facts."""
    return plan.get('ledger_mode') != 'not_applicable' or any(
        FACT_TOOLS.intersection(BLOCKS[declaration['block']].dependencies) for declaration in plan['blocks'])
