"""Full FastAPI app, plus a snapshot-only ARQ worker; no product code edits."""
from __future__ import annotations

import os
import sys

from common import HERE, ROOT, install_env, save

allow_models = os.environ.get('B2_ACCEPT_ALLOW_MODELS') == '1'
settings = install_env(allow_models=allow_models)

# E1 is real (non-mock) configuration with an additional deny-by-default network
# boundary. It blocks provider/embedding/reranker traffic, including accidentally
# scheduled work, without replacing any model response or acceptance validator.
if not allow_models:
    def no_external_network(event, args):
        if event == 'socket.connect':
            address = args[1]
            if not (isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1', 'localhost') and address[1] in (5432, 6391)):
                raise PermissionError('B2 E1 network guard: only private DB and Redis are permitted')
    sys.addaudithook(no_external_network)

from app.services import sandbox_resource_janitor


def disabled_janitor(*args, **kwargs):
    return {'docker_available': False, 'error': 'disabled_by_b2_accept_harness', 'scanned': 0, 'removed': 0, 'failed': 0}


sandbox_resource_janitor.janitor_cleanup_sandbox_resources = disabled_janitor
# The full application's two registry startup-only helpers otherwise add a
# DeepSeek candidate and an authoring route to an intentionally minimal DB.
# Neither helper is a runtime resolver; leave all real routing/qualification
# validators unchanged so Claude still has to verify sol A's product fix.
from app.services import llm_registry_service


def disabled_registry_seed(*args, **kwargs):
    return {'changed': False, 'reason': 'b2_accept_explicit_admin_configuration_only'}


llm_registry_service.sync_registry_models_from_settings = disabled_registry_seed
llm_registry_service.ensure_general_authoring_task_route = disabled_registry_seed
save(ROOT / 'pids' / ('effective-' + sys.argv[1] + '.json'), {
    'pid': os.getpid(), 'database': 'yxdp2_b2_accept', 'storage_root': str(settings.storage_root),
    'redis_url': settings.redis_url, 'mock': settings.llm_mock_mode, 'models_enabled': allow_models,
    'sandbox_janitor': 'disabled; zero Docker scans', 'env_files_loaded': False,
    'registry_startup_sync': 'disabled; explicit admin configuration only',
})

if sys.argv[1] == 'backend':
    import uvicorn
    uvicorn.run('app.main:app', host='127.0.0.1', port=8111, access_log=False, reload=False)
elif sys.argv[1] == 'snapshot-worker':
    from arq import cron
    from arq.worker import run_worker
    from arq.connections import RedisSettings
    from app.services.patient_record_snapshots import dispatch_snapshots, run_snapshot_sync
    import asyncio

    async def run_snapshot(ctx, operation_id):
        # Same deterministic production owner, in this guarded process; no child
        # interpreter can lose the E1 network/environment boundary.
        await asyncio.to_thread(run_snapshot_sync, operation_id)

    class SnapshotWorkerSettings:
        functions = [run_snapshot]
        cron_jobs = [cron(dispatch_snapshots, name='b2:dispatch_snapshots', second=set(range(0, 60, 5)), run_at_startup=True)]
        redis_settings = RedisSettings.from_dsn(settings.redis_url)
        queue_name = 'arq:patient_record_parse'
        max_jobs = 1
        job_timeout = 900
        keep_result = 0
        retry_jobs = False

    run_worker(SnapshotWorkerSettings)
else:
    raise SystemExit('Unknown role')
