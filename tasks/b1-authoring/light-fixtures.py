"""Authored synthetic creation requirements. Not business defaults or runtime rules."""
from copy import deepcopy
from app.services import authoring_light as light


def answers():
    result = deepcopy(light.DEFAULTS)
    result['C1']['aspects'] = [dict(id='aspect-a', label='作者指定的方面甲'), dict(id='aspect-b', label='作者指定的方面乙')]
    result['C2'].update(range='仅检查本次提供且明确列入的记录。', unit='每项作者登记的对象分别判断。', note='不同任务分别保留。')
    result['C3']['standards'] = [dict(aspect_id=aid, mode='own', parts=[], file_ids=[],
        method='作者要求：仅核对对象原文是否满足作者给出的要求；不补造未记载事实。', note='') for aid in ('aspect-a', 'aspect-b')]
    result['C4'].update(facts='对象原始记录用于确认其已记载事实；摘要仅证明摘要自身的说法。', overview='limited', limit='摘要不能代替对象的实际事实记录。')
    result['C5']['mode'] = 'all'
    result['C6']['mode'] = 'exclude'
    result['C7']['mode'] = 'no'
    result['C8']['mode'] = 'independent'
    result['C10'].update(labels=[dict(id='label-a', word='作者用词甲', meaning='仅表示本项符合作者明确列出的要求。'),
                               dict(id='label-b', word='作者用词乙', meaning='表示已有事实不足以形成确定结论。')], limit='不代表本次范围以外的其他判断。')
    result['C9'].update(aspect_ids=['aspect-a','aspect-b'], common=dict(mode='uncertain', label_id='label-b', condition='说明缺少什么；信息完整的其他对象继续核对。', ref=''), diffs=[])
    return result
