def main():
    import os, sys, json, unittest
    from pathlib import Path
    from psycopg.conninfo import make_conninfo
    os.environ['TEST_PG_DSN'] = make_conninfo(host='127.0.0.1',port=15484,user='postgres',dbname='entry_libbatch_20261014_test')
    os.environ['YXDP2_TEST_MODE'] = '1'
    os.environ['TEST_ISOLATION_REPORT_DIR'] = str(Path('tasks/platform-capability/entry-library-batch-move-delete.evidence/round2/isolation-' + sys.argv[1]).resolve())
    sys.path[:0] = [str(Path('backend').resolve()), str(Path('.').resolve())]
    from tests.support import test_env
    modules = sys.argv[2:]
    if sys.argv[1] == 'platform':
        modules = list(dict.fromkeys([m for group in json.loads(Path('scripts/acceptance/offline_manifest.json').read_text()).values() for m in group] + modules))
    if sys.argv[1] == 'referenced':
        modules = json.loads(Path('tasks/platform-capability/entry-library-batch-move-delete.evidence/round2/referenced-backend-modules.json').read_text())
    suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    summary = dict(executed=result.testsRun, failures=len(result.failures), errors=len(result.errors), skipped=len(result.skipped))
    Path('tasks/platform-capability/entry-library-batch-move-delete.evidence/round2/' + sys.argv[1] + '-summary.json').write_text(json.dumps(summary,indent=2))
    print(summary, flush=True)
    sys.exit(0 if result.wasSuccessful() and not result.skipped else 1)

if __name__ == '__main__':
    main()
