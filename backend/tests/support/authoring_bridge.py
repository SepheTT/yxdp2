"""Two authored B1 examples, intentionally outside platform implementation."""
from copy import deepcopy
from app.services.authoring_light import DEFAULTS


def answers(domain):
    a=deepcopy(DEFAULTS)
    if domain=='medication':
        labels=['使用依据','使用时长']
        a['C2'].update(range='本次住院中选定名称的每条用药记录。',unit='每条原始用药记录独立给结果；其他用药可作背景。')
        methods=['按作者绑定资料中的适用条件核对，不从摘要反推已经实施。','按实际已发生记录和作者给定资料核对时长，未实施计划单独说明。']
        a['C4'].update(facts='用药原行证明实际记录；病程中的肯定、否定和更正均需保留，其他用药只作背景。',overview='limited',limit='概括性病程不能单独证明已实施。')
        a['C7'].update(mode='yes',evidence='原始用药记录与病程中的明确日期。',enough='只按可核对的时间比较；日期不明按信息不足处理。')
        a['C8'].update(mode='combined',rule='结合同一病历其他记录理解背景，每条用药仍独立给结果。')
    else:
        labels=['记录内标准比对','结果与单位完整性']
        a['C2'].update(range='病历中已选类别的每条检验原始条目。',unit='每条已提供结果的原始条目独立给结果，不合并多测次。')
        methods=['只比较本条结果与本条记载标准；没有标准不能套用其他样例的范围。','核对本条的文本或数值结果、单位和所给标准是否足以比较；单位不一致按信息不足处理。']
        a['C4'].update(facts='使用检验原始条目中的结果、单位与本条标准；概括说明不代替实际结果。',overview='unused')
        a['C7']['mode']='no'
        a['C8']['mode']='independent'
    a['C1']['aspects']=[dict(id='aspect:'+str(i),label=label) for i,label in enumerate(labels)]
    a['C3']['standards']=[dict(aspect_id='aspect:'+str(i),mode='input' if domain=='laboratory' else 'own',parts=[],file_ids=[],method=method,note='') for i,method in enumerate(methods)]
    a['C5']['mode']='partial';a['C5']['aspect_ids']=['aspect:0']
    a['C6']['mode']='exclude'
    a['C10'].update(labels=[dict(id='ok',word='符合本项要求',meaning='本项有足够证据符合所写标准。'),dict(id='issue',word='需要处理',meaning='本项已有证据不符合所写标准。'),dict(id='manual',word='资料不足',meaning='本项不足以形成确定判断。')],limit='只说明本次明确范围和所选方面，不代表总体专业结论。')
    a['C9'].update(aspect_ids=['aspect:0','aspect:1'],common=dict(mode='uncertain',label_id='manual',condition='明确说明缺少什么，不默认正常。',ref=''),diffs=[])
    return a


def capabilities():
    return dict(version='synthetic-source-descriptor/v1',sources=[
        dict(id='orders',label='用药记录',data_types=['SYNTHETIC_ORDER'],name_field='name',object_unit='source_row',unit_label='原始用药记录'),
        dict(id='results',label='检验条目',data_types=['SYNTHETIC_RESULT'],name_field='item',object_unit='source_row',unit_label='检验原始条目')],
        narrative_scope=dict(version='synthetic-narrative/v1',document_types=['合成病程文字']),
        packet_runtime=dict(model='synthetic-approved-runtime',temperature=0.0,top_p=1.0,thinking='disabled',max_tokens=2048,concurrency=1,total_token_limit=16000))


def candidate(domain='medication'):
    from tests.unit.test_authoring_runtime_bridge import checkpoint, confirmation
    from app.services.authoring_runtime_bridge import compile_bridge
    cp = checkpoint(domain)
    return compile_bridge(cp, confirmation(cp, domain), capabilities(), name='synthetic-' + domain)['candidate']
