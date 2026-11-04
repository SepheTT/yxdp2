"""SELECT-only audit of #1292's exact live-section predicate. Never loads .env."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
os.environ['YXDP2_TEST_MODE'] = '1'

SQL = """WITH live_skills AS (
 SELECT s.skill_id,s.skill_name,s.status,
   (s.status='active' OR EXISTS (SELECT 1 FROM skill_versions v WHERE v.skill_id=s.skill_id AND v.is_published=1)) AS released
 FROM skills s WHERE s.archived_at IS NULL
), members AS (
 SELECT s.skill_id,s.skill_name,'published_or_active' AS cohort,b.doc_id
 FROM live_skills s JOIN skill_kb_bindings b ON b.skill_id=s.skill_id
 WHERE s.released AND b.enabled=TRUE AND COALESCE(b.binding_role,'reference')='reference'
 UNION
 SELECT s.skill_id,s.skill_name,CASE WHEN s.released THEN 'published_or_active' ELSE 'trialed_draft' END,m->>'doc_id'
 FROM live_skills s JOIN skill_versions v ON v.skill_id=s.skill_id
 CROSS JOIN LATERAL jsonb_array_elements(COALESCE(NULLIF(v.authoring_meta_json,'')::jsonb->'published_reference_basis'->'members',
   NULLIF(v.authoring_meta_json,'')::jsonb->'reference_basis'->'members','[]'::jsonb)) m
 WHERE (v.is_published=1 OR EXISTS (SELECT 1 FROM general_runs r WHERE r.skill_version_id=v.skill_version_id))
   AND COALESCE((m->>'enabled')::boolean,TRUE)
), labels AS (
 SELECT DISTINCT d.doc_id,d.doc_title,d.doc_type,d.source_file_id,d.active_parse_run_id,d.active_retrieval_projection_id,
 d.active_projection_hash,d.is_searchable,d.index_status,d.identity_card_state,d.source_version_state,
 d.default_retrieval_excluded,d.identity_card_json,f.file_sha256
 FROM kb_documents d LEFT JOIN files f ON f.file_id=d.source_file_id
 WHERE d.doc_type='drug_label' AND d.doc_id IN (SELECT doc_id FROM members)
)
SELECT json_build_object('document',row_to_json(d),
 'skills',(SELECT json_agg(m) FROM (SELECT DISTINCT skill_id,skill_name,cohort FROM members WHERE doc_id=d.doc_id) m),
 'chunks',COALESCE((SELECT json_agg(c ORDER BY c.chunk_order) FROM (
   SELECT kb_chunk_id AS chunk_id,evidence_text AS text,source_ref_json AS source_ref,
   source_unit_id,page_no,evidence_text_hash,chunk_order,doc_id,parse_run_id,projection_id
   FROM kb_chunks WHERE doc_id=d.doc_id AND parse_run_id=d.active_parse_run_id AND projection_id=d.active_retrieval_projection_id
 ) c),'[]'::json)) FROM labels d ORDER BY d.doc_id"""


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--target', choices=('local', 'middle', 'validation'), required=True)
    p.add_argument('--output', required=True)
    args = p.parse_args()
    from app.services.document_file_identity_service import file_matches_sql, automatic_review_sql
    sql = SQL.replace('d.identity_card_json,f.file_sha256', 'd.identity_card_json,f.file_sha256,' +
        file_matches_sql("d.identity_card_json->'source_snapshot'") + ' AS _identity_file_matches,' +
        automatic_review_sql() + ' AS _identity_automatic_review')
    command = ['psql', 'postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review', '-Atc', sql]
    if args.target != 'local':
        wrapper = Path.home() / '.yxdp2/ops/mid1020' / ('mm.sh' if args.target == 'middle' else 'vm.sh')
        command = ['bash', str(wrapper), 'docker exec medai-os-prod-postgres-1 psql -U postgres -d pharmacy_review -Atc ' + shlex.quote(sql)]
    result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=180)
    from app.services.document_identity_extractor import _locate_sections
    from app.services.material_blocks.label_catalog import qualifies
    from app.services.document_source_version_service import eligibility_reason
    records = []
    remaining = result.stdout.lstrip()
    while remaining:
        data, end = json.JSONDecoder().raw_decode(remaining)
        remaining = remaining[end:].lstrip()
        row = data['document']
        sections = _locate_sections(row, data['chunks'])
        previous_gate = ('reference_index_not_ready' if not row['is_searchable'] or row['index_status']!='success'
            else eligibility_reason(row) or qualifies(row))
        records.append(dict(doc_id=row['doc_id'], title=row['doc_title'], skills=data['skills'],
            active_chunks=len(data['chunks']), old_check_unreadable=not any(s['state']=='ready' for s in sections),
            section_diagnostics=[dict(section_name=s['section_name'],state=s['state'],reason_codes=s.get('reason_codes',[]))
                for s in sections if s['state']!='ready'],
            ready_sections=[s['section_name'] for s in sections if s['state']=='ready'],
            previous_gate_reason=previous_gate,
            index_status=row['index_status'], source_version_state=row['source_version_state'],
            identity_card_state=row['identity_card_state']))
    summary = {}
    for cohort in ('published_or_active', 'trialed_draft'):
        group = [r for r in records if any(s['cohort']==cohort for s in r['skills'])]
        failed = [r for r in group if r['old_check_unreadable']]
        skills = {s['skill_id']:s['skill_name'] for r in failed for s in r['skills'] if s['cohort']==cohort}
        summary[cohort] = dict(bound_labels=len(group), old_check_unreadable=len(failed),
            would_422_label_projection_incomplete=sum(not r['previous_gate_reason'] for r in failed),
            affected_skills=[dict(name=name,id=key[:8]) for key,name in sorted(skills.items())])
    report = dict(target=args.target, predicate='not any(live_sections.state == ready); exactly #1292, before other gates',
        cohorts='published_or_active: published version or active skill, enabled bindings; trialed_draft: unarchived draft version with a persisted run, candidate members',
        summary=summary, documents=records)
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(dict(target=args.target, summary=summary), ensure_ascii=False))


if __name__ == '__main__':
    main()
