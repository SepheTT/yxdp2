import { strict as assert } from 'node:assert';
import { resolveLibraryQaStatus } from './library-document-knowledge-column';

const file = {doc_id:'d', availability_state:'ready', parse_status:'success', index_status:'success',
  is_searchable:true, document_source_qa_summary:{state:'failed', reason:'parse_not_complete', limitations:[]}};
const failed = resolveLibraryQaStatus(file, null);
assert.equal(failed.label, '原文问答不可用');
assert.match(failed.detail || '', /解析未完成/);
assert.match(failed.detail || '', /重新处理/);
assert.equal(resolveLibraryQaStatus({...file, document_source_qa_summary:{state:'available', reason:null, limitations:[]}}, null).label, '可以问答');
assert.equal(resolveLibraryQaStatus({...file, document_source_qa_summary:{state:'processing', reason:'document_processing', limitations:[]}}, null).label, '正在处理');
assert.equal(resolveLibraryQaStatus({...file,doc_id:null,document_source_qa_summary:{state:'none',reason:'document_not_indexed',limitations:[]}},null).label,'仅供查阅，不参与问答');
