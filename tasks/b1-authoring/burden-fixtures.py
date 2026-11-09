"""Authored synthetic policy package for engineering acceptance, never a clinical standard.

The object registrations are the original 696/578 fixtures. Different answers and
late exceptions are declared here, not discovered or defaulted by platform code.
"""
from copy import deepcopy
from pathlib import Path
import runpy
from uuid import NAMESPACE_URL, uuid5

from app.schemas.authoring_questions import DraftAnswer
from app.services import authoring_questions as q, authoring_question_groups as groups

_original = runpy.run_path(str(Path(__file__).with_name('build-evidence.py')))

# These are explicit test-author answers to the generic prompts. They prove
# preservation and adoption, not business completeness or hospital approval.
TEXT = {
 'G1.aspects':'本合成稿按已登记方面分别核对，保留每方面自己的判断单位。',
 'G1.unit':'以本范围中具有明确身份的独立条目作为判断单位，汇总不替代逐项记录。',
 'G1.include':'仅纳入本格明确列出的合成对象与情形，不能由其他方面的范围推入。',
 'G1.exclude':'本格所列情形仍须登记去向；未能证明范围条件时不作运行排除。',
 'G1.boundary':'跨越任务边界的内容保留原范围与未核部分，不将边界外计划描述为已执行。',
 'G1.inventory':'对照本次完整登记清单逐项留下去向；没有应有清单时明确其覆盖限制。',
 'G2.facts':'只使用本方面明确登记的必要字段，字段与所属情形的对应关系逐项保留。',
 'G2.single':'本合成条件本身只支持其作者规定的判断，不推导未登记的其他前提。',
 'G2.combine':'条件关系依本格的原话说明保留，不由平台编译成可执行条件树。',
 'G2.premise':'本格适用前提须在对应对象上另有明确记载，概括描述不能代替所需事实。',
 'G2.purpose':'概括性说明只保留其原文，不能替代本方面逐字段的事实核对。',
 'G2.indeterminate':'范围或多个可能值保留原始限定，不擅自选择其中一个值。',
 'G3.roles':'来源只证明其实际记录的事实，不能把载体名称当作业务依据。',
 'G3.priority':'效力未明确的相反记载并列保留，交由本任务指定的责任方补充口径。',
 'G3.locator':'保留文件版本、条款或段落定位及原文，不能只留文件名。',
 'G3.context':'表头、脚注和备注按作者明确核对的作用范围连接，不扩大到其他条目。',
 'G3.verified':'识别或转录内容须能对回本条原文与上下文，未核准时不作确定事实。',
 'G3.time_role':'各时间字段只表达其登记名称对应的时点或区间，不相互替代。',
 'G3.window':'使用窗口由本格明确的字段与情形决定；不能把材料截止自动当作业务窗口。',
 'G3.time_precision':'精度或先后不明时原样保留不确定性，不补日期、不排列无法证明的先后。',
 'G3.cutoff':'材料截止以本次作者明确选定的材料版本为界，未登记时间时不补写时点。',
 'G3.late':'截止后补充材料作为后续版本进入，保留旧版使用范围及新增内容。',
 'G3.version_use':'各版本按其已确认的替代关系取用，替代未证明时保留冲突与出处。',
 'G4.identity':'身份必须由本任务登记的标识及其唯一范围证明，名称相近不算同一。',
 'G4.group':'仅在作者规定的配组属性均有证据时归组，关联不明的记录保持分开。',
 'G4.join':'跨行或跨页配对须能追到明确的关联证据，位置相邻不能单独证明配对。',
 'G4.duplicate':'已证明同源的重复载体共用事件身份，同时保留全部原始出处。',
 'G4.repeat':'再次发生或再次观察保留独立事件身份，不因对象相同而去重。',
 'G4.uncertain_duplicate':'无法证明重复时逐条保留并标明身份疑问，不隐含扣减覆盖分母。',
 'G4.level':'组合与分项分别保留所属层级，不能把同一层级重复计作独立结论。',
 'G4.count':'计数说明包含层级、状态及未决身份，不以显示行数代替真实事件数。',
 'G4.segment':'中断或变化前后保留原始分段，是否合并由本格文字规定且保留来历。',
 'G4.summary':'汇总仅作为逐项记录后的附加描述，并明示未完成与未确定部分。',
 'G4.operands':'本合成转换的原值须逐个保留原表达、单位与来源；未提供时不执行。',
 'G4.equivalence':'等值处理只在本格明确的定义与适用范围内成立，不推出业务等效。',
 'G4.formula':'本稿仅保存作者转换声明的原话，不提供可运行公式或默认参数。',
 'G4.precision':'原值与显示值分别保留，不用显示精度反推原始测量精度。',
 'G5.counterevidence':'已登记反证应单独核对，反证未核完时不把原判断写成无例外。',
 'G5.stage':'阶段变化后重核实际依赖此前提的判断，保留原判断适用阶段。',
 'G5.rule_conflict':'适用规则冲突时并列原文与适用前提，由本任务责任方明确处理。',
 'G6.missing':'源头没有记载时说明具体缺项，不把不存在的记录当作已知否定事实。',
 'G6.unread':'材料尚未读完时标明未读范围，不能声称源头没有记载。',
 'G6.unreadable':'材料看不清或无法解析时保留该状态与定位，不把解析失败当作缺记载。',
 'G6.conflict':'不同记载矛盾时并列保留，不以任意一条覆盖其他冲突来源。',
 'G6.invalid':'无效、撤回或未完成的记录保留原状态，不能当作有效结果使用。',
 'G6.ambiguous':'含义或关联不能唯一确认时保留原表达及具体疑问，不补成唯一事实。',
 'G6.impact':'六种缺口分别保留身份；本合成范围共用影响说明：仅暂停依赖该字段的判断，其余独立部分继续，具体结论词另表确认。',
 'G7.basis':'规则与参数逐项指向作者规定或实际核对的条款，不能整份文件代答。',
 'G7.meaning':'原始表达只按本格作者明确的定义解释，未登记含义不作推断。',
 'G7.applicability':'依据是否适用须结合本格明确前提，未核准前提时不沿用该依据。',
 'G7.names':'本地名称对应仅保留作者明确登记的同名关系，名称存在不证明规则效力。',
 'G7.value':'本合成参数没有业务数值；本格仅用于验证参数答案与其范围可追踪，不供运行。',
 'G7.unit':'本合成参数没有业务单位；保留作者未提供单位的说明，不填默认倍率。',
 'G7.boundary':'本合成参数未给业务端点；明确不能推导端点方向，本稿不代表业务答案齐全。',
 'G7.authority':'本合成任务由测试作者核对文字保存与覆盖，不代替实际机构批准。',
 'G7.change':'依据或作者决定变更时另留版本与适用关系，旧凭据不能自动复活。',
 'G7.acceptance':'验收本合成稿的名单守恒、正文去重与修改传播，不宣称专业正确性。',
 'G8.labels':'本合成任务仅使用“示意已核对”记录工程核对状态，不能表达专业结论。',
 'G8.limits':'本稿只能证明创建记录及工程覆盖，不能延伸为专业标准完整或已可运行。',
 'G8.na':'运行对象是否不适用必须另有逐对象凭据，本创作问题的声明不能替代它。',
 'G8.completeness':'判断结果与证据完整性分列，已记录答案不等于全部证据齐全。',
 'G8.overall':'整体描述必须保留未纳入、未完成和未决范围，不因部分完成写成全部正常。',
 'G8.handoff':'本合成未决项由测试作者复核创建记录，实际业务责任仍须机构另行决定。',
 'G8.notice':'已有提示保留其原话与出处，不将提示提升为新的确定性规则。',
 'G8.coverage':'未在主结果展开的条目仍保留覆盖去向，显示折叠不能缩小分母。',
 'G8.structure':'每个判断单位展示对应的内容、状态与原文定位，样式不新增业务标签。',
 'G8.quote':'保留支持本项的原文片段及必要上下文，定位到具体版本与条目。',
 'G8.raw_derived':'原始表达与整理内容分别展示，并能逐项对回，不能只留转换后的值。',
 'G8.order':'按作者登记顺序与稳定定位排列，显示排序不改变对象身份。',
}


