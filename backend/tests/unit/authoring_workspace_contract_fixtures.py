"""Synthetic workspace inputs and expected contracts, without application imports."""

# Keys come from production in the test loaders. This mapping only provides
# data for those keys, and a missing or extra pair fails the fixed smoke test.
CASES = {
    ('record-writing', None): {
        '09': {'form': {'processing': 'encounter', 'creation_intent': {'kind': 'writing'}},
               'code': 'legacy_writing_read_only',
               'message': '旧写作草稿可查看。请复制原话去新建报告。'},
    },
    ('record-checking', 'source_row'): {
        '09': {'form': {'processing': 'encounter', 'creation_intent': {'kind': 'checking'},
                        'authoring_entry': {'route': 'encounter', 'original_text': '逐条核对登记记录。'}},
               'code': 'legacy_authoring_read_only',
               'message': '此草稿用的是旧方式，复制原要求可新建。'},
    },
    ('record-checking', 'calculation_segment'): {
        '09': {'form': {'processing': 'encounter', 'creation_intent': {'kind': 'checking'},
                        'authoring_entry': {'route': 'encounter',
                                            'original_text': '同品种连续医嘱合并成分段，按原文单位算每日剂量。'}},
               'code': 'legacy_authoring_read_only',
               'message': '此草稿用的是旧方式，复制原要求可新建。'},
    },
    ('table-checking', None): {
        '09': {'form': {'processing': 'table', 'purpose': '核对合成表各行。'},
               'code': 'legacy_authoring_read_only',
               'message': '此草稿用的是旧方式，复制原要求可新建。'},
    },
    # Any independent old single-file draft, not only one the new workspace could rebuild.
    ('document-file', None): {
        '09': {'form': {
            'processing': 'material', 'purpose': '整理一份资料的要点。',
            'authoring_entry': {'original_text': '整理一份资料的要点。', 'route': 'material'},
        }, 'code': 'legacy_authoring_read_only', 'message': '此草稿用的是旧方式，复制原要求可新建。'},
    },
}

_SECTION_SHAPE = {'kind': 'sections', 'sections': [{'key': 'body', 'title': '合成正文', 'cited': True}]}
_READBACKS = {
    ('record-writing', None): ('合成写作正文。', 'reference', 404, None, True),
    ('record-checking', 'source_row'): ('合成逐行检查。', 'reference', 404, 'check_items/v1', False),
    ('record-checking', 'calculation_segment'): ('合成分段计算检查。', 'reference', 404, 'check_items/v1', False),
    ('table-checking', None): ('合成表格检查。', 'source_table', 404, 'check_items/v1', False),
    ('document-file', None): ('合成单文件正文。', 'primary_file', 403, None, False),
}
for pair, (text, material, status, report_schema, editable) in _READBACKS.items():
    CASES[pair].update({
        '01': {'text': text, 'material': material, 'status': status, 'shape': _SECTION_SHAPE},
        '02': {'text': text, 'shape': _SECTION_SHAPE, 'report_schema': report_schema or 'no_reviews'},
        '07': {'text': text, 'shape': _SECTION_SHAPE, 'edit_status': 200 if editable else 409},
    })

for pair, (text, _, _, schema, _) in _READBACKS.items():
    CASES[pair].update({
        '03': {'text': text, 'shape': _SECTION_SHAPE, 'batch_size': 4},
        '04': {'text': text, 'shape': _SECTION_SHAPE, 'error': 'workspace_source_changed'},
        '05': {'text': text, 'shape': _SECTION_SHAPE, 'publish_error': 'workspace_review_target_changed',
               'rollback_error': 'workspace_rollback_requires_publication'},
        '06': {'text': text, 'shape': _SECTION_SHAPE, 'report_schema': schema or 'author_sections'},
        '08': {'text': text, 'shape': _SECTION_SHAPE, 'resume_status': 'pending'},
        '10': {'text': text, 'shape': _SECTION_SHAPE, 'public_text': '保留普通业务输入'},
        '11': {'text': text, 'shape': _SECTION_SHAPE, 'invalid_ids': ['invalid', 'trailing!']},
    })


