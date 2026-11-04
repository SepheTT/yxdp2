"""只读身份恢复模拟；不加载环境文件，不读取凭证，不修改数据库。"""
import argparse
import json
from pathlib import Path
import shlex
import subprocess

from tests.support import test_env  # 禁止环境文件和对生产库的 Python 写入
from app.services.document_file_identity_service import confirmed_sql, file_matches_sql, automatic_review_sql

ROOT = Path(__file__).resolve().parent


def query():
    return f"""SELECT json_build_object(
      'total_labels',count(*),
      'with_confirmed_card',count(*) FILTER (WHERE has_card),
      'stored_needs_review',count(*) FILTER (WHERE identity_card_state='needs_review'),
      'pending_without_card',count(*) FILTER (WHERE NOT has_card),
      'old_invalid_confirmed_cards',count(*) FILTER (WHERE has_card AND NOT old_valid),
      'old_snapshot_mismatch',count(*) FILTER (WHERE has_card AND NOT old_snapshot_matches),
      'same_file_proven',count(*) FILTER (WHERE has_card AND file_matches),
      'automatic_only_review',count(*) FILTER (WHERE has_card AND automatic_review),
      'new_confirmed',count(*) FILTER (WHERE new_valid),
      'recoverable_confirmations',count(*) FILTER (WHERE has_card AND NOT old_valid AND new_valid),
      'recoverable_readable_catalog_entries',count(*) FILTER (WHERE has_card AND NOT old_valid AND new_valid
        AND source_version_state='current' AND NOT default_retrieval_excluded AND is_searchable AND index_status='success'),
      'still_invalid_confirmed_cards',count(*) FILTER (WHERE has_card AND NOT new_valid),
      'file_identity_unproven',count(*) FILTER (WHERE has_card AND NOT file_matches))
    FROM (SELECT d.*, d.identity_card_json IS NOT NULL AS has_card,
      COALESCE(d.identity_card_json->'source_snapshot'->>'parse_run_id'=d.active_parse_run_id
        AND d.identity_card_json->'source_snapshot'->>'projection_id'=d.active_retrieval_projection_id
        AND (d.identity_card_json->'source_snapshot'->>'file_sha256') IS NOT DISTINCT FROM f.file_sha256
        AND (d.identity_card_json->'source_snapshot'->>'projection_hash') IS NOT DISTINCT FROM d.active_projection_hash,false)
        AS old_snapshot_matches,
      COALESCE(d.identity_card_state='confirmed'
        AND d.identity_card_json->'source_snapshot'->>'parse_run_id'=d.active_parse_run_id
        AND d.identity_card_json->'source_snapshot'->>'projection_id'=d.active_retrieval_projection_id
        AND (d.identity_card_json->'source_snapshot'->>'file_sha256') IS NOT DISTINCT FROM f.file_sha256
        AND (d.identity_card_json->'source_snapshot'->>'projection_hash') IS NOT DISTINCT FROM d.active_projection_hash,false)
        AS old_valid,
      {file_matches_sql("d.identity_card_json->'source_snapshot'")} AS file_matches,
      {automatic_review_sql()} AS automatic_review,
      {confirmed_sql()} AS new_valid
      FROM kb_documents d LEFT JOIN files f ON f.file_id=d.source_file_id WHERE d.doc_type='drug_label') checked"""


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', choices=['middle', 'validation', 'local'], required=True)
    parser.add_argument('--sql-only', action='store_true')
    args = parser.parse_args()
    sql = query()
    (ROOT / 'label-identity-audit.sql').write_text(sql + ';\n')
    if args.sql_only:
        print(ROOT / 'label-identity-audit.sql')
    else:
        if args.host == 'local':
            command = ['psql', '-X', '-w', '-h', '127.0.0.1', '-p', '5432', '-U', 'postgres', '-d', 'pharmacy_review', '-Atc', sql]
        else:
            wrapper = 'mm.sh' if args.host == 'middle' else 'vm.sh'
            command = ['bash', str(Path.home() / '.yxdp2/ops/mid1020' / wrapper),
                'docker exec medai-os-prod-postgres-1 psql -X -U postgres -d pharmacy_review -Atc ' + shlex.quote(sql)]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode:
            raise SystemExit(result.stderr)
        lines = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
        if len(lines) != 1:
            raise SystemExit('未得到唯一统计结果')
        (ROOT / (args.host + '-label-counts.json')).write_text(json.dumps(lines[0], ensure_ascii=False, indent=2) + '\n')
        print(json.dumps(lines[0], ensure_ascii=False))
