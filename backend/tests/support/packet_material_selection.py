"""Synthetic selection approvals and request-only stubs."""
from copy import deepcopy
import json
from types import SimpleNamespace

from tests.support.packet_v2 import frozen, row, snapshot, LOC
from app.services.packet_fact_preparation import prepare_sets
from app.services.packet_v2_capacity import freeze_capacity
from app.services.packet_v2_contract import selection_profile


def selection_frozen():
    f = frozen(modern=True)
    cfg = f['runtime_config']
    cfg['background_selection'] = dict(thinking='disabled', max_tokens=8192,output_reserve_tokens=8192)
    defaults = deepcopy(cfg)
    defaults.pop('model')
    for key in ('thinking_budget','output_reserve_tokens','stage_token_limit','authorized_batch_token_limit','tokenizer'):
        defaults.setdefault(key,None)
    for key in ('thinking','thinking_budget','max_tokens','output_reserve_tokens'):
        defaults['narrative_preparation'].setdefault(key,None)
    cap = f['capacity_contract']
    policy = deepcopy(cap['approved_policy'])
    policy['authoring_defaults'] = defaults
    f['capacity_contract'] = freeze_capacity(SimpleNamespace(model_capacity=dict(accepted_input_tokens=cap['route_input_limit'],
        effective_input_tokens=cap['route_input_limit'], output_tokens=cap['output_capability_tokens'],
        source=cap['capacity_source'],packet_v2=policy)),cfg)
    f['background_selection'] = dict(schema_version='background-selection/v1',mode='author_relevant',
        candidate_source_set_refs=['peers'],check_ids=['c1','c2','c3'],
        author_requirement=dict(facts='合成背景原话',limit='保留合成限定',overview='limited',source_locator=LOC))
    f['selection_profile'] = selection_profile(f)
    return f


def fixture(n=5):
    f = selection_frozen()
    rows = [row(i,name='甲' if i==1 else '乙') for i in range(1,n+1)]
    s = snapshot(rows[:1])
    sets = prepare_sets(rows,f['fact_preparation'],complete=True)
    return f,s,sets


def response(segment, decisions=None, **extra):
    values = decisions if decisions is not None else [dict(id=r['id'],decision='exclude',reason='合成无关') for r in segment['candidates']]
    return dict(content=json.dumps(dict(decisions=values),ensure_ascii=False),finish_reason='stop',**extra)
