import json,sys,glob
from app.services.text_supplement_contract import retrieval_source_boundary
from app.services import document_mineru_ir_service as mineru_ir
from app.services.document_retrieval_projection_service import BODY_SOURCE_POLICY, VISUAL_BLOCK_KINDS
d=sys.argv[1]
ir=json.load(open(glob.glob(f'document-ir/{d}/*/generations/*/document_ir.json')[0]))
pj=json.load(open(glob.glob(f'document-retrieval-projections/{d}/*/*/generations/*/retrieval_projection.json')[0]))
print('policy',pj.get('chunk_policy',{}).get('body_source_policy'), BODY_SOURCE_POLICY, 'ir policy',ir.get('mineru_content_policy'), mineru_ir.MINERU_CONTENT_POLICY)
blocks={b['block_id']:b for b in ir['blocks']}
n=0
for c in pj['chunks']:
    ref=c.get('source_ref') or {}
    if ref.get('unit_kind')!='block': continue
    b=blocks.get(ref.get('block_id'))
    st=(b.get('source_ref') or {}).get('source_type')
    if st not in ('mineru_document_block','structured_page_text_fallback'): continue
    if str(b.get('block_kind') or '').lower() in VISUAL_BLOCK_KINDS: continue
    if str(b.get('role_hint') or '').lower() in {'header','footer','page_number'}: continue
    bd=b.get('source_boundary_receipt') or {}
    cb=ref.get('source_boundary_receipt')
    exp=retrieval_source_boundary(b)
    fails=[]
    if cb!=exp: fails.append(('chunk!=rsb', sorted(set(json.dumps(cb,sort_keys=True,ensure_ascii=False).split(','))^set(json.dumps(exp,sort_keys=True,ensure_ascii=False).split(',')))[:6]))
    if bd.get('page_no')!=c.get('page_no'): fails.append('page')
    if bd.get('bbox')!=ref.get('bbox'): fails.append(('bbox ref',bd.get('bbox'),ref.get('bbox')))
    if bd.get('bbox')!=b.get('bbox'): fails.append(('bbox blk',bd.get('bbox'),b.get('bbox')))
    if bd.get('source_file_sha256')!=ir.get('source_file_sha256'): fails.append('sha')
    if bd.get('source_item_id')!=b.get('source_item_id'): fails.append(('item',bd.get('source_item_id'),b.get('source_item_id')))
    print(ref.get('block_id')[:20], bd.get('status'), bd.get('contract_version'), fails[:3]); n+=1
    if n>6: break
