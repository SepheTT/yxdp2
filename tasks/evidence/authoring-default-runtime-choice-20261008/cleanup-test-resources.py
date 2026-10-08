"""Delete only this task's isolated DB and the exact temporary dependency link."""
import json
from pathlib import Path
import psycopg
from psycopg import sql

database = 'authoring_default_runtime_20261008_1430_test'
assert database.endswith('_test') and database != 'pharmacy_review'
root = Path(__file__).resolve().parents[3]
link = root / 'agent-runtime/node_modules'
expected = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/agent-runtime/node_modules')
assert link.is_symlink() and link.resolve() == expected
with psycopg.connect('postgresql://postgres:postgres@127.0.0.1:5432/postgres', autocommit=True) as admin:
    active = admin.execute('SELECT pid FROM pg_stat_activity WHERE datname=%s', (database,)).fetchall()
    assert not active, f'test database still has active connections: {active}'
    admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(database)))
    assert admin.execute('SELECT 1 FROM pg_database WHERE datname=%s', (database,)).fetchone() is None
link.unlink()
assert not link.exists() and not link.is_symlink()
result = {'test_database': database, 'test_database_deleted': True,
          'temporary_agent_runtime_node_modules_link_removed': True,
          'primary_dependency_directory_preserved': expected.is_dir()}
(Path(__file__).resolve().parent / 'cleanup.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result))
