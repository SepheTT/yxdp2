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
