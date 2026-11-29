"""Model outputs of the creation assistant: reviewing the author's requirement, proposing a result shape
and diagnosing a trial the author marked wrong.

Both are suggestions only. Quotes, targets, reserved options and the confirmed shape are host-owned.
"""
from __future__ import annotations

import json
import logging

from pydantic import BaseModel, Field, PrivateAttr, ValidationError, WithJsonSchema, field_validator, model_serializer, model_validator
from typing import Annotated, Any, Literal

OBJECTS = ['单个病人病历', '一批病人或处方', '一份表格', '一份材料', '对话问答', '运营数据', '其他']
ISSUE_KINDS = ['前后矛盾', '复制残留', '应由程序计算', '每次运行会变的内容', '平台做不到', '需要病历以外的数据',
               '引用了没给出的内容', '应拆成几个技能', '其他']
GAPS = ['判断标准', '结论选项', '结果样子', '依据资料', '需要的数据', '其他']


def _unstring(value):
    """Models sometimes send nested objects as JSON strings; decode them before validation."""
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in '[{':
            try:
                decoded = json.loads(text)
            except ValueError:
                return value
            if isinstance(decoded, (list, dict)):
                return _unstring(decoded)
        return value
    if isinstance(value, list):
        return [_unstring(v) for v in value]
    if isinstance(value, dict):
        return {k: _unstring(v) for k, v in value.items()}
    return value


class Tolerant(BaseModel):
    @model_validator(mode='before')
    @classmethod
    def _decode(cls, data):
        return _unstring(data) if isinstance(data, (dict, str)) else data


class ReferenceSuggestionItem(Tolerant):
    model_config = {'extra':'forbid'}
    id: str = Field(min_length=1, max_length=40)
    reason: str = Field(min_length=1, max_length=300)
    dependency: Literal['none','definition','exception','cross_reference']

    @model_validator(mode='before')
    @classmethod
    def _decode(cls, data):
        data=_unstring(data) if isinstance(data,(dict,str)) else data
        if not isinstance(data,dict):
            return data
        fields=('id','reason','dependency')
        clean={key:data[key] for key in fields if key in data}
        if 'reason' in data:
            reason_source='existing'
        elif 'notes' in data:
            reason_source='notes'
            clean['reason']=data['notes']
        else:
            reason_source='placeholder'
            clean['reason']='助手未说明理由'
        extra_count=sum(key not in fields for key in data)
        if extra_count or reason_source!='existing':
            logging.getLogger(__name__).warning(
                'reference_suggestion_item_normalized extra_count=%d reason_source=%s',extra_count,reason_source,
                extra={'extra_count':extra_count,'reason_source':reason_source})
        return clean


class ReferenceSuggestionAspect(Tolerant):
    model_config = {'extra':'forbid'}
    aspect_id: str = Field(min_length=1, max_length=160)
    suggested: list[ReferenceSuggestionItem] = Field(max_length=10000)
    possible: list[ReferenceSuggestionItem] = Field(max_length=10000)


class ReferenceSuggestionOutput(Tolerant):
    model_config = {'extra':'forbid'}
    reviewed_ids: list[str] = Field(max_length=10000)
    aspects: list[ReferenceSuggestionAspect] = Field(min_length=1, max_length=100)


class MaterialQuote(Tolerant):
    model_config = {'extra':'forbid'}
    key: str = Field(min_length=1, max_length=200, description='author_segments 中对应原文的原 key，必须原样取用，不得猜测或自造。')
    quote: str = Field(min_length=1, max_length=16000, description='从该 key 对应的 text 连续逐字复制完整原句，保留条件、否定和例外；不改写、不拼接、不省略。')


