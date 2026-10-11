import json,os,re
from pathlib import Path
out=Path(__file__).resolve().parent
sensitive=[v for k,v in os.environ.items() if re.search(r"(?i)(KEY|TOKEN|SECRET|PASSWORD|PASS|DSN)",k) and len(v)>=8]
fields=re.compile(r"(?i)^(authorization|api[-_]?key|secret|password|dsn|connection_string|access_token|refresh_token)$")
results=[]
def count_fields(value):
 if isinstance(value,dict): return sum(bool(fields.match(k)) for k in value)+sum(count_fields(v) for v in value.values())
 if isinstance(value,list): return sum(count_fields(v) for v in value)
 return 0
for phase in ['before','after','final','verified']:
 paths=list((out/phase/'captures').glob('*.json'))
 matches=field_count=url_count=forbidden=0
 for path in paths:
  raw=path.read_text();data=json.loads(raw)
  matches+=sum(v in raw for v in sensitive)
  field_count+=count_fields(data)
  url_count+=len(re.findall(r"[a-z]+://[^/\s]+:[^/\s]+@",raw))
  forbidden+=int(any('minimax' in str(data.get('request',{}).get(field,'')).lower() for field in ['model_name','model_id','provider_id','api_base']))
 results.append({'phase':phase,'captures':len(paths),'known_credential_matches':matches,'suspicious_credential_fields':field_count,'embedded_url_credentials':url_count,'forbidden_route_count':forbidden,'completed_captures':sum(json.loads(p.read_text()).get('completed') is True for p in paths)})
(out/'capture-security-audit.json').write_text(json.dumps(results,indent=2));print(json.dumps(results))
