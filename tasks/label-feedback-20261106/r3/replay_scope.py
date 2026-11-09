"""Compare baseline and current pure resolution on recorded, verbatim questions."""
import json
from pathlib import Path
import subprocess
import sys
import types

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'backend'))
from app.services.agent_composable_delivery_service import freeze_delivery_requirement
fixture = json.loads((ROOT / 'backend/tests/fixtures/source_qa_scope_real.json').read_text())
baseline = types.ModuleType('baseline_scope')
exec(subprocess.check_output(['git', 'show', '623e08b9c:backend/app/services/agent_composable_delivery_service.py'],
    cwd=ROOT, text=True), baseline.__dict__)
review_baseline = types.ModuleType('review_baseline_scope')
exec(subprocess.check_output(['git', 'show', '0708b73ae:backend/app/services/agent_composable_delivery_service.py'],
    cwd=ROOT, text=True), review_baseline.__dict__)
results = []
for case in fixture['cases']:
    arguments = {'selected_document_ids': case['selected_document_ids']} if 'selected_document_ids' in case else {}
    before = baseline.freeze_delivery_requirement(case['question'], fixture['documents'], **arguments)
    after = freeze_delivery_requirement(case['question'], fixture['documents'], **arguments)
    review_before = review_baseline.freeze_delivery_requirement(case['question'], fixture['documents'], **arguments)
    results.append(dict(**case, before=before, before_review_fix={k: review_before[k] for k in
        ('target_document_ids', 'needs_clarification')}, after=after,
        effective_selected_targets=case.get('selected_document_ids') if not after['target_document_ids'] else None))
(Path(__file__).parent / 'scope-replay.json').write_text(json.dumps(results, ensure_ascii=False, indent=2) + '\n')
for item in results:
    print(item['case'], item['seq'], [i[:8] for i in item['before']['target_document_ids']], item['before']['needs_clarification'],
        '->', [i[:8] for i in item['after']['target_document_ids']], item['after']['needs_clarification'])
