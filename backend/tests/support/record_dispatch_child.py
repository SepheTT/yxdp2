"""Spawn fixtures without starting the unittest bootstrap in a child process."""
import os
import builtins
builtins._yxdp2_test_mode = True
import threading
import time
from pathlib import Path


def blocked_child(marker, application_name):
    from app.core.database import get_conn
    with get_conn() as conn:
        conn.execute("SELECT set_config('application_name',%s,false)",(application_name,))
        conn.commit()
        threading.Thread(target=time.sleep,args=(120,),daemon=True).start()
        Path(marker).write_text(str(os.getpid()))
        conn.execute('SELECT pg_sleep(120)')


def fail_child():
    raise RuntimeError('TEST_CHILD_FAILURE')
