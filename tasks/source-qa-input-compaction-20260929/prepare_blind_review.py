import hashlib,json
from pathlib import Path
P=Path(__file__).parent
rows=list(map(json.loads,(P/'generation.jsonl').open()))
assert rows[-1]['type']=='complete' and rows[-1]['generation_calls']==10
results={(r['number'],r['label']):r for r in rows if r['type']=='result'}
assert len(results)==10
items=json.loads((P/'inputs.json').read_text());packet=[]
for i in items:
 packet.append('# Q'+str(i['number'])+' '+i['question'])
 for label in ['X','Y']:
  r=results[i['number'],label]
  packet.append('## '+label+'\n\n'+r['raw']+'\n\nProduction parse: '+('success' if r['parse_error'] is None else r['parse_error']))
(P/'blind-answers.md').write_text('\n\n'.join(packet))
(P/'blind-lock.json').write_text(json.dumps({'mapping_sha256':hashlib.sha256((P/'sealed-mapping.json').read_bytes()).hexdigest(),'answers_sha256':hashlib.sha256((P/'blind-answers.md').read_bytes()).hexdigest(),'results':10,'instruction':'Do not read mapping or metrics until blind-review.md is written and hashed.'},indent=2))
print('10 answers prepared without revealing mapping or metrics')
