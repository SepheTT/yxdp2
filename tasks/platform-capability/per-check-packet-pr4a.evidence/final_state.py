import traceback
try:
    """Final whitelist-only drift, privacy, unpublished draft and cleanup checks."""
    import hashlib
    import json
    import logging
    import sys
    from pathlib import Path
    logging.disable(logging.CRITICAL)
    HERE=Path(__file__).resolve().parent
    ROOT=HERE.parents[2]
    sys.path[:0]=[str(ROOT/'backend'),str(ROOT)]
    from app.core.database import get_conn,fetch_one
    source=json.loads((HERE/'platform-source-hashes.json').read_text())
    drift=[name for name,h in source.items() if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=h]
    draft=json.loads((HERE/'test-draft.json').read_text()) if (HERE/'test-draft.json').exists() else None
    with get_conn() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        db=fetch_one(conn,'SELECT count(*) AS n FROM pg_database WHERE datname=%s',('packet_pr4a_20261010_test',))['n']
        schemas=fetch_one(conn,"SELECT count(*) AS n FROM information_schema.schemata WHERE schema_name LIKE %s",('packpr4a_eval_%',))['n']
        row=fetch_one(conn,'SELECT is_published,bundle_root_path FROM skill_versions WHERE skill_version_id=%s',(draft['version_id'],)) if draft else None
        base=fetch_one(conn,'SELECT is_published FROM skill_versions WHERE skill_version_id=%s',('ce28bd00-d308-4a8b-aad4-0b8bc275a260',))
    out=dict(source_drift_count=len(drift),test_database_count=db,runtime_schema_count=schemas,
        private_directory_exists=(ROOT/'.private-run').exists(),base_still_unpublished=not bool(base['is_published']),
        draft_created=bool(row),draft_still_unpublished=not bool(row['is_published']) if row else None,
        draft_bundle_exists=bool(row and row['bundle_root_path'] and Path(row['bundle_root_path']).is_dir()),
        temporary_dependency_links_remaining=sum((ROOT/n).is_symlink() for n in ['backend/.venv','frontend/node_modules','agent-runtime/node_modules']))
    (HERE/'final-state.json').write_text(json.dumps(out,indent=2))
    print('final_state_saved')
except Exception as error:
    from pathlib import Path
    import json
    frames=[dict(file=Path(f.filename).name,line=f.lineno,function=f.name) for f in traceback.extract_tb(error.__traceback__)]
    Path(__file__).with_name('final-state-failure.json').write_text(json.dumps(dict(error_type=type(error).__name__,frames=frames),indent=2))
    print('final_state_failed',type(error).__name__)
    raise SystemExit(1)
