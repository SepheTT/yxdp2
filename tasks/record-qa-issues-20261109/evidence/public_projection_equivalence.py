"""Compare public outputs and QA selection against the actual approved Git base.
Synthetic fixtures only, isolated test DB bootstrap, no provider or live data.
"""
from pathlib import Path
import subprocess
import json
import types
import copy
import tests  # Install existing isolated test environment before app imports.
from app.services import patient_record_medication_tool as current
from app.services import patient_record_sourceqa_facts as facts
from tests.unit.test_patient_record_medication_tool import fixture, sourceqa_fixture
old = types.ModuleType('base_medication_tool')
old.__file__ = current.__file__
code = subprocess.check_output(['git', 'show', '7fc297182:backend/app/services/patient_record_medication_tool.py'], text=True)
exec(compile(code, '<git-base-medication-tool>', 'exec'), old.__dict__)
def outcome(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ValueError as exc:
        return (type(exc).__name__, str(exc))
checks = 0
for raw in (fixture(), sourceqa_fixture(), sourceqa_fixture(600)):
    for partition in (None, *current.PARTITIONS):
        for detail in (False, True):
            for cursor in (0, 1):
                args = current.MedicationInput(partition=partition, detail=detail, cursor=cursor)
                assert old.slim_list(raw, args) == current.slim_list(raw, args)
                for material_sources in (False, True):
                    assert outcome(old.bounded_list, raw, args, material_sources=material_sources) == outcome(current.bounded_list, raw, args, material_sources=material_sources)
                    checks += 1
    view = facts.medication_view(raw, '抗菌药？')
    before = old.slim_list(view, current.MedicationInput().model_copy(update={'page_size':max(1, len(view['items']))}))['items']
    projection = current.SourceQAMedications(view)
    new = facts.select_medications(projection.navigation, '抗菌药？')
    expected = facts.select_medications(before, '抗菌药？')
    assert [r['entry_id'] for r in new[0]] == [r['entry_id'] for r in expected[0]]
    assert new[1:] == expected[1:]
    assert [r['entry_id'] for r in projection.navigation] == [r['entry_id'] for r in before]
    checks += 1
out = dict(base='7fc297182', assertions=checks, result='PASS',
           fixture_entry_ids=[r['entry_id'] for r in old.slim_list(fixture(), current.MedicationInput())['items']])
Path(__file__).with_suffix('.json').write_text(json.dumps(out, indent=2)+'\n')
print(json.dumps(out))