class MaterialItemSuggestion(Tolerant):
    model_config = {'extra':'forbid'}
    kind: Literal['classification'] = Field(description='本项只整理作者明确写出的类别声明。')
    definition_quote: MaterialQuote = Field(description='包含 key 和 quote 的对象，不是字符串；key 取 author_segments 原 key，quote 为对应 text 的完整连续原句。')
    aspect_ids: list[str] = Field(min_length=1, max_length=100, description='从 aspects 选择原句明确所属的检查方面 id，不把方面名称当作类别。')
    source_ids: list[str] = Field(min_length=1, max_length=20, description='逐字选择 source_descriptions 中的现有 id，不推导或拼造目录之外的值；同名字段不改变来源 id 的合法性。')
    guideline_ids: list[str] = Field(min_length=1, max_length=100, description='逐字选择 guidelines 中已确认且适用于本项检查方面的原文条目 id，至少一处，不发明出处。')
    class_name: str = Field(min_length=1, description='作者明确写出的类别名称，必须出现在本项 definition_quote.quote 原句中。')
    purpose: Literal['target'] | None = None

    @field_validator('class_name')
    @classmethod
    def nonblank_class(cls, value):
        if not value.strip():raise ValueError('material_class_name_blank')
        return value

    @field_validator('aspect_ids','source_ids','guideline_ids')
    @classmethod
    def complete_bindings(cls, values):
        if len(values)!=len(set(values)) or any(not value.strip() for value in values):
            raise ValueError('material_item_binding_invalid')
        return values


class ManualMaterialItem(MaterialItemSuggestion):
    guideline_ids: list[str] = Field(max_length=100)
    definition_basis: Literal['drug_label', 'author_definition'] | None = None

    @model_validator(mode='after')
    def legacy_guideline_required(self):
        if self.definition_basis is None and not self.guideline_ids:
            raise ValueError('material_guideline_required')
        return self

    @model_serializer(mode='wrap')
    def serialize_basis(self, handler):
        value = handler(self)
        if self.definition_basis is None:
            value.pop('definition_basis', None)
        return value


class MaterialGapSuggestion(Tolerant):
    model_config = {'extra':'forbid'}
    message: str = Field(min_length=1, max_length=1000, description='仅说明作者类别定义或适用含义尚未明确的部分，不补写业务口径，不据本次有限目录推断平台无法读取普通背景记录。')
    author_quote: MaterialQuote = Field(description='包含 key 和 quote 的对象，不是字符串；key 取 author_segments 原 key，quote 连续逐字引用该段 text 中要求准备材料的完整原句。')


class MaterialSuggestionOutput(Tolerant):
    model_config = {'extra':'forbid'}
    items: list[MaterialItemSuggestion] = Field(max_length=200)
    gaps: list[MaterialGapSuggestion] = Field(max_length=200)


class ManualMaterialOutput(MaterialSuggestionOutput):
    items: list[ManualMaterialItem] = Field(max_length=200)


class ReviewJob(Tolerant):
    what: str = Field(description='一句话：这个技能要做什么')
    object: str = Field(description='每次运行处理的对象，从这些里选一个：' + '、'.join(OBJECTS))


class ReviewSplit(Tolerant):
    needed: bool = Field(description='是否是几件不同时间或不同用途的事，应拆成几个技能')
    parts: list[str] = Field(default_factory=list, description='needed=true 时，每个技能一句话')


class Written(Tolerant):
    status: str = Field(description='写了 / 部分写了 / 没写')
    quote: str = Field(default='', description='作者原文中最能说明这一样的片段，逐字摘录，最多 60 字；没写就空')


class Inventory(Tolerant):
    判断标准: Written = Field(description='每个检查方面怎么算有问题：有条件、阈值、判定表或明确规则算写了')
    结论选项: Written = Field(description='结论有哪几种：给了结论词或分级就算写了')
    结果样子: Written = Field(description='结果的栏目、表头、模板或分节：给了就算写了')
    依据资料: Written = Field(description='按哪份指南、说明书、院内规定判断：点名了具体资料就算写了（是否需上传另说）')
    需要的数据: Written = Field(description='运行需要的名单、参数等是否给出；不需要额外数据也算写了')


