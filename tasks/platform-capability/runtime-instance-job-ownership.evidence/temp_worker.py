"""Normal ARQ worker, with outcome-only evidence after ordinary execution."""
import json
import os
from pathlib import Path
import request_budget  # count retrieval model requests as well
from app.worker import run_agent_runtime_tool_job as ordinary_execute
from app.services.sandbox_arq_utils import get_arq_redis_settings

async def run_agent_runtime_tool_job(ctx, invocation_id):
    result = await ordinary_execute(ctx, invocation_id)
    with Path(os.environ['RTI_WORKER_EVIDENCE']).open('a') as log:
        log.write(json.dumps({'instance': os.environ['RTI_INSTANCE'], 'pid': os.getpid(),
                              'invocation_id': invocation_id, 'status': result.get('status'),
                              'receipt_written': bool(result.get('receipt_id')),
                              'claimed': result.get('claimed')}) + '\n')
    return result

class TempWorker:
    functions = [run_agent_runtime_tool_job]
    redis_settings = get_arq_redis_settings()
    max_jobs = 2
    job_timeout = 900
    max_tries = 1
