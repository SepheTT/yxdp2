"""Generic check-result presentation policy. Coverage and evidence stay runtime-owned."""
import json
import re
from typing import Literal
from pydantic import BaseModel, Field, model_serializer, model_validator

Status = Literal['issue', 'manual_required', 'not_checked', 'no_concern', 'not_applicable', 'out_of_scope']
DEFAULT_SHOWN = ('issue', 'manual_required', 'not_checked')
DEFAULT_COUNTS = ('no_concern', 'not_applicable', 'out_of_scope')
LEGACY_REPORT_WORDS = dict(issue='有问题', manual_required='需人工', not_checked='没查成', no_concern='未见可疑',
                           not_applicable='不适用', out_of_scope='范围外')
STATUS_LABELS = dict(issue='有问题', manual_required='需人工核对', not_checked='未完成', no_concern='未见问题',
                     not_applicable='不适用', out_of_scope='范围外')
_LEGACY_STATUS_WORDS = frozenset(('需人工', '需人工确认', '待人工', '待核对', '没查成', '没查完', '未见可疑',
                                  '未发现问题', '无问题', '正常', '问题提示'))


def status_labels(labels=None, overrides=None):
    return {**STATUS_LABELS, **(labels or {}), **(overrides or {})}


def is_status_word(value, labels=None):
    word = str(value or '').strip(' \t\r\n。.!！；;：:【】')
    return word in _LEGACY_STATUS_WORDS or word in status_labels(labels).values()


def report_status_overrides(report):
    report = report or {}
    coverage = report.get('coverage_snapshot') or {}
    aliases = (((coverage.get('packet_v2') or {}).get('answer_contract') or {}).get('label_aliases') or {})
    inferred = {code: words[0] for code in STATUS_LABELS
                if len(words := [word for word, category in aliases.items() if category == code]) == 1
                and not is_status_word(words[0])}
    explicit = (report.get('display') or {}).get('labels') or {}
    return {**inferred, **explicit}


def report_status_labels(report, overrides=None):
    return status_labels(report_status_overrides(report), overrides)


def object_label(value, number=1):
    text = str(value or '')
    return f'对象 {number}' if not text or re.fullmatch(r'(?:sha256:)?[a-fA-F0-9]{32,}', text) else text


def reader_text(value):
    return re.sub(r'[（(]?\{(?:fact|basis):[^}]*\}[）)]?', '', str(value or '')).strip()


class ResultDisplay(BaseModel):
    model_config = {'extra': 'forbid'}
    shown: list[Status] = Field(default_factory=lambda: list(DEFAULT_SHOWN), description='逐条列出：默认有问题、需人工和没查成；可加入正常项。')
    counts: list[Status] = Field(default_factory=lambda: list(DEFAULT_COUNTS), description='只计数：默认正常、不适用、范围外；不展开理由，内部覆盖仍全量记录。')
    labels: dict[Status, str] | None = None

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        value = handler(self)
        if value.get('labels') is None:
            value.pop('labels', None)
        return value

    @model_validator(mode='after')
    def partition(self):
        values = self.shown + self.counts
        if (len(values) != len(set(values)) or set(values) != set(DEFAULT_SHOWN + DEFAULT_COUNTS)
                or not set(DEFAULT_SHOWN) <= set(self.shown)):
            raise ValueError('result_display_partition_invalid')
        if self.labels is not None and any(not label.strip() or len(label) > 80 for label in self.labels.values()):
            raise ValueError('result_display_label_invalid')
        return self


def is_check_contract(contract):
    return (contract.get('schema_version') in ('check_runner/v1', 'check_items/v1')
            or contract.get('kind') in ('patient_record_report', 'table_review_report', 'check_runner_report')
            or contract.get('display') is not None)


def display_for(contract=None):
    return ResultDisplay.model_validate((contract or {}).get('display') or {}).model_dump()


def normalize_display(contract):
    if is_check_contract(contract):
        contract['display'] = display_for(contract)
    return contract


def display_from_version(version):
    raw = version.get('output_schema') or version.get('output_schema_json') or {}
    schema = json.loads(raw) if isinstance(raw, str) else raw
    return display_for(schema.get('result_contract'))


