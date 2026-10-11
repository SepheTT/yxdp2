import live_call_cap
from app.main import app
# Isolated instance: skip global startup repair/migrations/schedulers.
app.state.startup_complete = True
# Capture only measured byte counts and rejection codes, never payload or bindings.
import json, os
from pathlib import Path
import app.api.internal.agent_runtime as internal
_original_start = internal.start_host_round
def measured_start(*args, **kwargs):
    record = {k: kwargs.get(k) for k in ('runtime_run_id', 'round_number', 'input_bytes')}
    try:
        result = _original_start(*args, **kwargs)
        record['authorized'] = True
        return result
    except Exception as exc:
        record.update(authorized=False, error_code=getattr(exc, 'code', type(exc).__name__))
        raise
    finally:
        with (Path(os.environ['AGENT_MODEL_EVALUATION_CAPTURE_DIR']).parent / 'measurements.jsonl').open('a') as log:
            log.write(json.dumps(record) + '\n')
internal.start_host_round = measured_start
from app.services import agent_model_gateway_service as gateway
_original_admit = gateway._admit_chat_input
def measured_admit(request, target):
    from app.llm.chat_stream import _build_payload
    from app.services.material_blocks.run_budget import estimate_tokens
    from app.services.runtime_limits import capacity_limits
    options = request.get('options') or {}
    payload, _ = _build_payload(target, messages=gateway._openai_messages(request['context']), tools=gateway._openai_tools(request['context']), temperature=options.get('temperature'), max_tokens=options.get('maxTokens'), parallel_tool_calls=options.get('parallelToolCalls'), tool_choice=options.get('toolChoice'))
    record = {'run_id':request['run_id'],'estimated_input':estimate_tokens(payload),'capacity':(target.source_context.get('_runtime_capacity') or capacity_limits(target))['S']}
    try:
        result = _original_admit(request, target)
        record['admitted'] = True
        return result
    except Exception as exc:
        record.update(admitted=False,error_code=getattr(exc,'code',type(exc).__name__))
        raise
    finally:
        with (Path(os.environ['AGENT_MODEL_EVALUATION_CAPTURE_DIR']).parent / 'admissions.jsonl').open('a') as log:
            log.write(json.dumps(record) + '\n')
gateway._admit_chat_input = measured_admit
