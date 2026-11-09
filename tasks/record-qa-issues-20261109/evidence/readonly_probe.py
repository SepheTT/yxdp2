"""Local diagnostic only. No repository edits, model calls, or write transactions.
Run from repository root with PYTHONDONTWRITEBYTECODE=1 and the backend venv.
"""
import os, sys, json, time, re, hashlib, cProfile, pstats
from pathlib import Path
from contextlib import contextmanager
from collections import Counter, defaultdict
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT/'backend'))
os.chdir(ROOT)
import psycopg
from psycopg.rows import dict_row
from psycopg.conninfo import conninfo_to_dict
from app.core.config import get_settings, _load_env_file
# Main checkout supplies local connection settings only; all app code is this worktree.
MAIN = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
_load_env_file(MAIN / '.env')
_load_env_file(MAIN / 'backend/.env')
# Credentials are used only in memory and are never serialized or printed.
DSN = get_settings().pg_dsn
ci = conninfo_to_dict(DSN)
assert ci.get('host') in ('127.0.0.1', 'localhost', '::1'), 'NONLOCAL_DB_REFUSED'
assert str(ci.get('port', '5432')) == '5432', 'UNEXPECTED_DB_PORT'
SQL=[]
class ReadOnlyConn:
    def __init__(self, raw): self.raw=raw
    def execute(self, query, params=None):
        q=str(query); norm=' '.join(q.split())
        allowed = q.lstrip().upper().startswith(('SELECT ', 'SHOW ', 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY', 'SET LOCAL DEFAULT_TRANSACTION_READ_ONLY=ON'))
        assert allowed and not re.search(r'\b(FOR UPDATE|INSERT|DELETE|TRUNCATE|ALTER|CREATE|DROP|UPDATE)\b',q,re.I), 'WRITE_OR_LOCK_REFUSED'
        start=time.perf_counter()
        try: return self.raw.execute(query, params)
        finally: SQL.append(dict(query=norm, seconds=time.perf_counter()-start))
    def commit(self): self.raw.rollback() # Connection default is READ ONLY for every new transaction.
    def rollback(self): self.raw.rollback()
    def __getattr__(self,name): return getattr(self.raw,name)
@contextmanager
def ro_conn():
    c=psycopg.connect(DSN, row_factory=dict_row, options='-c default_transaction_read_only=on -c default_transaction_isolation=repeatable\\ read -c statement_timeout=30000 -c lock_timeout=1000')
    try: yield ReadOnlyConn(c)
    finally: c.rollback(); c.close()
import app.core.database as db
db.get_conn=ro_conn
RUNS=['3ea2638a-f264-4c81-ab6b-69384dd57d9d','e57e4528-0e76-430b-ab8f-c1b0d149846c','62bb4c65-1c79-4968-b721-5ffc85b8a035','afb6ccc4-71b9-498a-9b95-61362d5c808d']
def decode(x): return json.loads(x) if isinstance(x,str) else x

def load_run(rid):
    with ro_conn() as c:
        row=c.execute('SELECT qa_run_id,binding_id,context_json,state_json,created_at FROM patient_record_qa_runs WHERE qa_run_id=%s',(rid,)).fetchone()
    return row, decode(row['context_json']), decode(row['state_json'])

def write(name,data):
    (OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2,default=str)+'\n')
