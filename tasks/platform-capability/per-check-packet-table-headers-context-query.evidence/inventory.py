"""Read-only live inventory; publish explicit structure/count/page whitelist only."""
import sys,json,logging,hashlib
from pathlib import Path
logging.disable(logging.CRITICAL)
ROOT=Path(__file__).resolve().parents[3];sys.path[:0]=[str(ROOT/'backend'),str(ROOT)]
from app.core.database import get_conn,fetch_one,loads_json
from app.services.patient_record_run_context import start_run_context
from app.services.tool_runtime.bound_record_reader import BoundRecordReader
from app.services import patient_record_access as access,patient_record_search as search,patient_record_tools as originals
HERE=Path(__file__).resolve().parent
with get_conn() as c:
 c.execute('SET TRANSACTION READ ONLY')
 v=fetch_one(c,'SELECT * FROM skill_versions WHERE skill_version_id=%s',('48a93a9a-a6d1-49ad-8640-da8209224c5c',))
 ctx,rv,run=start_run_context(c,'0695866a-0103-4442-a3c4-e903da33b424')
 docs=BoundRecordReader.sections(ctx)
 allowed={'手术记录','麻醉记录','入院记录','体温单','病案首页','护理执行单','给药记录','手术护理记录','护理记录','护理记录单','输液记录','医嘱执行单'}
 groups={t:[d for d in docs if d.get('document_type')==t] for t in allowed}
 tables=[]
 for page_no in [59,61]:
  page=access.page_content(c,rv,run,page_no,view='all')
  for u in page['units']:
   if u.get('unit_type')!='table':continue
   raw=(u.get('table_ref') or {}).get('raw_structure') or {}
   text=search.physical_text(u,'table_text');header=originals.table_header(u,text,'table_text')
   tables.append(dict(page_no=page_no,has_html=bool(raw.get('html')),has_rows=bool(raw.get('rows')),has_explicit_header=bool(header),header_chars=len(header),physical_chars=len(text),structure_defect=bool(u.get('structure_defect'))))
 out=dict(draft_exists=bool(v),published=bool(v['is_published']),runtime_mode=v['runtime_mode'],execution_protocol=v['execution_protocol'],check_count=len(loads_json(v['output_schema_json'],{})['result_contract']['checks']),directory_complete=ctx['directory']['document_structure']['status']=='complete',document_types=[dict(document_type=t,count=len(ds),pages=sorted({n for d in ds for n in range(d.get('start_page') or 0,(d.get('end_page') or 0)+1) if n})) for t,ds in sorted(groups.items())],execution_variant_count=sum(any(term in (d.get('document_type') or '') for term in ('护理','执行','给药','输液')) for d in docs),other_document_count=sum(d.get('document_type') not in allowed for d in docs),tables=tables,skill_count=fetch_one(c,'SELECT count(*) AS n FROM skills')['n'],package_count=fetch_one(c,'SELECT count(*) AS n FROM skill_packages')['n'],kb_binding_count=fetch_one(c,'SELECT count(*) AS n FROM skill_kb_bindings WHERE skill_id=%s AND enabled', (v['skill_id'],))['n'],rule_collection_count=fetch_one(c,'SELECT count(*) AS n FROM rule_collections')['n'])
 HERE.joinpath('inventory.json').write_text(json.dumps(out,ensure_ascii=False,indent=2))
 print('inventory_saved')
