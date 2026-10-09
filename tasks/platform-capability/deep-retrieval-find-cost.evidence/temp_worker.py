from app.worker import run_agent_runtime_tool_job
from app.services.sandbox_arq_utils import get_arq_redis_settings
class TempWorker:
    functions = [run_agent_runtime_tool_job]
    redis_settings = get_arq_redis_settings()
    max_jobs = 1
    job_timeout = 900
    max_tries = 1
