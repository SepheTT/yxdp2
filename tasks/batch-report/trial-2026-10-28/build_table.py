import json, sys
from openpyxl import Workbook
raw = json.load(open(sys.argv[1]))
out_rows = []
for it in raw:
    fr, ar = it['frozen'], it['ar']
    shape = ar['shape']
    row = {'对象': fr.get('group_key') or it['idx']}
    row[shape['conclusion']['label']] = ar.get('conclusion') or ('需人工核对' if ar.get('state') == 'manual_required' else '')
    for f in shape['fields']:
        row[f['label']] = ar['values'].get(f['key'], '')
    # original table columns: same across rows -> once; differing -> joined
    cols = []
    for r in fr['rows']:
        for k in r['fields']:
            if k not in cols: cols.append(k)
    for k in cols:
        vals = [str(r['fields'].get(k, '')) for r in fr['rows']]
        uniq = list(dict.fromkeys(vals))
        row['原表·' + k] = uniq[0] if len(uniq) == 1 else '；'.join(vals)
    out_rows.append(row)
header = list(dict.fromkeys(k for r in out_rows for k in r))
json.dump(out_rows, open(sys.argv[2], 'w'), ensure_ascii=False, indent=1)
wb = Workbook(); ws = wb.active; ws.title = '明细'
ws.append(header)
for r in out_rows: ws.append([r.get(h, '') for h in header])
wb.save(sys.argv[3])
print(len(out_rows), header)
