"""Formal knowledge references, using provenance/type fields rather than names.

Ambiguous legacy/other documents stay out of reference pickers until classified.
Sample and runtime input pickers intentionally have different purposes.
"""
# content_release: documents a content release imported as formal system knowledge
# (content_deployment_service builds them as kb_documents), e.g. a skill's guidelines.
REFERENCE_FILE_SOURCES = ('kb_upload', 'system_kb_upload', 'library_upload', 'document_distillation', 'content_release')
REFERENCE_DOC_TYPES = ('guideline', 'paper', 'consensus', 'drug_label', 'policy')


def reference_document_where(doc_alias='d', file_alias='f'):
    types = ','.join(repr(v) for v in REFERENCE_DOC_TYPES)
    sources = ','.join(repr(v) for v in REFERENCE_FILE_SOURCES)
    return (f"{doc_alias}.doc_type IN ({types}) AND ("
            f"({doc_alias}.source_file_id IS NOT NULL AND {file_alias}.source_channel IN ({sources})) OR "
            f"({doc_alias}.source_file_id IS NULL AND {doc_alias}.source_channel = 'distillation'))")


def is_reference_document(row):
    return (row.get('doc_type') in REFERENCE_DOC_TYPES
            and row.get('source_channel') in REFERENCE_FILE_SOURCES)
