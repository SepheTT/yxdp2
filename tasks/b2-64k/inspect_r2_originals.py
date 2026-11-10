"""Ephemeral original review; never writes patient text. Each fragment <=40 chars."""
import json
import re
import sys
from readonly import configure, database
from measure_r0_continued import saved, make_snapshot


def load(conn):
    from app.services.patient_record_snapshots import load_snapshot, snapshot_directory
    from app.core.database import loads_json
    locks=json.load(open(__file__.replace('inspect_r2_originals.py','R0-input-lock.json')))
    snapshot,pages=saved(conn,'PPI');frozen=pages[0][1]['frozen']
    version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',
        (locks['records']['MC00761']['version_id'],)).fetchone()
    assert version['file_sha256']==locks['records']['MC00761']['file_sha256']
    source=load_snapshot(conn,version);directory=snapshot_directory(conn,version,source)
    rebuilt,enumeration=make_snapshot(frozen,source,directory)
    assert rebuilt['object_ids']==snapshot['object_ids']
    skill=conn.execute('SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',(frozen['skill_version_id'],)).fetchone()
    form_id=loads_json(skill['authoring_meta_json'],{})['form_source']['form_draft_id']
    form=conn.execute('SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',(form_id,)).fetchone()
    cps=loads_json(form['generation_json'],{})['authoring_checkpoints']
    cp=next(c for c in cps if c['checkpoint_id']==frozen['judgement_policy']['authoring_checkpoint_ref']['id'])
    from app.services.authoring_runtime_bridge import core_answers
    requirement=core_answers(cp)['C4']
    return frozen,snapshot,pages,source,enumeration,requirement


def review(start,end):
    configure()
    with database() as conn:
        f,s,pages,source,enumeration,requirement=load(conn)
        print('author_requirement',json.dumps(requirement,ensure_ascii=False))
        types={t for spec in f['fact_preparation']['source_sets'] for t in spec['data_types']}
        rows=[r for r in enumeration['all_rows'] if r['data_type'] in types]
        units={u['unit_id']:u for u in source['units']}
        for index,row in enumerate(rows):
            if not start<=index<end:continue
            fragments=[]
            for loc in row['sources']:
                text=units[loc['unit_id']]['full_text'][loc['char_start']:loc['char_end']]
                # Only direct identifiers are hidden. All substantive original
                # lines, including dates, negative statements and notes remain.
                for key in ('patient_name','visit_number','id','bed_number'):
                    value=str(row['raw_fields'].get(key) or '')
                    if value and (key=='patient_name' or len(value)>5):text=text.replace(value,'[identity]')
                text=re.sub(r'("(?:patient_name|visit_number|id|bed_number)"\s*:\s*)"[^"]*"',r'\1"[identity]"',text)
                fragments.extend(text[i:i+40] for i in range(0,len(text),40))
            print(json.dumps(dict(index=index,row_id=row['row_id'],fragments=fragments),ensure_ascii=False))


if __name__=='__main__':review(int(sys.argv[1]),int(sys.argv[2]))
