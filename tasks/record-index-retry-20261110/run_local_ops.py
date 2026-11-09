"""Use canonical local config without copying it or printing connection strings."""
import logging
from pathlib import Path
import sys
from urllib.parse import urlsplit
logging.disable(logging.CRITICAL)
from app.core.config import _load_env_file, get_settings
canonical=Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
_load_env_file(canonical/'.env'); _load_env_file(canonical/'backend/.env')
s=get_settings()
assert all(urlsplit(url).hostname in {'127.0.0.1','localhost','::1'} for url in (s.pg_dsn,s.qdrant_url))
from scripts.ops.requeue_failed_record_indexes import main
if __name__ == '__main__':
    import app
    print('app.__file__='+str(app.__file__),flush=True)
    raise SystemExit(main())
