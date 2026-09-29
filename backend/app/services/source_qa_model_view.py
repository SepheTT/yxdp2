"""Source QA-only projection. Verified/persisted authorities are never mutated."""
from copy import deepcopy

from app.services.document_evidence_status_service import POLICY

VERSION = "source-qa-model-view/v1"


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


def compact_payload(payload, system=""):
    """Keep the exact common rule once, including when already in system."""
    result = dict(payload)
    policies = [s['recognition_policy'] for s in payload['sources'] if 'recognition_policy' in s]
    if any(p != POLICY for p in policies):
        raise ValueError('source_qa_recognition_policy_mismatch')
    result['sources'] = [compact_source(s) for s in payload['sources']]
    result['reading_scope'] = without_internal_identity(payload['reading_scope'])
    if policies and POLICY not in system:
        result['recognition_policy'] = POLICY
    return result
