from tests.support import test_env
import json,unittest
from pathlib import Path
from app.core.database import get_conn,fetch_one
from app.services.skill_service import create_skill
modules=json.loads((Path(__file__).parent/'related-modules.json').read_text())['modules']
runner=unittest.TextTestRunner(verbosity=2)
results=[]
for module in modules:
 if module=='tests.unit.test_ecl_events_trace':
  with get_conn() as conn:
   if fetch_one(conn,'SELECT skill_id FROM skills LIMIT 1') is None:
    create_skill(conn,{'skill_name':'isolated-ecl-fixture','skill_code':'isolated-ecl-fixture','skill_category':'general','applicable_review_type':'general','execution_profile':'general_flexible'})
   conn.commit()
 results.append(runner.run(unittest.defaultTestLoader.loadTestsFromName(module)))
summary={'modules':len(results),'tests':sum(r.testsRun for r in results),'failures':sum(len(r.failures) for r in results),'errors':sum(len(r.errors) for r in results),'skipped':sum(len(r.skipped) for r in results),'skip_reasons':[reason for r in results for _,reason in r.skipped]}
(Path(__file__).parent/'related-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
print('related summary',summary)
raise SystemExit(0 if all(r.wasSuccessful() for r in results) else 1)
