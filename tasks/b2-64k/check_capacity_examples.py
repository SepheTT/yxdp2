"""Validate illustrative admin policies, in memory, with the existing owner."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

from readonly import configure, database


def main():
    configure()
    from app.services.packet_v2_capacity import freeze_capacity
    from app.services.packet_v2_contract import approved_generation_defaults
    with database() as conn:
        row = conn.execute('SELECT model_capacity FROM llm_model_registry WHERE model_name=%s',
            ('qwen3.6-35b-a3b',)).fetchone()
    current = row['model_capacity']
    examples = []
    for mode in ('disabled_total16k', 'bounded_visible12k_thinking4k'):
        capacity = deepcopy(current)
        capacity.update(accepted_input_tokens=49152, effective_input_tokens=40000,
            output_tokens=16384, source='ILLUSTRATION_ONLY: requires gateway validation and admin approval')
        policy = capacity['packet_v2']
        policy.update(context_window_tokens=65536, engineering_input_cap=40000,
            thinking_modes=['enabled', 'disabled'], thinking_transport='top_level_enable_thinking',
            max_tokens_semantics='total_output', total_output_limit_tokens=None,
            thinking_output_limit_tokens=None, thinking_budget_max_tokens=None,
            thinking_budget_transport='unsupported', output_bound_source=None)
        defaults = policy['authoring_defaults']
        defaults.update(thinking='disabled', thinking_budget=None, max_tokens=16384,
            output_reserve_tokens=16384)
        defaults['narrative_preparation'].update(thinking='enabled', thinking_budget=None,
            max_tokens=16384, output_reserve_tokens=16384)
        if mode.startswith('bounded'):
            policy.update(max_tokens_semantics='visible_output', total_output_limit_tokens=16384,
                thinking_output_limit_tokens=4096, thinking_budget_max_tokens=4096,
                thinking_budget_transport='top_level_thinking_budget',
                output_bound_source='ILLUSTRATION_ONLY: gateway must enforce reasoning <=4096')
            defaults.update(thinking='enabled', thinking_budget=4096, max_tokens=12288)
            defaults['narrative_preparation'].update(thinking='enabled', thinking_budget=4096, max_tokens=12288)
        approved_generation_defaults(defaults)
        runtime = dict(defaults, model='qwen3.6-35b-a3b')
        target = SimpleNamespace(model_capacity=capacity)
        frozen = freeze_capacity(target, runtime)
        stage = deepcopy(runtime)
        for key in ('thinking', 'thinking_budget', 'max_tokens', 'output_reserve_tokens'):
            if defaults['narrative_preparation'].get(key) is not None:
                stage[key] = defaults['narrative_preparation'][key]
        stage_frozen = freeze_capacity(target, stage)
        examples.append(dict(name=mode, gateway_verified=False, model_capacity=capacity,
            code_validation=dict(judgement_input_budget=frozen['input_budget'],
                judgement_output_reserve=frozen['output_reserve_tokens'], request_options=frozen['request_options'],
                preparation_input_budget=stage_frozen['input_budget'],
                preparation_request_options=stage_frozen['request_options'])))
    Path(__file__).with_name('model-capacity-examples.json').write_text(
        json.dumps(examples, ensure_ascii=False, indent=2)+'\n')
    for value in examples:
        print(value['name'], value['code_validation'])


if __name__ == '__main__':
    main()
