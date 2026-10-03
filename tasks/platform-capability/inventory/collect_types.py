import json
import collect_inventory as ci

ci.queries=json.loads((ci.OUT/'queries.json').read_text())
for env in ['local','middle']:
    f=ci.OUT/f'metadata-{env}.json';d=json.loads(f.read_text())
    q="SELECT skill_version_id,jsonb_path_query_array("+ci.jsonexpr('input_schema_json')+",'$.fields[*].type') AS input_types,jsonb_path_query_array("+ci.jsonexpr('output_schema_json')+",'$.fields[*].type') AS output_types,"+ci.jsonexpr('authoring_meta_json')+"->>'evidence_required' AS evidence_required,"+ci.jsonexpr('tool_runtime_tools_json')+"->'enabled_tools' AS declared_host_tools FROM skill_versions ORDER BY skill_version_id"
    d['Q26-version-types']=ci.sql(env,'Q26-version-types',q)
    f.write_text(json.dumps(d,ensure_ascii=False,indent=2))
    print(env,len(d['Q26-version-types']),flush=True)
    (ci.OUT/'queries.json').write_text(json.dumps(ci.queries,ensure_ascii=False,indent=2))