def display_instruction(display=None):
    policy = ResultDisplay.model_validate(display or {}).model_dump()
    return ('\n[结果展示规矩] 逐条列出状态：' + '、'.join(policy['shown'])
            + '；只计数状态：' + '、'.join(policy['counts'])
            + '。只计数的状态不要展开写理由；逐项台账照常记录每一项，不得省略覆盖、状态、必要的简短原因或依据。'
            '有问题、需人工和没查成的项须说明问题、原因、出处和建议；没查成须明说。')


def item_status(item):
    code = item.get('conclusion_code') or item.get('code') or item.get('verdict') or ''
    if code.startswith('issue:'):
        code = 'issue'
    code = {'class_confirmation_required': 'manual_required', 'partial_checked': 'manual_required',
            'checked': 'no_concern', 'clear': 'no_concern'}.get(code, code)
    state = item.get('completion_state')
    return state if state in ('manual_required', 'not_checked') and code != 'issue' else code


def partition_items(items, display=None):
    policy = ResultDisplay.model_validate(display or {}).model_dump()
    shown, counts = [], {}
    for item in items:
        status = item_status(item)
        counts[status] = counts.get(status, 0) + 1
        if status not in policy['counts']:
            shown.append(item)
    return shown, counts


def issue_count(report):
    if report.get('schema_version') == 'check_items/v1':
        return sum(item_status(i) == 'issue' for i in report.get('items', []))
    return sum(i.get('record_evidence_status') != 'blocked' for i in report.get('issues', []))


def check_result_summary(report, *, completion=None, result_view=None):
    """Summarize the displayed report, not the runtime's completion obligations.

    Author results display the already merged/deduplicated attention groups.
    Item reports use the same result_display partition as their full report.
    Coverage messages are separate from findings and never count as an item.
    """
    completion = completion or {}
    issues, manual = [], []
    unfinished = None
    schema = report.get('schema_version')
    if schema in ('check_items/v1', 'check_runner/v1'):
        items = report.get('items' if schema == 'check_items/v1' else 'cells') or []
        shown, counts = partition_items(items, report.get('display'))
        for item in shown:
            status = item_status(item)
            title = item.get('check_label') or item.get('explanation') or item.get('reason') or '检查项'
            if status == 'issue':
                issues.append(title)
            elif status == 'manual_required':
                manual.append(title)
        unfinished = counts.get('not_checked', 0)
        if schema == 'check_runner/v1' and (
                any(u.get('status') != 'decided' for u in report.get('units') or [])
                or (report.get('coverage') or {}).get('unassigned')
                or any(p.get('status') == 'db_unavailable' for p in report.get('pairs') or [])):
            unfinished = None
    elif report.get('encounter_ref'):
        # Match PatientRecordReport's visible issue groups; blocked issues are hidden.
        for item in report.get('issues') or []:
            if item.get('record_evidence_status') == 'blocked':
                continue
            title = (item.get('display_fields') or {}).get('problem') or item.get('problem') or '问题提示'
            (manual if item.get('evidence_floor_verdict') == '需人工' else issues).append(title)
        ledger = report.get('ledger') or []
        shown, _ = partition_items(ledger, report.get('display'))
        manual.extend(i.get('name') or i.get('reason') or '检查项'
                      for i in shown if item_status(i) == 'manual_required')
        if ledger and report.get('ledger_status') != 'not_applicable':
            unfinished = sum(r.get('verdict') in ('not_checked', 'partial_checked') or any(
                d.get('verdict') == 'not_checked' for d in (r.get('dimensions') or {}).values())
                for r in ledger) + len(report.get('ledger_missing_entries') or [])
    else:
        # Section reports already expose their human-readable pending/manual entries.
        manual = [f"{i['label']}：{i['reason']}" for i in completion.get('manual') or []]

    attention = (result_view or {}).get('attention') or []
    if result_view is not None:
        # This is exactly AuthorResult's "需要人工核对的问题" list. Do not add
        # completion.manual again: those entries have already been merged here.
        manual = [i['text'] for i in attention if i.get('group', 'manual') == 'manual']
    coverage_needed = (any(i.get('group') == 'coverage' for i in attention)
                       or completion.get('state') == 'coverage_unknown')
    return dict(
        counts=dict(issues=len(issues) if report else None,
                    manual=len(manual) if report or result_view is not None else None,
                    unfinished=unfinished, unit='item',
                    coverage_known=completion.get('coverage_known') is True),
        findings=[dict(title=str(t), kind=kind) for kind, titles in [('issue', issues), ('manual', manual)]
                  for t in titles],
        coverage_note='尚无法确认是否全部查完，请查看完整报告。' if coverage_needed else None)
