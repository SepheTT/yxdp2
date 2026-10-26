"""Source QA-only projection. Verified/persisted authorities are never mutated."""
from copy import deepcopy

from app.services.document_evidence_status_service import POLICY

VERSION_V1 = "source-qa-model-view/v1"
# v2 also drops navigation handles the model never uses (unit_ref, locator) and
# states document/section/recognition context only where it changes, so a whole
# small document fits the model input instead of repeating ~650 bytes per unit.
VERSION_V2 = "source-qa-model-view/v2"
# v3 also states a table's captions, header context and relation status once
# per run of consecutive rows (a whole-document read delivers tables in order).
VERSION = "source-qa-model-view/v3"
VERSIONS = {VERSION_V1, VERSION_V2, VERSION}
CARRIED = ("document_title", "section", "evidence_role", "evidence_recognition")
LAYOUT_NOTE = "来源按阅读顺序排列；document_title、section、evidence_role、evidence_recognition 只在与上一条不同时给出，未给出的沿用上一条；为 null 表示从这一条起不再适用。"
TABLE_LAYOUT_NOTE = "同一张表连续的行，table_semantics 里只给出本行（target_row）时，表题、表头和关系说明沿用上一行。"


def without_internal_identity(value):
    if isinstance(value, list):
        return [without_internal_identity(v) for v in value]
    if not isinstance(value, dict):
        return deepcopy(value)
    return {k: without_internal_identity(v) for k, v in value.items()
            if not (k.endswith(('_id', '_ids', '_hash', '_sha256')) or k in {
                'document_version', 'schema_version', 'contract_version', 'review_receipts'})}


def compact_source(source):
    result = without_internal_identity({k: v for k, v in source.items()
                                       if k != 'recognition_policy'})
    recognition = result.get('evidence_recognition')
    if recognition is not None:
        recognition.pop('scope', None)
        original = source['evidence_recognition']
        if original.get('empty_cell_ids'):
            recognition['empty_cell_count'] = len(original['empty_cell_ids'])
        recognition['notice'] = original.get('notice') or {
            'unknown': '程序识别；人工核验状态未确认。',
            'unreviewed': '程序识别、未人工核对。',
        }.get(original.get('human_review'), '识别与人工核验状态以本条记录为准。')
    return result


def _table_context(semantics):
    """Everything about a table row except the row itself."""
    display = {k: v for k, v in (semantics.get('display') or {}).items() if k != 'target_row'}
    return {**{k: v for k, v in semantics.items() if k != 'display'}, 'display': display}


def carry_forward(sources, tables=False):
    """Omit per-source context equal to the previous source's (v2).

    Rows of one table arrive together; their captions, header context and
    relation status are stated on the first row and carried by the next ones.
    """
    result, previous, previous_table = [], {}, None
    for source in sources:
        item = {k: v for k, v in source.items() if k not in {'unit_ref', 'locator'}}
        semantics = item.get('table_semantics') if tables else None
        if isinstance(semantics, dict):
            context = _table_context(semantics)
            if context == previous_table:
                item['table_semantics'] = {'display': {'target_row': (semantics.get('display') or {}).get('target_row')}}
            previous_table = context
        else:
            previous_table = None
        for key in CARRIED:
            if key in item:
                if previous.get(key) == item[key]:
                    item.pop(key)
                else:
                    previous[key] = item[key]
            elif key in previous:
                # Stop carrying a value this source does not have.
                item[key] = None
                previous.pop(key)
        result.append(item)
    return result


def compact_payload(payload, system="", version=VERSION_V1):
    """Keep the exact common rule once, including when already in system."""
    result = dict(payload)
    policies = [s['recognition_policy'] for s in payload['sources'] if 'recognition_policy' in s]
    if any(p != POLICY for p in policies):
        raise ValueError('source_qa_recognition_policy_mismatch')
    result['sources'] = [compact_source(s) for s in payload['sources']]
    if version in {VERSION_V2, VERSION} and result['sources']:
        result['sources'] = carry_forward(result['sources'], tables=version == VERSION)
        result['source_layout'] = LAYOUT_NOTE + (TABLE_LAYOUT_NOTE if version == VERSION else "")
    result['reading_scope'] = without_internal_identity(payload['reading_scope'])
    if policies and POLICY not in system:
        result['recognition_policy'] = POLICY
    return result
