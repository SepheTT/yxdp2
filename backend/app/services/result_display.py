"""Generic check-result presentation policy. Coverage and evidence stay runtime-owned."""
import json
import re
from typing import Literal
from pydantic import BaseModel, Field, model_validator

Status = Literal['issue', 'manual_required', 'not_checked', 'no_concern', 'not_applicable', 'out_of_scope']
DEFAULT_SHOWN = ('issue', 'manual_required', 'not_checked')
DEFAULT_COUNTS = ('no_concern', 'not_applicable', 'out_of_scope')
STATUS_LABELS = dict(issue='有问题', manual_required='需人工', not_checked='没查成', no_concern='未见可疑',
                     not_applicable='不适用', out_of_scope='范围外')


def object_label(value, number=1):
    text = str(value or '')
    return f'对象 {number}' if not text or re.fullmatch(r'(?:sha256:)?[a-fA-F0-9]{32,}', text) else text


def reader_text(value):
    return re.sub(r'[（(]?\{(?:fact|basis):[^}]*\}[）)]?', '', str(value or '')).strip()


class ResultDisplay(BaseModel):
    model_config = {'extra': 'forbid'}
    shown: list[Status] = Field(default_factory=lambda: list(DEFAULT_SHOWN), description='逐条列出：默认有问题、需人工和没查成；可加入正常项。')
    counts: list[Status] = Field(default_factory=lambda: list(DEFAULT_COUNTS), description='只计数：默认正常、不适用、范围外；不展开理由，内部覆盖仍全量记录。')

    @model_validator(mode='after')
    def partition(self):
        values = self.shown + self.counts
        if (len(values) != len(set(values)) or set(values) != set(DEFAULT_SHOWN + DEFAULT_COUNTS)
                or not set(DEFAULT_SHOWN) <= set(self.shown)):
            raise ValueError('result_display_partition_invalid')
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
