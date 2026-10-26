"""Registry of optional platform tool modules that check items may enable (check_runner/v1)."""
from app.services.check_runner.model import ToolSpec

# Each module declares what it needs; authors enable modules per check item and bind inputs to columns.
REGISTRY = {
    'drug_label': ToolSpec(
        name='drug_label', label='药品说明书查找',
        purpose='按名称查找说明书（本院已确认的优先，其次说明书数据包），取指定小节原文作为依据',
        inputs=(('name', '名称', True), ('route', '途径', False), ('spec', '规格', False),
                ('approval_number', '批准文号', False)),
        default_options={'sections': ['适应症', '用法用量', '禁忌', '药物相互作用']}),
    'drug_interaction_db': ToolSpec(
        name='drug_interaction_db', label='药物相互作用库核对',
        purpose='把同组内的条目两两在相互作用库中核对，给出每一对的核对状态',
        inputs=(('name', '名称', True),),
        default_options={}),
}

# Wording given to the model about unmatched pair records; owned by the module, not by the cells step.
PAIR_NOTICE = {
    'drug_interaction_db': '已查未收录不代表没有问题；名称未映射、库内无此条目、对照库未接入时不得据库判断，须写需人工或说明依据。',
}


def names():
    return tuple(REGISTRY)


def get(name):
    return REGISTRY[name]
