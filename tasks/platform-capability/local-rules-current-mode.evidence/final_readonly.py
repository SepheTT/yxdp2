"""Verify only public identities/states and existing HTTP surfaces."""
from preflight import *
from prepare_live import sha
import urllib.request

def main():
    from app.core.database import get_conn
    marker=json.loads((HERE/'draft-identity.json').read_text())
    with get_conn() as c:
        c.execute('SET TRANSACTION READ ONLY')
        draft=c.execute('SELECT skill_id,skill_version_id,version_label,is_published,logic_notes,skill_config_json FROM skill_versions WHERE skill_version_id=%s',(marker['version_id'],)).fetchone()
        base=c.execute('SELECT is_published FROM skill_versions WHERE skill_version_id=%s',(BASE,)).fetchone()
        isolated_count=c.execute("SELECT count(*) n FROM information_schema.schemata WHERE schema_name LIKE 'localrules_app_%' OR schema_name LIKE 'localrules_agent_%'").fetchone()['n']
    cfg=json.loads(draft['skill_config_json']);texts_valid=all(draft['logic_notes'][r['source_locator']['start']:r['source_locator']['end']]==r['text'] for r in cfg['local_rules'])
    health={}
    for port,path in ((8000,'/health'),(3000,'/')):
        with urllib.request.urlopen(f'http://127.0.0.1:{port}{path}',timeout=30) as r:health[str(port)]=r.status
    result=dict(draft_version_id=draft['skill_version_id'],draft_published=bool(draft['is_published']),draft_label=draft['version_label'],base_still_published=bool(base['is_published']),
        rule_ids=[r['rule_id'] for r in cfg['local_rules']],version_text_membership_valid=texts_valid,remaining_private_schemas=isolated_count,existing_http_status=health,private_bodies_removed=not (ROOT/'.private-local-rules').exists())
    (HERE/'final-readonly.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':
    try:main()
    except Exception as e:print(json.dumps(dict(error_type=type(e).__name__,error_hash=sha(str(e)))));sys.exit(1)