# Each section's cited text belongs to a different persisted source receipt.
CASES['document-file', None]['06']['shape'] = {
    'kind': 'sections', 'sections': [*_SECTION_SHAPE['sections'],
                                    {'key': 'second', 'title': '独立第二节', 'cited': True}],
}

CHAIN_FIRST = '先从合成资料整理出要点。'
CHAIN_SECOND = '再据此写一段给读者的提示。'

for mode, statement, shape, material, schema in (
    ('encounter_batch', '逐份读取登记内容。汇总检查覆盖。', {'kind': 'encounter_batch'},
     'record_selection', 'encounter_batch_summary_v1'),
    ('document_parts', '对同一份资料逐段整理。栏目：摘要、页码。', {
        'kind': 'document_parts', 'columns': ['摘要', '页码'],
    }, 'section_selection', 'document_sections/v1'),
    ('step_chain', CHAIN_FIRST + CHAIN_SECOND, {'kind': 'step_chain', 'columns': ['要点']},
     'chain_selection', 'step_chain/v2'),
    ('table_batch', '逐行检查处方表。汇总每行结论。', {'kind': 'table_batch'},
     'table_selection', 'user_table_review/v1'),
):
    text = {'encounter_batch': '合成批量检查正文。', 'document_parts': '合成逐段整理正文。',
            'step_chain': '合成串联第二步正文。', 'table_batch': '合成逐行审核正文。'}[mode]
    entry = {'original_text': statement}
    if mode == 'document_parts':
        retirement = {'form': {'processing': 'document', 'authoring_entry': entry},
                      'code': 'legacy_authoring_read_only', 'message': '此草稿用的是旧方式，复制原要求可新建。'}
    else:
        # Old workflow-card drafts, batch drafts included, are read-only since Batch 2.
        retirement = {'form': {'mode': 'workflow', 'authoring_entry': entry, 'cards': {
            'schema_version': 'workflow_cards/v1', 'form_revision': 0,
            'steps': [{'step_id': 'batch', 'description': statement}],
        }}, 'code': 'legacy_authoring_read_only', 'message': '此草稿用的是旧方式，复制原要求可新建。'}
    CASES['fixed-workflow', mode] = {
        '01': {'text': text, 'material': material, 'status': 403, 'shape': shape},
        '02': {'text': text, 'shape': shape, 'report_schema': schema},
        '03': {'text': text, 'shape': shape, 'batch_size': 2},
        '04': {'text': text, 'shape': shape, 'error': 'workspace_source_changed'},
        '05': {'text': text, 'shape': shape, 'publish_error': 'workspace_review_target_changed',
               'rollback_error': 'workspace_rollback_requires_publication'},
        '06': {'text': text, 'shape': shape, 'report_schema': schema},
        '07': {'text': text, 'shape': shape, 'edit_status': 409},
        '08': {'text': text, 'shape': shape, 'resume_status': 'pending'},
        '09': retirement,
        '10': {'text': text, 'shape': shape, 'public_text': '保留普通业务输入'},
        '11': {'text': text, 'shape': shape, 'invalid_ids': ['invalid', 'trailing!']},
    }

CHAIN_V2_QUOTES = (CHAIN_FIRST, CHAIN_SECOND, '最后据此写一份简短清单。')
CHAIN_V2_CASES = {
    group: {
        **facts,
        'shape': {**facts['shape'], 'step_quotes': CHAIN_V2_QUOTES},
    }
    for group, facts in CASES['fixed-workflow', 'step_chain'].items()
    if 'shape' in facts
}
for group in ('02', '06'):
    CHAIN_V2_CASES[group]['report_schema'] = 'step_chain/v2'
CHAIN_V2_CASES['03']['batch_size'] = len(CHAIN_V2_QUOTES)
