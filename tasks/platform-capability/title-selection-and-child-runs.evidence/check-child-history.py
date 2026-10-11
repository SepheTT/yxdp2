import sys, subprocess, unittest, json
from tests.support import test_env
import app.services.chat_content_work_context_service as content
import app.services.tool_runtime.orchestration_tools as tools
ref=sys.argv[1]
for module in [content,tools]:
    path="backend/"+module.__name__.replace(".","/")+".py"
    source=subprocess.check_output(["git","show",ref+":"+path],text=True)
    exec(compile(source,path,"exec"),module.__dict__)
names=["tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner.test_default_agent_child_"+suffix for suffix in ["cancelled_terminates_parent_without_continuation","failure_is_observed_and_locks_native_side_effects","success_is_observed_and_parent_continues"]]
result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(names))
print(json.dumps({"ref":ref,"tests":result.testsRun,"failures":len(result.failures),"errors":len(result.errors),"skips":len(result.skipped)}))
raise SystemExit(0 if result.wasSuccessful() else 1)
