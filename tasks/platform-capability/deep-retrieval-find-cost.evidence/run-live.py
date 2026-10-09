"""Keep the isolated single Q05 run serial with local test suites."""
import fcntl
import json
import subprocess
import sys
import time
from pathlib import Path

import psycopg
from app.core.config import get_settings

OUT = Path(__file__).resolve().parent
with open('/tmp/yxdp2-test-all.lock', 'w') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    with psycopg.connect(get_settings().pg_dsn, autocommit=True) as conn:
        conn.execute('SET default_transaction_read_only=on')
        while True:
            count = conn.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
            with (OUT / 'test-gate.jsonl').open('a') as log:
                log.write(json.dumps(dict(at=time.time(), mode='live', pg_stat_activity=count)) + '\n')
            print('live pg_stat_activity', count, flush=True)
            if count < 45:
                break
            time.sleep(60)
    # Final timing evidence is collected without a concurrent local test suite.
    started = time.time()
    subprocess.run([sys.executable, str(OUT / 'replay-cost.py')], check=True)
    (OUT / 'benchmark-lock.json').write_text(json.dumps(dict(
        shared_lock='/tmp/yxdp2-test-all.lock', started_at=started,
        finished_at=time.time(), pg_stat_activity=count)))
    result = subprocess.run([sys.executable, str(OUT / 'live.py')])
    sys.exit(result.returncode)
