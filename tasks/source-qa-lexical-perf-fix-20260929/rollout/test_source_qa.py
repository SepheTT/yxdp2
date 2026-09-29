import backend.tests
import unittest,json
from pathlib import Path
root=Path(__file__).resolve().parents[3]
paths=sorted((root/'backend/tests').rglob('test_source_qa_*.py'))
names=['.'.join(p.relative_to(root).with_suffix('').parts)for p in paths]
r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(names))
out={'modules':names,'tests_run':r.testsRun,'passed':r.testsRun-len(r.failures)-len(r.errors)-len(r.skipped),'failures':[(str(t),e)for t,e in r.failures],'errors':[(str(t),e)for t,e in r.errors],'skipped':[(str(t),e)for t,e in r.skipped]}
Path(__file__).with_name('00-source-qa-tests.json').write_text(json.dumps(out,ensure_ascii=False,indent=2))
raise SystemExit(not r.wasSuccessful())