class ReviewEdit(Tolerant):
    # Models often send {} for "no change"; empty fields are allowed here and the host drops the edit.
    section: str = Field(default='', description='改哪一栏，写栏名：用途、输入说明、检查项和判断规则、处理步骤、输出要求、依据资料说明、注意事项和举例')
    op: str = Field(default='', description='replace：把 find 换成 text；append：在这一栏末尾加上 text')
    find: str = Field(default='', description='op=replace 时，从这一栏逐字摘录要换掉的原文：越短越好，但在这一栏里只出现一次；op=append 时留空')
    text: str = Field(default='', description='改后的文字，用作者口吻：replace 时是换上去的文字，append 时是要加的一句')


class ReviewIssue(Tolerant):
    kind: str = Field(description='从这些里选一个：' + '、'.join(ISSUE_KINDS))
    quote: str = Field(default='', description='相关的作者原文片段，逐字摘录，最多 60 字；没有就空')
    quote2: str = Field(default='', description='只在前后矛盾时填：与 quote 冲突的另一处原文，逐字摘录')
    problem: str = Field(description='大白话说明问题')
    suggestion: str = Field(description='怎么改，或平台做不到时可以怎么替代；建议必须写成“建议……，请确认”')
    edit: ReviewEdit | None = Field(default=None, description='能直接改的给出改法；拿不准、或要作者自己定口径时留空')
    skip_effect: str = Field(default='', description='作者先不管的话，结果会怎样，一句大白话')


class ReviewQuestion(Tolerant):
    gap: str = Field(description='缺的是哪一样，从这些里选一个：' + '、'.join(GAPS))
    question: str = Field(description='问作者的话，大白话，一句')
    why: str = Field(description='为什么要问：不问会怎样')
    suggestion: str = Field(default='', description='作者可以直接写进需求的一句话，用作者口吻写成规则句；拿不准就留空')
    skip_effect: str = Field(default='', description='作者先不管的话，结果会怎样，一句大白话')


class RequirementReviewOutput(Tolerant):
    job: ReviewJob
    split: ReviewSplit
    written: Inventory
    issues: list[ReviewIssue] = Field(default_factory=list)
    questions: list[ReviewQuestion] = Field(default_factory=list, description='最多 5 个，按重要性排序；可以为空')
    documents: list[str] = Field(default_factory=list,
        description='作者点名要依据的资料名称（指南、说明书、院内规定等），逐字摘录作者写的名称；没有就空')

    _discarded_items: dict[str, int] = PrivateAttr(default_factory=dict)

    @model_validator(mode='wrap')
    @classmethod
    def _keep_valid_advice(cls, data, handler):
        """An invalid piece of advice cannot discard the rest of a parsed review.

        Defaults describe an unreviewed field, not a finding about the author's rules.
        The normal schemas and the service's quote/edit checks still validate kept items.
        """
        if isinstance(data, cls):
            return handler(data)
        data = _unstring(data)
        discarded = dict(job=0, split=0, written=0, issues=0, questions=0, documents=0, response=0)
        if not isinstance(data, dict) or not data.keys() & cls.model_fields.keys():
            raise ValueError('requirement_review_object_required')

        def keep(model, value, category, default):
            try:
                return model.model_validate(value).model_dump()
            except ValidationError:
                discarded[category] += 1
                return default

        clean = dict(
            job=keep(ReviewJob, data.get('job'), 'job', dict(what='', object='其他')),
            split=keep(ReviewSplit, data.get('split'), 'split', dict(needed=False, parts=[])),
        )
        written = data.get('written')
        written = written if isinstance(written, dict) else {}
        clean['written'] = {key: keep(Written, written.get(key), 'written', dict(status='待核对', quote=''))
                            for key in Inventory.model_fields}
        for key, model in (('issues', ReviewIssue), ('questions', ReviewQuestion), ('documents', None)):
            values = data.get(key, [])
            if not isinstance(values, list):
                discarded[key] += 1
                values = []
            items = []
            for value in values:
                if model is None:
                    if isinstance(value, str):
                        items.append(value)
                    else:
                        discarded[key] += 1
                else:
                    item = keep(model, value, key, None)
                    if item is not None:
                        items.append(item)
            clean[key] = items
        if (discarded['job'] and discarded['split'] and discarded['written'] == len(Inventory.model_fields)
                and not any(clean[key] for key in ('issues', 'questions', 'documents'))):
            raise ValueError('requirement_review_object_required')
        result = handler(clean)
        result._discarded_items = discarded
        return result

    @model_serializer(mode='wrap')
    def _with_discarded_items(self, handler):
        # Host-owned metadata is serialized for API readback, never requested from the model.
        return dict(handler(self), discarded_items=dict(self._discarded_items))


