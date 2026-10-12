def main():
    import ast,os,sys,subprocess,time,runpy
    from pathlib import Path
    import psycopg
    from psycopg.conninfo import conninfo_to_dict,make_conninfo
    while True:
     r=subprocess.run(['/opt/homebrew/opt/postgresql@16/bin/psql','-w','-U','postgres','-d','postgres','-Atc','select count(*) from pg_stat_activity'],capture_output=True,text=True)
     if r.returncode: raise SystemExit('PostgreSQL connection-count check failed')
     count=int(r.stdout.strip()); print('pg_stat_activity count:',count,flush=True)
     if count<45: break
     time.sleep(60)
    constants=[n.value for n in ast.walk(ast.parse(Path('backend/tests/support/test_env.py').read_text())) if isinstance(n,ast.Constant) and isinstance(n.value,str) and n.value.startswith('postgresql://')]
    parts=conninfo_to_dict(os.environ.get('TEST_PG_DSN') or constants[0]); parts['dbname']='library_batch_doctype_final_20261012_test' if sys.argv[1]=='platform' else 'library_batch_doctype_referenced_20261012_test'
    from sqlalchemy.engine import URL
    os.environ['TEST_PG_DSN']=URL.create('postgresql',username=parts.get('user'),password=parts.get('password'),host=parts.get('host'),port=int(parts.get('port','5432')),database=parts['dbname']).render_as_string(hide_password=False)
    os.environ['TEST_ISOLATION_REPORT_DIR']=str(Path('tasks/platform-capability/library-batch-doc-type.evidence/isolation-'+sys.argv[1]).resolve())
    os.environ['YXDP2_TEST_MODE']='1'
    sys.path[:0]=[str(Path('backend').resolve()),str(Path('.').resolve())]
    from tests.support import test_env
    import unittest,json
    loader=unittest.TestLoader()
    if sys.argv[1]=='platform':
     modules=[m for group in json.loads(Path('scripts/acceptance/offline_manifest.json').read_text()).values() for m in group]
    else: modules=sys.argv[2:]
    suite=loader.loadTestsFromNames(modules)
    print("Suite cases:",suite.countTestCases(),flush=True)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    print(f'EXECUTED={result.testsRun} FAILURES={len(result.failures)} ERRORS={len(result.errors)} SKIPPED={len(result.skipped)}',flush=True)
    sys.exit(0 if result.wasSuccessful() and not result.skipped else 1)


if __name__ == "__main__":
    main()
