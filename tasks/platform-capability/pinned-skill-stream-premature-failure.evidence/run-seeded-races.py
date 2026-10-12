"""Supply only a synthetic FK fixture in this disposable *_test database."""
import os
os.environ["LIVENESS_PG_INTEGRATION"]="1"
from tests.support import test_env
import unittest, tempfile
from pathlib import Path
from app.core.database import init_db, get_conn
from app.services.skill_service import create_skill, create_skill_version
init_db()
with tempfile.TemporaryDirectory(prefix='pinnedstream-ecl-fixture-') as root:
    Path(root,'SKILL.md').write_text('# 合成测试夹具\n只用于持久化回归，不执行模型。')
    with get_conn() as conn:
        sid=create_skill(conn,dict(skill_name='合成外键夹具',skill_code='pinnedstream_ecl_fk',skill_category='general',
            applicable_review_type='general',execution_profile='general_flexible',skill_scope='general',
            owner_user_id='synthetic-owner',updated_by='synthetic-owner'))
        vid=create_skill_version(conn,sid,dict(version_label='synthetic',runtime_mode='deep_agent',
            execution_protocol='tool_runtime_v1',logic_notes='合成夹具',input_schema={'fields':[]},
            output_schema={},agent_policy={},bundle_root_path=root),caller_is_admin=True)
        conn.execute("UPDATE skill_versions SET runtime_status='ready' WHERE skill_version_id=%s",(vid,))
    suite=unittest.TestLoader().loadTestsFromNames(['backend.tests.unit.test_ecl_error_stage','backend.tests.unit.test_ecl_writeback','backend.tests.unit.test_liveness_terminal_race_integration'])
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    print('Synthetic FK tests:',result.testsRun,'failures',len(result.failures),'errors',len(result.errors),'skips',len(result.skipped))
    import json
    Path(__file__).with_name('seeded-races-summary.json').write_text(json.dumps({'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'skips':len(result.skipped)},indent=2))
    raise SystemExit(0 if result.wasSuccessful() and not result.skipped else 1)
