from tests.support import test_env
import subprocess, unittest
from app.services import agent_controlled_excerpt_tool_service as qfo
source=subprocess.check_output(['git','show','HEAD:backend/app/services/agent_controlled_excerpt_tool_service.py'],text=True)
exec(compile(source,'frozen-HEAD-excerpt-service','exec'),qfo.__dict__)
suite=unittest.defaultTestLoader.loadTestsFromName('backend.tests.unit.test_deep_retrieval_tool_deadline_closeout')
r=unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(0 if r.wasSuccessful() else 1)
