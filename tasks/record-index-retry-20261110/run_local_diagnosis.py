"""Local-only diagnostic entry; inherits the canonical checkout's config without copying secrets."""
import json
import logging
from pathlib import Path
import sys
logging.disable(logging.CRITICAL)
from app.core.config import _load_env_file
canonical=Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
_load_env_file(canonical/'.env')
_load_env_file(canonical/'backend/.env')
from scripts.ops.diagnose_record_indexes import main
if __name__ == '__main__':
    import app
    print('app.__file__='+str(app.__file__),flush=True)
    rows=json.loads(Path('tasks/record-index-retry-20261110/baseline.json').read_text())
    raise SystemExit(main(sys.argv[1:] or [arg for row in rows for arg in ('--version',row['version_id'])]))
