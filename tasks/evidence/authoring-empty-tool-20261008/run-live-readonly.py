import sys,os,runpy
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'backend'))
from app.core.config import _load_env_file
for p in (Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.env'),Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.env')):
    _load_env_file(p)
os.environ['PGOPTIONS']='-c default_transaction_read_only=on'
runpy.run_path('scripts/validate_general_authoring_fixtures.py',run_name='__main__')
