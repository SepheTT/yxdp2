import ast,hashlib,json
from pathlib import Path
r=Path(__file__).parent
snapshot=Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/source-qa-figure-indexing-check-20260929/01_live.json')
ir=json.loads(snapshot.read_text())['ir'];f=next(v for v in ir['figures'] if v['figure_id']=='dfigure_83216a18f2d0554d46e038a0');n=next(v for v in ir['figure_nodes'] if v['node_id']=='fnode_f7001d677a413a4b38716800')
objects={'ir':ir,'figure':f,'node':n,'receipt':f['extractor_receipt'],'crop':f['crop_transform']};reads={k:set() for k in objects}
tree=ast.parse(Path('backend/app/services/document_structure_contract.py').read_text())
for fn in tree.body:
 if not isinstance(fn,ast.FunctionDef) or fn.name not in ['figure_text_binding','figure_text_from_ref']:continue
 for node in ast.walk(fn):
  obj=key=None
  if isinstance(node,ast.Subscript) and isinstance(node.value,ast.Name) and isinstance(node.slice,ast.Constant):obj,key=node.value.id,node.slice.value
  if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr=='get' and isinstance(node.func.value,ast.Name) and node.args and isinstance(node.args[0],ast.Constant):obj,key=node.func.value.id,node.args[0].value
  if obj in reads and isinstance(key,str):reads[obj].add(key)
reads['figure'].add('page_order_index') # added projection emission branch
out={'snapshot_sha256':hashlib.sha256(snapshot.read_bytes()).hexdigest(),'fields':{obj:[{'field':key,'present':key in data,'type':type(data.get(key)).__name__} for key in sorted(reads[obj])] for obj,data in objects.items()}}
fixture=json.loads(Path('backend/tests/fixtures/source_qa_figure_text_real_ir.json').read_text())
assert all(fixture[k]==ir[k] for k in fixture if k not in ['blocks','tables','table_rows','table_cells','figures','figure_nodes','figure_edges'])
assert fixture['figures']==[f]
assert fixture['figure_nodes']==[v for v in ir['figure_nodes'] if v['figure_id']==f['figure_id']]
assert fixture['figure_edges']==[v for v in ir['figure_edges'] if v['figure_id']==f['figure_id']]
out['fixture_selected_values_unchanged']=True
(r/'06-field-audit.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
