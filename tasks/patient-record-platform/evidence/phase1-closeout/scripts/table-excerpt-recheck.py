# 用法：python table-excerpt-recheck.py  —— 只读复核 db-audit 的"出处摘录需复核"：
# 表格事实的摘录由同一行若干格子拼接而成，应能在该表某一行的格子文字中逐格找到。
# 预期：mismatch=0；输出写到 ../results/table-excerpt-recheck.json
import json, pathlib, psycopg
from psycopg.rows import dict_row
R = pathlib.Path(__file__).resolve().parents[1] / 'results'
d = json.loads((R / 'db-audit.json').read_text())
ids = [x['id'] for x in d['violations'] if x['check'] == '出处摘录需复核']
c = psycopg.connect('postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_dev', row_factory=dict_row)
c.execute('SET default_transaction_read_only=on')
j = lambda x: x if isinstance(x, (dict, list)) else json.loads(x)
n = lambda x: ''.join(str(x).split())
rows = c.execute("""SELECT s.source_id, s.payload_json, u.unit_type, u.content_json FROM encounter_fact_sources s
  JOIN encounter_facts f ON f.generation_id=s.generation_id AND f.occurrence_id=s.occurrence_id
  JOIN encounter_fact_generations g ON g.generation_id=f.generation_id
  JOIN document_content_units u ON u.parse_run_id=g.parse_run_id AND u.unit_id=s.unit_id
  WHERE s.source_id = ANY(%s)""", (ids,)).fetchall()
ok, bad = 0, []
for r in rows:
    ex = n(j(r['payload_json']).get('excerpt', ''))
    rs = j(r['content_json']).get('raw_structure') or {}
    table_rows = rs.get('rows') or []
    texts = [[n(cell if isinstance(cell, str) else (cell or {}).get('text', '')) for cell in row] for row in table_rows]
    hit = False
    for cells in texts:
        # 摘录 = 同一行若干非空格子按顺序拼接
        rest = ex
        for t in cells:
            if t and rest.startswith(t):
                rest = rest[len(t):]
        if ex and not rest:
            hit = True; break
        if ex and ex in ''.join(cells):
            hit = True; break
    if r['unit_type'] == 'table' and hit:
        ok += 1
    else:
        bad.append({'source_id': r['source_id'], 'unit_type': r['unit_type'], 'excerpt': j(r['payload_json']).get('excerpt', '')[:200]})
out = {'checked': len(rows), 'row_match': ok, 'mismatch': len(bad), 'mismatch_samples': bad[:30]}
(R / 'table-excerpt-recheck.json').write_text(json.dumps(out, ensure_ascii=False, indent=1))
print({k: out[k] for k in ('checked', 'row_match', 'mismatch')})
