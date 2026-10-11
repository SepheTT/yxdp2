import live_call_cap
from app.services.agent_default_tool_executor_service import execute_agent_runtime_tool_job
from app.services.sandbox_arq_utils import get_arq_redis_settings
async def run_agent_runtime_tool_job(ctx, invocation_id):
    return await execute_agent_runtime_tool_job(ctx, invocation_id)
class IsolatedWorkerSettings:
    functions = [run_agent_runtime_tool_job]
    redis_settings = get_arq_redis_settings()
    max_jobs = 1
    job_timeout = 7200
