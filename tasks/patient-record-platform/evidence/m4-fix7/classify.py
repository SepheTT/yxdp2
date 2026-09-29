"""Read-only grouping of adjudicated-r14 disagreements on complete pages."""
import json
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2] / 'evaluation'
OUT = Path(__file__).resolve().parent
coverage = json.loads((ROOT / 'transcript-coverage.json').read_text())
rows = []
for sample in coverage:
    verdicts = json.loads((ROOT / f'adjudication-applied-r14/{sample}.json').read_text())
    for item in json.loads((ROOT / f'disagreements/{sample}.json').read_text()):
        if coverage[sample].get(str(item['page']), {}).get('complete'):
            rows.append({'sample': sample, **item, 'adjudication': verdicts.get(item['id'])})
counts = Counter((r['dimension'], r['type'], tuple(sorted(r.get('different_fields', [])))) for r in rows)
summary = {'total': len(rows), 'by_sample': dict(Counter(r['sample'] for r in rows)),
           'groups': [{'dimension': d, 'type': t, 'different_fields': list(fs), 'count': n}
                      for (d, t, fs), n in counts.most_common()]}
(OUT / 'classification.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n')
(OUT / 'complete-disagreements.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2)+'\n')
print(json.dumps(summary, ensure_ascii=False, indent=2))
