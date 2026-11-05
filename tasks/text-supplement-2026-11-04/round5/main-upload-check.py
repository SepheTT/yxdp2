"""Run in the archived main tree; read the four exact acceptance IR fixtures."""
import json
from pathlib import Path
import sys
from app.services.document_structure_annotation_service import build_document_structure_annotation
from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3, validate_document_retrieval_projection_v3
root=Path(sys.argv[1]); results=[]
for sample in ('M32','M25','M24','M36'):
    ir=json.loads((root/(sample+'-ir.json')).read_text())
    annotation=build_document_structure_annotation(ir,source_document_id=ir['source_id'],parse_run_id=ir['parse_run_id'],annotation_id='main-'+sample)
    p=build_document_retrieval_projection_v3(ir,annotation,source_document_id=ir['source_id'],parse_run_id=ir['parse_run_id'],projection_id='main-'+sample,embedding_identity={'model':'fixture','revision':'r','dimension':8})
    validate_document_retrieval_projection_v3(p,document_ir=ir,structure_annotation=annotation)
    results.append(dict(sample=sample,blocks=len(ir['blocks']),chunks=len(p['chunks']),split_chunks=sum(bool(c['source_ref'].get('label_heading_span')) for c in p['chunks']),result='PASS'))
print(json.dumps(results,indent=2))