def case(name):
    draft,state,items=_original['case'](name)
    state['schema_version']='authoring_questions/v2'
    for value in state['items']:
        groups.set_scope(state,value,dict(state='selected',reason='',impact=''))
    return draft,state,items


def late_wave(name, row, items):
    b=set(row['bindings']);t=row['template_id']
    if name=='ppi':
        if t in {'G1.include','G1.exclude'} and items['b']['id'] in b:return 1
        if t=='G2.premise' and items['threshold']['id'] in b:return 1
        if t in {'G3.time_role','G3.time_precision'} and items['effective']['id'] in b:return 1
        if t=='G6.impact' and b&{items['end']['id'],items['duration']['id']}:return 1
    else:
        if t=='G3.version_use' and items['state']['id'] in b:return 1
        if t in {'G4.duplicate','G4.repeat','G4.uncertain_duplicate'} and items['revision_link']['id'] in b:return 1
        if t=='G6.impact' and items['unit']['id'] in b:return 1
        if t=='G6.impact' and items['range']['id'] in b:return 2
        if t in {'G7.meaning','G7.names'} and items['withdrawn']['id'] in b:return 1
        if t in {'G7.meaning','G7.names'} and items['replacement']['id'] in b:return 2
    return 0


def package(name,draft,state,items):
    manifest=q.manifest(draft,state)
    by_id={i['id']:i for i in state['items']}
    result=[]
    for family in groups.FAMILIES:
        decisions={};waves={}
        for row in manifest:
            if row['template_id'] not in family['template_ids']:continue
            template=row['template_id'];bound=[by_id[i] for i in row['bindings']]
            non_time=template in {'G3.time_role','G3.time_precision'} and not any(i['kind']=='field' and 'time' in i['roles'] for i in bound)
            na=row['unexpanded'] or non_time
            variant='not_applicable' if na else 'common'
            if not na and template in {'G1.unit','G1.include','G1.exclude'}:
                variant=next((i['id'] for i in bound if i['kind']=='aspect'),'common')
            if not na and template in {'G3.time_role','G6.impact'}:
                variant=next((i['id'] for i in bound if i['kind']=='field'),'common') if template=='G3.time_role' or late_wave(name,row,items) else 'common'
            if not na and template in {'G7.meaning'}:
                variant=next((i['id'] for i in bound if i['kind']=='expression'),'common')
            if not na and template=='G2.premise' and late_wave(name,row,items):variant='declared_condition_exception'
            did=str(uuid5(NAMESPACE_URL,f'b1-burden:{name}:{template}:{variant}'))
            if did not in decisions:
                labels='；'.join(i['label'] for i in bound if i['id']==variant)
                text=TEXT[template]+((' 本格单独适用于：'+labels+'。') if labels else '')
                if na:
                    answer=DraftAnswer(requested_disposition='not_applicable',reason='本合成名单未登记该模板所需的对象，或作者明确此字段不具有时间角色。',impact='仅关闭本格明确列出的创作问题，不删任务，不产生运行排除。').model_dump()
                else:
                    answer=DraftAnswer(text=text,scope='本格明确列出的当前合成范围',premise='只在本格所列登记关系及已写明前提成立时',
                        sources=[dict(kind='author_text',fragment=text,original_text=text)],labels=['示意已核对'] if template=='G8.labels' else []).model_dump()
                empty_kinds=['calculation'] if na and template in q.CALCULATION and not any(i['kind']=='calculation' for i in state['items']) else []
                decisions[did]=dict(decision_id=did,template_id=template,answer=answer,dependency_decision_ids=[],dependencies_complete=True,empty_inventory_kinds=empty_kinds,
                    impact_cases=[dict(gap_types=list(groups.GAP_TYPES),fragment=answer['text'])] if template=='G6.impact' and not na else [])
            wave=late_wave(name,row,items)
            waves.setdefault(wave,[]).append(dict(question_id=row['question_id'],decision_id=did,replaces_resolution_ref=None,replace_independent=False))
        for wave,members in sorted(waves.items()):
            result.append(dict(action='save_group',group=dict(group_id=family['family_id'],family_id=family['family_id'],members=members),
                decisions=deepcopy(list(decisions.values())),fixture_wave=wave))
    # Parameter definitions are prerequisites of the conditions explicitly linked
    # to them by the author, independently of free-prose dependency declarations.
    root_index=next(i for i,p in enumerate(result) if p['group']['group_id']=='G7.parameters')
    root=result.pop(root_index)
    before=next(i for i,p in enumerate(result) if p['group']['group_id']=='G2.conditions')
    result.insert(before,root)
    return result


def edit_for(state,plan):
    edit=deepcopy({k:v for k,v in plan.items() if k!='fixture_wave'})
    for member in edit['group']['members']:
        member['replaces_resolution_ref']=groups.current_ref(state,member['question_id'])
    return edit


def payload(projected,group_id,revision=0,request_id='synthetic-confirm'):
    group=next(g for g in projected['groups'] if g['group_id']==group_id)
    return dict(expected_revision=revision,request_id=request_id,family_id=group['family_id'],acknowledges_displayed_scope=True,
        **{k:deepcopy(group[k]) for k in ('group_members_hash','group_readback_hash','decision_bundle_hash','targets_before_hash','displayed_coverage_hash','source_context_attestations')})
