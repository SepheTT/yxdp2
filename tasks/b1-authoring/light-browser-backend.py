"""Isolated browser-review API. Real member login/ACL/authoring routes, no app startup/jobs.

Only --self-test is used by implementation verification. Serving is a later,
explicit browser-review action; Ctrl-C removes this script's private test schema.
"""
import argparse
import getpass
import os
from pathlib import Path
import secrets
import shutil
import tempfile
from uuid import uuid4

# Process-local review identity. No secret is printed, put on argv, or written.
os.environ['JWT_SECRET']=secrets.token_urlsafe(40)
os.environ['AUTH_DEBUG_MODE']='false'
os.environ['AUTH_USER_TOKENS']=''
review_storage=Path(tempfile.mkdtemp(prefix='b1-light-browser-')).resolve()
os.environ['STORAGE_ROOT']=str(review_storage)

from tests.support import test_env  # noqa: E402,F401
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from app.api.deps import get_db  # noqa: E402
from app.api.v1 import auth, branding, features, general_authoring, library, capability_library  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.services.auth_service import hash_password  # noqa: E402
from backend.tests.unit.test_authoring_light_pg import AuthoringLightPGTests  # noqa: E402
import backend.tests.unit.test_authoring_questions_pg as legacy_pg  # noqa: E402


def build_api(password):
    case=AuthoringLightPGTests('test_ten_manual_confirmations_complete_reopen_no_advanced_shape_models_or_runs')
    case.setUpClass();case.setUp()
    try:
        with case.connection() as conn:
            conn.execute("UPDATE users SET username=%s,display_name=%s,password_hash=%s,is_active=true WHERE user_id=%s",
                ('b1-light-member','轻量版验收成员',hash_password(password),case.owner))
        # Synthetic, author-visible source identities for the four standard paths.
        for label in ('甲','乙'):
            fid=legacy_pg.AuthoringQuestionsPGTests.source_fixture(case)
            root=Path(get_settings().storage_root).resolve()
            if not root.is_relative_to(Path(tempfile.gettempdir()).resolve()):
                raise RuntimeError('review storage must be an isolated temporary directory')
            path=root/'b1-review'/f'{fid}.txt';path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text('合成参考资料：只用于创建页验收；不作为任何专业标准。\n',encoding='utf-8')
            with case.connection() as conn:
                conn.execute('UPDATE files SET original_name=%s,stored_path=%s,storage_key=%s,file_sha256=%s WHERE file_id=%s',
                    (f'作者参考资料{label}（合成验收）.txt',str(path),f'b1-review/{fid}.txt',uuid4().hex+uuid4().hex,fid))
        app=FastAPI(title='B1 light isolated review API')
        for router in (auth.router,branding.router,features.router,general_authoring.router,library.router,capability_library.router):
            app.include_router(router,prefix='/api/v1')
        def database():
            with case.connection() as conn:yield conn
        app.dependency_overrides[get_db]=database
        # No auth override: production JWT verification and member ACL run normally.
        @app.get('/__b1_review__/identity')
        def identity():
            import app as package
            return dict(profile='b1_light/v1',app_file=package.__file__,test_schema=case.schema,models='blocked',synthetic=True)
        return app,case
    except BaseException:
        case.doCleanups();case.tearDownClass();raise


def self_test(app,case,password):
    with TestClient(app) as client:
        assert client.get('/api/v1/general-authoring/forms').status_code==401
        login=client.post('/api/v1/auth/login',json=dict(username='b1-light-member',password=password))
        assert login.status_code==200,'real password login failed'
        data=login.json()['data'];assert data['role']=='member'
        headers={'Authorization':'Bearer '+data['token']}
        assert client.get('/api/v1/auth/me',headers=headers).status_code==200
        for path in ('/api/v1/features','/api/v1/branding'):
            assert client.get(path,headers=headers).status_code==200,path
        r=client.get('/api/v1/library/files?reference_documents_only=true&authoring_bindable_only=true',headers=headers)
        assert r.status_code==200,'member reference picker failed'
        assert len(r.json()['data']['items'])==2,'synthetic references are not selectable'
        r=client.post('/api/v1/general-authoring/forms',headers=headers,json=dict(create_request_id=str(uuid4()),authoring_flow='questions_v1',
            form=dict(name='',authoring_questions=dict(schema_version='authoring_questions/v3',original_requirement=''))))
        assert r.status_code==200,'member creation failed'
        assert r.json()['data']['questionnaire']['total']==10
        assert all(spy.call_count==0 for spy in case.model_spies),'model guard called'
        print('PASS: real member login, anonymous 401, selectable references, light draft, zero model calls; no listener started.')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--self-test',action='store_true');args=parser.parse_args()
    password=secrets.token_urlsafe(24) if args.self_test else getpass.getpass('为本次隔离 member 账号设置临时密码（不回显）：')
    if not password:raise SystemExit('temporary review password must not be empty')
    case=None
    try:
        app,case=build_api(password)
        if args.self_test:self_test(app,case,password)
        else:
            import uvicorn
            print('隔离 API：http://127.0.0.1:8111；账号 b1-light-member（member）。密码仅保留在内存；Ctrl-C 清理本次测试 schema。')
            uvicorn.run(app,host='127.0.0.1',port=8111,log_level='warning')
    finally:
        if case:
            with case.connection() as conn:
                counts={table:conn.execute(f'SELECT count(*) AS n FROM {table}').fetchone()['n'] for table in ('skills','skill_versions','general_runs')}
            print('隔离验收统计：模型入口调用次数='+str(sum(s.call_count for s in case.model_spies))+'；'+str(counts))
            case.doCleanups();case.tearDownClass()
        shutil.rmtree(review_storage)
