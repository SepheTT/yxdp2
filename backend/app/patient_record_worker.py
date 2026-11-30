"""Dedicated bounded patient-record worker; never consumes KB ingest capacity."""
from arq import cron
from app.services.patient_record_job_process import initialise_dispatch
from arq.connections import RedisSettings
from app.core.config import get_settings
from app.services.patient_record_processing import QUEUE, JOB_SECONDS, dispatch_batches, run_batch, run_schedule_parse
from app.services.medcase_auto_read_service import dispatch_auto_reads, run_auto_read, run_auto_read_batch
from app.services.patient_record_snapshots import run_snapshot, dispatch_snapshots


from app.services.patient_record_structure_storage import run_structure, run_schedule_structure, dispatch as dispatch_structure


from app.services.patient_record_facts_storage import run_facts, run_schedule_facts, dispatch as dispatch_facts


from app.services.patient_record_sourceqa_jobs import run_sourceqa_index, run_schedule_sourceqa_index, dispatch as dispatch_sourceqa_index, dispatch_full as dispatch_sourceqa_index_full


# Both dispatchers are named `dispatch`; arq keys jobs by name, so names are explicit.
class PatientRecordWorkerSettings:
    on_startup = initialise_dispatch
    functions = [run_batch, run_structure, run_snapshot, run_schedule_structure, run_schedule_parse,
                 run_auto_read, run_auto_read_batch]
    cron_jobs = [cron(dispatch_batches, second={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55},
                      run_at_startup=True, unique=True),
                 cron(dispatch_structure, name='cron:dispatch_structure', second={2, 12, 22, 32, 42, 52},
                      run_at_startup=True, unique=True),
                 cron(dispatch_snapshots, name='cron:dispatch_snapshots', second={1, 11, 21, 31, 41, 51},
                      run_at_startup=True, unique=True),
                 cron(dispatch_auto_reads, name='cron:dispatch_auto_reads', second={3, 13, 23, 33, 43, 53},
                      run_at_startup=True, unique=True)]
    queue_name = QUEUE
    max_jobs = 1
    job_timeout = JOB_SECONDS
    keep_result = 0  # DB owns receipts; recovered batch IDs must be enqueueable.
    retry_jobs = False
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)


class PatientRecordFactsWorkerSettings:
    on_startup = initialise_dispatch
    from app.services.patient_record_facts_storage import QUEUE as queue_name
    functions = [run_facts, run_sourceqa_index, run_schedule_facts, run_schedule_sourceqa_index]
    cron_jobs = [cron(dispatch_facts, name='cron:dispatch_facts', second={4, 14, 24, 34, 44, 54},
                      run_at_startup=True, unique=True),
                 cron(dispatch_sourceqa_index, name='cron:dispatch_sourceqa_index', second={6, 16, 26, 36, 46, 56},
                      run_at_startup=True, unique=True),
                 cron(dispatch_sourceqa_index_full, name='cron:dispatch_sourceqa_index_full', minute={0}, second={8},
                      unique=True)]
    max_jobs = get_settings().patient_record_fact_max_jobs
    job_timeout = JOB_SECONDS
    keep_result = 0
    retry_jobs = False
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
