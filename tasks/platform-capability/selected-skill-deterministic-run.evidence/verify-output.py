import json,hashlib
from pathlib import Path
from app.core.database import get_conn,fetch_one
out=Path(__file__).parent
results=json.loads((out/'live-results.json').read_text())
proof=[]
with get_conn() as conn:
 conn.execute('SET TRANSACTION READ ONLY')
 for result in results:
  if result['tag'] not in ('A','B'):continue
  kid=result['children'][0]
  row=fetch_one(conn,'SELECT output FROM general_runs WHERE run_id=%s',(kid['run_id'],))
  text=row['output'] or ''
  proof.append({'tag':result['tag'],'run_id':kid['run_id'],'output_nonempty':bool(text.strip()),
   'all_three_synthetic_contraindications_present':all(term in text for term in ('过敏','肝功能不全','妊娠')),
   'output_chars':len(text),'output_sha256':hashlib.sha256(text.encode()).hexdigest()})
(out/'selected-output-check.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2))
print('selected output checks',[{'tag':p['tag'],'nonempty':p['output_nonempty'],'three_contraindications':p['all_three_synthetic_contraindications_present']} for p in proof])
