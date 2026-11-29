"""Synthetic workspace inputs and expected contracts, without application imports."""

ORIGINAL = '每次给一份资料。读完整份，整理原文。'
SOURCE_QUOTE = '每次给一份资料'
GRANULARITY_QUOTE = '读完整份'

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
    ('document-file', None): {
        '09': {'form': {
            'processing': 'material', 'input': SOURCE_QUOTE,
            'authoring_entry': {'original_text': ORIGINAL, 'route': 'material', 'suggestion': {
                'processing': 'material', 'multi_step': False,
                'material_input': {'source': 'per_run', 'source_quote': SOURCE_QUOTE,
                                   'granularity': 'whole', 'granularity_quote': GRANULARITY_QUOTE}}},
            'author_shape': {'kind': 'row', 'fields': [{'key': 'value', 'label': '原文', 'type': 'cited_text'}]},
            'output': '逐条整理原文并注明出处。',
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
