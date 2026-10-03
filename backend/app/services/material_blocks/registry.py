"""Definitions bind executor, budgets and catalog projection in one place."""
from dataclasses import dataclass
from app.services.material_blocks.assembly import assemble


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

    def catalog(self):
        from app.services.material_blocks.templates import CHECK_ONE_RECORD_STATUS
        return dict(id=self.id, version=self.version, label=self.label,
            category='knowledge' if self.id.startswith('knowledge.') else 'material',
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
DEFINITIONS = (
    Block('record.medications', '用药清单', 24000,
        ('patient_record_medication_list', 'patient_record_read_original'),
        schema(dict(partitions={'type':'array','items':{'enum':['order','discharge_medication']},'uniqueItems':True,'minItems':1},
                    include_reference_summary={'type':'boolean'}, focus=STR)),
        '备好医嘱和出院带药，保留分组、质量、原文和未交付数量。', '逐药检查剂量、时机与疗程。',
        '收费、麻醉叙述不代表完整医嘱；附件用药不能并入台账。', '检查本次就诊全部医嘱与出院带药。'),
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
                        start_unit_id=STR,end_unit_id=STR,unit_id=STR))},
                    document_types=TERMS, max_packages={'type':'integer','minimum':1,'maximum':2})),
        '取指定页或同页单元范围，交实际区间和续读缺口。', '核对文书原文或关键歧义。',
        '不能默认通读全文。', '取第3页的手术记录。'),
    Block('knowledge.topic_search', '按主题查知识库', 6000, ('search_skill_kb',),
        schema(dict(queries={'type':'array','items':{'type':'string','minLength':1,'maxLength':300},'minItems':1,'maxItems':10},
                    drug_names_ref={'type':'array','items':STR}, focus_ref=STR,
                    max_queries={'type':'integer','minimum':1,'maximum':3},top_k={'type':'integer','minimum':1,'maximum':3})),
        '按声明主题检索已绑定可读参考资料，只交可见短原文。', '寻找指南或说明书依据。',
        '不能证明患者事实，parent_context 不能引用。', '查围手术期预防给药时机，最多3条。',
        input_type='readable_bound_references'),
)
BLOCKS = {block.id: block for block in DEFINITIONS}