class DefinitionColumn(Tolerant):
    name: str = Field(description='列名，用作者原词')
    options: list[str] = Field(default_factory=list,
        description='作者给定的固定选项，逐字照抄；作者没给就留空；不要自己加“需人工”“待人工判断”')
    multi: bool = Field(default=False, description='一格里可以填多个值时为 true')
    conclusion: bool = Field(default=False, description='只在修改已有样子时使用：previous_definition 里标了 true 的那一列是结论，'
                             '改名、改选项都保持 true；作者没要求就不要把别的列标成结论，也不要去掉标记。第一次排样子时一律 false')
    what: str = Field(default='', description='这一列写什么，一句话；作者对这一列的要求（如没有就写“未记载”）写在这里')


class DefinitionTable(Tolerant):
    title: str = Field(description='这张表的叫法，用作者原词')
    row_unit: str = Field(description='一行是什么，如“一张处方”“一个病人”“一个条件”“一个风险条款”；整份材料只有一行时写“本份材料”')
    columns: list[DefinitionColumn]


class DefinitionSection(Tolerant):
    title: str = Field(description='这一节的标题，用作者原词')
    what: str = Field(default='', description='这一节写什么，一句话')


class OutputDefinitionDraft(Tolerant):
    batch_report_requirement: str = Field(default='', max_length=262144, description='批量汇总报告要求；不预设业务结论')
    tables: list[DefinitionTable] = Field(default_factory=list)
    sections: list[DefinitionSection] = Field(default_factory=list, description='成文的部分，按出现顺序')



# Why a trial went wrong, in the author's words, and the code each one maps to.
TRIAL_CAUSES = {
    '规则没写清': 'rule_gap', '依据资料缺': 'missing_basis', '病历或材料里没写或没读到': 'material_gap',
    '结果样子不合适': 'shape', '偶发': 'flaky', '证据不足': 'not_enough_evidence',
}


class TrialDiagnosisOutput(Tolerant):
    cause: str = Field(description='从这些里选一个：' + '、'.join(TRIAL_CAUSES))
    evidence: str = Field(description='一两句大白话说明依据，引用原文要逐字')
    missing: str = Field(default='', description='证据不足时：还缺什么证据才能判断；否则留空')
    edit: ReviewEdit | None = Field(default=None, description='规则没写清时的改法；其他原因留空')
    action: str = Field(default='', description='不是规则问题时的下一步：select_basis / edit_shape / rerun / check_material；否则留空')


class WorkspaceDiagnosisSuggestion(BaseModel):
    model_config = {'extra': 'forbid'}
    mark_id: str = Field(max_length=64, description='逐字抄这条作者标记的短编号，例如 M1')
    sentence_id: str | None = Field(default=None, max_length=64,
        description='从 context.author_sentences 选要修改的一句的编号，无法定位就留空')
    replacement: str | None = Field(default=None, max_length=8000,
        description='替换所选原句的完整文字，保留不需修改的内容')
    disposition: Literal['edit', 'material', 'reference', 'clarify']
    reason_source: Literal['author', 'run', 'version']
    evidence: str = Field(max_length=500)
    question: str | None = Field(default=None, max_length=300)


class WorkspaceDiagnosisOutput(BaseModel):
    # Advertise the full wire shape; the workspace resolves each item independently.
    suggestions: list[Annotated[Any, WithJsonSchema(WorkspaceDiagnosisSuggestion.model_json_schema())]]
