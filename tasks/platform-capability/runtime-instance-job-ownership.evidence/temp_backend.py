"""Isolated API: normal transport and domain recovery, no global bootstrap/repair."""
import asyncio
from contextlib import asynccontextmanager

from app.main import app
from app.core.database import get_conn
from app.core.config import get_settings
from app.services.agent_runtime_async_tool_service import reconcile_async_tool_jobs
from app.services.agent_default_tool_executor_service import enqueue_agent_runtime_tool_jobs

import request_budget  # installs the shared request cap in this process

async def recover():
    while True:
        def scan():
            with get_conn() as conn:
                relation = conn.execute('SELECT to_regclass(%s) AS relation',
                    (get_settings().agent_runtime_pg_schema + '.agent_operation_index',)).fetchone()
                if relation['relation'] is None:
                    return []
                ids = reconcile_async_tool_jobs(conn)
                conn.commit()
                return ids
        ids = await asyncio.to_thread(scan)
        if ids:
            await enqueue_agent_runtime_tool_jobs(ids)
        await asyncio.sleep(1)

@asynccontextmanager
async def lifespan(_app):
    app.state.startup_complete = True
    task = asyncio.create_task(recover())
    try:
        yield
    finally:
        task.cancel()
        try: await task
        except asyncio.CancelledError: pass

app.router.lifespan_context = lifespan
