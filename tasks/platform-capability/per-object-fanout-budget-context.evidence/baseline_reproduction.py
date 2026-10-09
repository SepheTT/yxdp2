"""Read-only replay of the exact HEAD failures; no model transport."""
from tests.support import test_env  # noqa: F401
import json
import subprocess
import sys
import types
from types import SimpleNamespace
from unittest.mock import patch
from psycopg.errors import LockNotAvailable
from app.services.material_blocks.run_budget import RunBudget, budget_scope, ACTIVE
from app.services.material_blocks.transaction import retry_locked
from app.services.tool_loop_budget import ToolLoopBudget
from app.services.check_items_contract import PER_OBJECT_MARKER
from tests.unit.test_record_per_object_fanout import item_version


def baseline(name, path):
    code = subprocess.check_output(['git','show','HEAD:'+path], text=True)
    module = types.ModuleType(name)
    sys.modules[name] = module
    exec(compile(code, path, 'exec'), module.__dict__)
    return module


dispatcher = baseline('baseline_dispatch', 'backend/app/services/workflow_item_dispatch.py')
reader_module = baseline('baseline_reader', 'backend/app/services/tool_runtime/bound_document_input.py')
limits = baseline('baseline_limits', 'backend/app/services/runtime_limits.py')
parent = RunBudget()
seen = []
def worker():
    seen.append(ACTIVE.get() is parent)
    return retry_locked(None, lambda:(_ for _ in ()).throw(LockNotAvailable()))
def start(i,pool):return dispatcher.ItemTask(i,i,pool.submit(worker))
def observe(task,stopping):
    if not task.future.done():return False
    task.future.result()
    return True
errors = {}
with budget_scope(parent):
    try:
        dispatcher.dispatch_items([0],concurrency=3,start=start,observe=observe,
            check=lambda:None,cancel=lambda *a:None,grace_seconds=0,poll_seconds=.001)
    except RuntimeError as exc:
        errors['worker'] = str(exc)
reader = reader_module.BoundDocumentInput.__new__(reader_module.BoundDocumentInput)
reader.conn = None
reader.cancelled = lambda:False
reader.loop_budget = ToolLoopBudget(SimpleNamespace())
reader.context = dict(general_run_id='child',encounter_id='e',version_id='v',parse_run_id='p')
reader.tool_set = SimpleNamespace(dispatch=lambda *a:retry_locked(None,lambda:(_ for _ in ()).throw(LockNotAvailable())))
with budget_scope(None):
    try:reader._dispatch('patient_record_read_original', {})
    except RuntimeError as exc:errors['bound_reader'] = str(exc)
version = item_version(4)
version['skill_config']['record_reading_contract'] = PER_OBJECT_MARKER
target = SimpleNamespace(model_name='fixture',resolved=SimpleNamespace(model_capacity=None))
with patch('app.services.patient_record_models.resolve_skill_run_model',return_value=target):
    frozen = limits.freeze_version(None,version,record=True)
loop = ToolLoopBudget(SimpleNamespace())
limits.apply_budget(loop,frozen,objects=21)
assert seen == [False]
assert all('no_run_budget' in value and '1次' in value for value in errors.values())
assert loop.frozen_limits['concurrency'] == 1 and loop.frozen_limits['T'] == 19500
print(json.dumps(dict(parent_budget_present=True,worker_received_parent_budget=seen[0],
    errors=errors,baseline_q=frozen['concurrency'],baseline_s1_T=loop.frozen_limits['T']),ensure_ascii=False,indent=2))
