#!/usr/bin/env python3
"""Offline active KB package. No service startup, model calls or schema migration.

Run with the source/target backend on PYTHONPATH. Credentials are read only from
platform settings. The directory package is intentionally transparent and uses
streaming PostgreSQL COPY JSONL plus exact Qdrant float JSON representations.
"""
from __future__ import annotations

import argparse
import contextlib
from decimal import Decimal
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any
from urllib.request import Request, urlopen

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from active_kb_snapshot import (  # noqa: E402
    _PARSE_MEMBER_TABLES, _parent_first_structure_nodes, _sha256,
    rewrite_path_prefixes, select_active_kb_documents,
)

FORMAT = 'kb-offline-package/v1'
WHITELIST = {('library_folders', 'lifecycle_status'): 'active',
             ('library_folders', 'lifecycle_history_json'): '[]'}
TABLES = (
    'library_folders', 'files', 'documents', 'kb_documents',
    'document_parse_runs', 'document_structure_repairs', 'document_parse_pages', 'document_content_units',
    'document_structure_annotations', 'document_structure_nodes',
    'document_retrieval_projections', *_PARSE_MEMBER_TABLES,
    'kb_chunks', 'retrieval_chunks',
    'trigraph_entities', 'trigraph_edges', 'kb_document_identity_events',
    'text_supplement_drafts', 'text_supplement_events', 'text_supplement_page_images',
)
TYPE_POLICY = {'version':'kb-package-types/v1',
               'unbounded_text_aliases':['text','character varying'],
               'validated_text_targets':['json','jsonb']}
ACL_FIELDS = {'kb_documents':('kb_tier','visibility_scope','owner_user_id','department_id'),
              'files':('visibility_scope','owner_user_id','department_id'),
              'library_folders':('visibility_scope','owner_user_id','department_id')}
ROW_HASH_POLICY = 'typed-json-sql-null/v2'


ROOT_NAMES = {'storage': None, 'ir': 'DOCUMENT_IR_STORAGE_ROOT',
              'annotations': 'DOCUMENT_STRUCTURE_ANNOTATION_STORAGE_ROOT',
              'projections': 'DOCUMENT_RETRIEVAL_PROJECTION_STORAGE_ROOT'}
REPO_MODULES = {'ir': 'document_ir_repository_service',
                'annotations': 'document_structure_annotation_repository_service',
                'projections': 'document_retrieval_projection_repository_service'}
OPERATIONAL_NULLS = {
    'kb_documents': ('current_ingest_request_id', 'active_job_id'),
    'document_parse_runs': ('distillation_run_id', 'document_id', 'origin_ingest_request_id'),
}


class Stop(RuntimeError):
    pass


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), default=str)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode('ascii')).hexdigest()


def dump(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(path.name + '.pending')
    with pending.open('w', encoding='ascii') as handle:
        handle.write(canonical(value) + '\n')
        handle.flush()
        os.fsync(handle.fileno())
    pending.replace(path)


def load(path: Path) -> Any:
    with path.open(encoding='utf-8') as handle:
        return json.load(handle)


def rows(path: Path):
    with path.open(encoding='utf-8') as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def batches(values, size=128):
    group = []
    for value in values:
        group.append(value)
        if len(group) == size:
            yield group
            group = []
    if group:
        yield group


def settings():
    # Authentication is unused here. Avoid config's first-run JWT key-file write.
    if not os.environ.get('JWT_SECRET','').strip():
        os.environ['JWT_SECRET']='kb-package-tool-unused-auth-placeholder'
    from app.core.config import get_settings
    return get_settings()


def roots() -> dict[str, str]:
    result = {'storage': str(Path(settings().storage_root).resolve())}
    for name, module in REPO_MODULES.items():
        m = importlib.import_module('app.services.' + module)
        result[name] = str(m.repository_root().resolve())
    return result


def connection(*, readonly=True):
    conn = psycopg.connect(settings().pg_dsn, row_factory=dict_row)
    conn.execute('SET TRANSACTION ISOLATION LEVEL ' + ('REPEATABLE READ READ ONLY' if readonly else 'READ COMMITTED READ WRITE'))
    conn.execute("SET LOCAL TIME ZONE 'UTC'")
    return conn


def qdrant(method: str, suffix: str, body=None):
    s = settings()
    # Deliberately never put an URL or the exception text in output/receipts.
    headers = {'Content-Type': 'application/json'}
    key = getattr(s, 'qdrant_api_key', None)
    if key:
        headers['api-key'] = str(key)
    req = Request(str(s.qdrant_url).rstrip('/') + suffix, method=method,
                  data=canonical(body).encode('ascii') if body is not None else None,
                  headers=headers)
    try:
        with urlopen(req, timeout=120) as response:
            result = json.loads(response.read())
    except Exception as exc:
        raise Stop('qdrant_request_failed:' + type(exc).__name__) from None
    if result.get('status') not in ('ok', None):
        raise Stop('qdrant_response_failed')
    return result.get('result')


def collection_suffix():
    name = str(settings().qdrant_collection)
    if not name or any(x in name for x in '/?#'):
        raise Stop('collection_name_invalid')
    return '/collections/' + name


def schema(conn, table):
    data = conn.execute("""SELECT a.attname AS name,format_type(a.atttypid,a.atttypmod) AS type,
        NOT a.attnotnull AS nullable, pg_get_expr(d.adbin,d.adrelid) AS default,
        a.attgenerated AS generated
        FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE n.nspname='public' AND c.relname=%s AND a.attnum>0 AND NOT a.attisdropped
        ORDER BY a.attnum""", (table,)).fetchall()
    return [dict(x) for x in data]


def pk_columns(conn, table):
    found = conn.execute("""SELECT a.attname FROM pg_index i
        JOIN pg_class c ON c.oid=i.indrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY k(attnum,ord)
        JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=k.attnum
        WHERE i.indisprimary AND n.nspname='public' AND c.relname=%s ORDER BY k.ord""", (table,)).fetchall()
    return [x['attname'] for x in found]


def type_equivalence(source_type, target_type, enabled=True):
    if source_type==target_type:
        return 'exact'
    if enabled and {source_type,target_type}=={'text','character varying'}:
        return 'unbounded_text_alias'
    if enabled and source_type=='text' and target_type in ('json','jsonb'):
        return 'validated_text_to_json'
    return None


def strict_json(value):
    def reject(_):
        raise ValueError('non_finite_json_number')
    if not isinstance(value,str):
        raise ValueError('json_text_required')
    parsed=json.loads(value,parse_float=Decimal,parse_int=Decimal,parse_constant=reject)
    # Validate Unicode without coercing legal high-precision JSON numbers.
    pending=[parsed]
    while pending:
        item=pending.pop()
        if isinstance(item,dict):
            pending.extend(item.keys()); pending.extend(item.values())
        elif isinstance(item,list):
            pending.extend(item)
        elif isinstance(item,str):
            item.encode('utf-8')
    return parsed


def json_semantically_equal(left,right):
    if isinstance(left,bool) or isinstance(right,bool):
        return type(left) is bool and type(right) is bool and left==right
    numeric=(int,float,Decimal)
    if isinstance(left,numeric) or isinstance(right,numeric):
        return isinstance(left,numeric) and isinstance(right,numeric) and Decimal(str(left))==Decimal(str(right))
    if isinstance(left,dict) or isinstance(right,dict):
        return isinstance(left,dict) and isinstance(right,dict) and left.keys()==right.keys() and all(json_semantically_equal(left[k],right[k]) for k in left)
    if isinstance(left,list) or isinstance(right,list):
        return isinstance(left,list) and isinstance(right,list) and len(left)==len(right) and all(json_semantically_equal(a,b) for a,b in zip(left,right))
    return type(left) is type(right) and left==right


def typed_json_value(value):
    if value is None:
        return ['null']
    if isinstance(value,bool):
        return ['boolean',value]
    if isinstance(value,Decimal):
        return ['number',str(value)]
    if isinstance(value,str):
        return ['string',value]
    if isinstance(value,list):
        return ['array',[typed_json_value(v) for v in value]]
    if isinstance(value,dict):
        return ['object',[[k,typed_json_value(value[k])] for k in sorted(value)]]
    raise Stop('unsupported_row_hash_type')


def exact_row_hash(raw_row,json_nulls):
    row=json.loads(raw_row,parse_float=Decimal,parse_int=Decimal)
    return digest({'row':typed_json_value(row),'json_sql_nulls':json_nulls})


def json_null_expression(columns,alias='t'):
    if not columns:
        return sql.SQL("'{}'::json")
    return sql.SQL('json_build_object({})').format(sql.SQL(',').join(
        sql.SQL('{}, {}.{} IS NULL').format(sql.Literal(c),sql.Identifier(alias),sql.Identifier(c)) for c in columns))


def compare_columns(table, source, target, defaults, *, equivalence=True):
    problems, omitted = [], []
    src, dst = ({x['name']: x for x in columns} for columns in (source, target))
    if not dst:
        return ['table_missing:' + table], []
    for name, col in src.items():
        if name not in dst:
            expected = WHITELIST.get((table, name), object())
            if defaults.get(name, object()) == expected:
                omitted.append(name)
            else:
                problems.append('column_missing:' + table + '.' + name)
        elif not type_equivalence(col['type'],dst[name]['type'],equivalence) or col['generated']!=dst[name]['generated']:
            problems.append('column_type_mismatch:' + table + '.' + name)
    for name, col in dst.items():
        if name not in src and not col['nullable'] and col['default'] is None and not col['generated']:
            problems.append('column_required_extra:' + table + '.' + name)
    return problems, omitted


def apply_acl(table,row,mode):
    if mode not in ('keep','system'):
        raise Stop('acl_mode_invalid')
    result=dict(row)
    if mode=='system' and table in ACL_FIELDS:
        for name in ACL_FIELDS[table]:
            if name not in result:
                raise Stop('acl_source_column_missing:'+table+'.'+name)
            result[name]=None if name=='department_id' else 'system'
    return result


def prefix_residues(value, prefixes):
    encoded = canonical(value)
    return [p for p in prefixes if p in encoded]


def row_conflict(expected, actual, json_columns=()):
    nulls=actual.get('__kbpkg_json_sql_nulls',{})
    for name,value in expected.items():
        if name in json_columns:
            if value is None:
                if not nulls.get(name,actual.get(name) is None):
                    return True
            else:
                if nulls.get(name,False) or not json_semantically_equal(strict_json(value),actual.get(name)):
                    return True
        elif canonical(actual.get(name))!=canonical(value):
            return True
    return False


def normalize(table, row):
    for name in OPERATIONAL_NULLS.get(table, ()):
        row[name] = None
    if table == 'kb_documents':
        row['latest_parse_run_id'] = row.get('active_parse_run_id')
    return row


def select_queries(conn, docs):
    ids = [x['doc_id'] for x in docs]
    runs = [x['active_parse_run_id'] for x in docs]
    projections = [x['active_retrieval_projection_id'] for x in docs]
    file_ids = [x['source_file_id'] for x in docs]
    quote_list = lambda values: sql.SQL(',').join(sql.Literal(x) for x in values) if values else sql.SQL('NULL')
    docset, runset, proset, fileset = map(quote_list, (ids, runs, projections, file_ids))
    proof = sql.SQL("""SELECT p.projection_id FROM kb_documents d
        JOIN document_retrieval_projections p
          ON p.projection_id=d.identity_card_json->'source_snapshot'->>'projection_id'
          AND p.parse_run_id=d.identity_card_json->'source_snapshot'->>'parse_run_id'
          AND p.projection_hash=d.identity_card_json->'source_snapshot'->>'projection_hash'
          AND p.source_document_id=d.doc_id
        JOIN document_parse_runs r ON r.parse_run_id=p.parse_run_id AND r.source_file_id=d.source_file_id
        JOIN files f ON f.file_id=d.source_file_id AND f.file_sha256=d.identity_card_json->'source_snapshot'->>'file_sha256' AND r.source_file_sha256=f.file_sha256
        WHERE d.doc_id IN ({}) AND NOT (d.identity_card_json->'source_snapshot' ? 'source_file_id')""").format(docset)
    all_projections = sql.SQL('SELECT projection_id FROM document_retrieval_projections WHERE projection_id IN ({}) UNION {}').format(proset,proof)
    initial_runs = sql.SQL('SELECT parse_run_id FROM document_parse_runs WHERE parse_run_id IN ({}) UNION SELECT parse_run_id FROM document_retrieval_projections WHERE projection_id IN ({})').format(runset,proof)
    all_runs = sql.SQL('WITH RECURSIVE selected(parse_run_id) AS (({}) UNION SELECT r.base_parse_run_id FROM selected s JOIN document_parse_runs p ON p.parse_run_id=s.parse_run_id JOIN document_structure_repairs r ON r.repair_id=p.structure_repair_id) SELECT parse_run_id FROM selected').format(initial_runs)
    result = {}
    result['library_folders'] = sql.SQL('SELECT * FROM library_folders WHERE folder_id IN (WITH RECURSIVE selected AS (SELECT f.* FROM library_folders f JOIN files s ON s.folder_id=f.folder_id WHERE s.file_id IN ({}) UNION SELECT p.* FROM library_folders p JOIN selected c ON c.parent_folder_id=p.folder_id) SELECT folder_id FROM selected)').format(fileset)
    result['files'] = sql.SQL('SELECT * FROM files WHERE file_id IN ({})').format(fileset)
    result['documents'] = sql.SQL("SELECT * FROM documents WHERE owner_kind='knowledge' AND document_id IN ({})").format(docset)
    result['kb_documents'] = sql.SQL('SELECT * FROM kb_documents WHERE doc_id IN ({})').format(docset)
    for t in ('document_parse_runs', 'document_parse_pages', 'document_content_units', *_PARSE_MEMBER_TABLES):
        result[t] = sql.SQL('SELECT * FROM {} WHERE parse_run_id IN ({})').format(sql.Identifier(t), runset)
    result['document_structure_repairs'] = sql.SQL('SELECT * FROM document_structure_repairs WHERE repair_id IN (SELECT structure_repair_id FROM document_parse_runs WHERE parse_run_id IN ({}))').format(all_runs)
    result['document_parse_runs'] = sql.SQL('SELECT * FROM document_parse_runs WHERE parse_run_id IN ({})').format(all_runs)
    result['document_structure_annotations'] = sql.SQL('SELECT * FROM document_structure_annotations WHERE annotation_id IN (SELECT structure_annotation_id FROM document_retrieval_projections WHERE projection_id IN ({}))').format(all_projections)
    result['document_structure_nodes'] = sql.SQL('SELECT * FROM document_structure_nodes WHERE annotation_id IN (SELECT structure_annotation_id FROM document_retrieval_projections WHERE projection_id IN ({})) ORDER BY level NULLS FIRST,structure_node_id').format(all_projections)
    result['document_retrieval_projections'] = sql.SQL('SELECT * FROM document_retrieval_projections WHERE projection_id IN ({})').format(all_projections)
    for t in ('kb_chunks', 'retrieval_chunks', 'trigraph_entities', 'trigraph_edges'):
        run_column='run_id' if t=='retrieval_chunks' else 'parse_run_id'
        condition=sql.SQL("x.source_scope='kb' AND ") if t=='retrieval_chunks' else sql.SQL('')
        result[t]=sql.SQL('SELECT x.* FROM {} x JOIN kb_documents d ON d.doc_id=x.doc_id AND d.active_parse_run_id=x.{} AND d.active_retrieval_projection_id=x.projection_id WHERE {}d.doc_id IN ({})').format(sql.Identifier(t),sql.Identifier(run_column),condition,docset)

    for t in ('kb_document_identity_events', 'text_supplement_drafts', 'text_supplement_events', 'text_supplement_page_images'):
        result[t] = sql.SQL('SELECT * FROM {} WHERE doc_id IN ({})').format(sql.Identifier(t), docset)
    return result


def path_references(value, prefixes):
    if isinstance(value, dict):
        for item in value.values():
            yield from path_references(item, prefixes)
    elif isinstance(value, list):
        for item in value:
            yield from path_references(item, prefixes)
    elif isinstance(value, str):
        try:
            nested = json.loads(value)
        except (ValueError, TypeError):
            nested = None
        if isinstance(nested, (list, dict)):
            yield from path_references(nested, prefixes)
        elif value.startswith('/') and (prefixes == ['/'] or any(value == p or value.startswith(p + '/') for p in prefixes)):
            yield value


def export_package(package: Path, doc_ids=None, source_commit_file=None, acl="keep"):
    started = time.monotonic()
    if package.exists():
        raise Stop('package_already_exists')
    package.mkdir(parents=True)
    (package / 'tables').mkdir()
    (package / 'blobs').mkdir()
    (package / 'acl').mkdir()
    source_roots = roots()
    if not Path(source_roots['storage']).is_dir():
        raise Stop('source_storage_root_missing')
    manifest = {'format': FORMAT, 'tables': {}, 'files': [], 'source_roots': source_roots,
                'normalizations': OPERATIONAL_NULLS, 'source_code': {}, 'complete': False,
                'type_policy':TYPE_POLICY, 'missing_column_whitelist':[{'table':t,'column':c,'default':v} for (t,c),v in WHITELIST.items()],
                'acl_policy':{'mode':acl,'tables':{}}}
    from app.core import config
    manifest['source_code']['config_module'] = str(Path(config.__file__).resolve())
    if source_commit_file:
        commit = source_commit_file.read_text(encoding='ascii').strip()
    else:
        try:
            commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=Path(config.__file__).resolve().parents[3], stderr=subprocess.DEVNULL).decode().strip()
        except Exception:
            commit = os.getenv('APP_COMMIT_SHA', '').strip() or os.getenv('GIT_COMMIT', '').strip()
    if len(commit) not in (40,64) or any(c not in '0123456789abcdef' for c in commit):
        raise Stop('source_commit_unknown_use_source_commit_file')
    manifest['source_code']['commit'] = commit
    paths = set()
    identities = set()
    with connection() as conn:
        manifest['snapshot'] = dict(conn.execute("SELECT current_setting('transaction_read_only') AS read_only,current_setting('transaction_isolation') AS isolation").fetchone())
        docs = select_active_kb_documents(conn, doc_ids)
        if not docs or (doc_ids is not None and set(doc_ids) != {x['doc_id'] for x in docs}):
            raise Stop('active_document_selection_incomplete')
        for doc in docs:
            if doc['parse_status'] != 'success' or doc['index_status'] != 'success' or not doc['is_searchable']:
                raise Stop('active_document_not_ready:' + doc['doc_id'])
            if doc.get('replaced_by_doc_id') or doc.get('replacement_target_doc_id'):
                if any(doc.get(k) and doc[k] not in {x['doc_id'] for x in docs} for k in ('replaced_by_doc_id','replacement_target_doc_id')):
                    raise Stop('document_family_reference_outside_selection:' + doc['doc_id'])
        manifest['scopes'] = [{'doc_id': d['doc_id'], 'parse_run_id': d['active_parse_run_id'], 'projection_id': d['active_retrieval_projection_id']} for d in docs]
        queries = select_queries(conn, docs)
        for table in TABLES:
            columns = schema(conn, table)
            if not columns:
                raise Stop('source_table_missing:' + table)
            keys = pk_columns(conn, table)
            if not keys:
                raise Stop('source_primary_key_missing:' + table)
            count = 0
            default_values = {col: value for (t,col),value in WHITELIST.items() if t == table}
            path = package / 'tables' / (table + '.jsonl')
            acl_path=package/'acl'/(table+'.jsonl') if table in ACL_FIELDS else None
            acl_context=acl_path.open('w',encoding='ascii') if acl_path else contextlib.nullcontext(None)
            acl_changed=0
            with path.open('w', encoding='ascii') as out, conn.cursor() as cur, acl_context as acl_out:
                statement = sql.SQL('COPY (SELECT row_to_json(q)::text FROM ({}) q) TO STDOUT').format(queries[table])
                with cur.copy(statement) as copy:
                    for item in copy.rows():
                        row = normalize(table, json.loads(item[0]))
                        if acl_out is not None:
                            original={k:row.get(k) for k in ACL_FIELDS[table]}
                            rewritten=apply_acl(table,row,acl)
                            changed=original!={k:rewritten.get(k) for k in ACL_FIELDS[table]}
                            acl_out.write(canonical({'pk':[row[k] for k in keys],'original_acl':original,'original_acl_sha256':digest(original),'changed':changed})+'\n')
                            acl_changed+=int(changed)
                            row=rewritten
                        if table == 'retrieval_chunks' and (row['source_scope'] != 'kb' or row.get('case_id')):
                            raise Stop('non_kb_retrieval_row')
                        # Detect actual artifact roots even when an older deployment
                        # used different platform defaults. No addresses are recorded.
                        for value in path_references(row, ['/']):
                            for category, segment in [('ir','/document-ir/'),('annotations','/document-structure-annotations/'),('projections','/document-retrieval-projections/')]:
                                if segment in value:
                                    prefix = value.split(segment)[0] + segment[:-1]
                                    source_roots.setdefault(category + '_' + digest(prefix)[:8], prefix)
                            if table == 'files' and row.get('storage_key') and value.endswith('/' + row['storage_key']):
                                prefix = value[:-len(row['storage_key'])-1]
                                source_roots.setdefault('storage_' + digest(prefix)[:8], prefix)
                            if any(value.startswith(prefix + '/') for prefix in source_roots.values()):
                                paths.add(value)
                        for (t, col), default in WHITELIST.items():
                            if t == table:
                                if count == 0:
                                    default_values[col] = row.get(col)
                                elif row.get(col) != default_values.get(col):
                                    default_values.pop(col, None)
                        out.write(canonical(row) + '\n')
                        count += 1
            manifest['tables'][table] = {'columns': columns, 'pk': keys, 'count': count,
                                        'defaults': default_values, 'sha256': _sha256(path)}
            if acl_path:
                manifest['acl_policy']['tables'][table]={'examined':count,'changed':acl_changed,'path':'acl/'+acl_path.name,'sha256':_sha256(acl_path)}
        selected_ids={d['doc_id'] for d in docs}
        selected_files={d['source_file_id'] for d in docs}
        file_rows={r['file_id']:r for r in rows(package/'tables/files.jsonl')}
        repairs={r['repair_id'] for r in rows(package/'tables/document_structure_repairs.jsonl')}
        folder_ids={r['folder_id'] for r in rows(package/'tables/library_folders.jsonl')}
        if any(r.get('folder_id') and r['folder_id'] not in folder_ids for r in file_rows.values()):
            raise Stop('folder_dependency_missing')
        triples={(d['doc_id'],d['active_parse_run_id'],d['active_retrieval_projection_id']) for d in docs}
        for table in TABLES:
            for row in rows(package/'tables'/(table+'.jsonl')):
                if table=='documents' and row.get('owner_kind')!='knowledge':
                    raise Stop('non_knowledge_document')
                if table=='kb_documents' and row.get('doc_type') in ('patient_record','case'):
                    raise Stop('non_kb_document_type')
                if table in ('document_parse_runs','document_retrieval_projections','document_structure_annotations','document_structure_repairs'):
                    if row.get('source_document_id') not in selected_ids:
                        raise Stop('foreign_document_reference:'+table)
                    if row.get('source_file_id') and row['source_file_id'] not in selected_files:
                        raise Stop('historical_proof_file_outside_selection:'+table)
                if table=='document_parse_runs':
                    if row.get('source_file_sha256')!=file_rows[row['source_file_id']]['file_sha256']:
                        raise Stop('parse_file_hash_dependency_mismatch')
                    if row.get('structure_repair_id') and row['structure_repair_id'] not in repairs:
                        raise Stop('structure_repair_dependency_missing')
                if table in ('kb_chunks','retrieval_chunks','trigraph_entities','trigraph_edges'):
                    triple=(row.get('doc_id'),row.get('run_id') if table=='retrieval_chunks' else row.get('parse_run_id'),row.get('projection_id'))
                    if triple not in triples:
                        raise Stop('foreign_projection_triple:'+table)
        # Source originals use storage_key first, exactly as the platform reader.
        for row in rows(package / 'tables/files.jsonl'):
            from app.core.storage import require_local_path
            original = require_local_path(row)
            if not original.is_file():
                raise Stop('source_original_missing:' + str(row['file_id']))
            if _sha256(original) != row['file_sha256']:
                raise Stop('source_original_hash_mismatch:' + str(row['file_id']))
            paths.add(str(original))
        # Include entire immutable generation, not only its manifest entries.
        for row in rows(package / 'tables/document_parse_runs.jsonl'):
            raw = json.loads(row['artifact_paths_json'] or '{}')
            generation = Path(raw.get('generation_dir', ''))
            if not generation.is_dir():
                raise Stop('generation_missing')
            paths.update(str(p) for p in generation.rglob('*') if p.is_file())
        # Immutable artifact readers verify sibling manifests.
        for value in list(paths):
            source=Path(value)
            if source.is_file() and any(segment in value for segment in ('/document-structure-annotations/','/document-retrieval-projections/')):
                paths.update(str(p) for p in source.parent.rglob('*') if p.is_file())
        # Projection identity is immutable, including the source embedding identity.
        for row in rows(package / 'tables/document_retrieval_projections.jsonl'):
            artifact = load(Path(row['artifact_path']))
            for key in ('embedding_identity', 'embedding_model', 'embedding_model_identity'):
                if key in artifact:
                    identities.add(canonical(artifact[key]))
        existing_paths = set()
        for value in sorted(paths):
            source = Path(value)
            if source.is_dir():
                continue
            if not source.is_file():
                raise Stop('referenced_file_missing:' + source.name)
            candidates = [(name, prefix) for name, prefix in source_roots.items() if value.startswith(prefix + '/')]
            if not candidates:
                raise Stop('file_outside_source_roots:' + source.name)
            name, prefix = max(candidates, key=lambda x: len(x[1]))
            category = name.split('_')[0]
            relative = source.relative_to(prefix).as_posix()
            key = category + '/' + relative
            if key in existing_paths:
                raise Stop('file_destination_collision:' + key)
            existing_paths.add(key)
            sha = _sha256(source)
            blob = package / 'blobs' / sha
            if not blob.exists():
                shutil.copyfile(source, blob)
            manifest['files'].append({'source': value, 'root': category, 'relative': relative,
                                      'sha256': sha, 'bytes': source.stat().st_size})
        base = collection_suffix()
        cfg = qdrant('GET', base)['config']['params']['vectors']
        if not isinstance(cfg, dict) or not isinstance(cfg.get('size'), int):
            raise Stop('unnamed_dense_vector_required')
        points_count, counts = 0, {}
        with (package / 'points.jsonl').open('w', encoding='ascii') as out:
            for scope in manifest['scopes']:
                offset = None
                count = 0
                chunk_rows=conn.execute("SELECT chunk_id FROM retrieval_chunks WHERE source_scope='kb' AND doc_id=%s AND run_id=%s AND projection_id=%s",(scope['doc_id'],scope['parse_run_id'],scope['projection_id'])).fetchall()
                expected_ids={int(hashlib.sha1(r['chunk_id'].encode()).hexdigest()[:15],16) for r in chunk_rows}
                while True:
                    payload = {'limit':128, 'with_payload':True, 'with_vector':True,
                               'filter':{'must':[{'key':k,'match':{'value':v}} for k,v in {'source_scope':'kb','doc_id':scope['doc_id'],'run_id':scope['parse_run_id'],'projection_id':scope['projection_id']}.items()]}}
                    if offset is not None:
                        payload['offset'] = offset
                    page = qdrant('POST', base + '/points/scroll', payload)
                    for point in page['points']:
                        pl = point['payload']
                        if pl.get('source_scope') != 'kb' or pl.get('case_id') or pl.get('doc_id') != scope['doc_id']:
                            raise Stop('non_kb_point')
                        if point['id'] not in expected_ids:
                            raise Stop('unexpected_or_duplicate_point')
                        expected_ids.remove(point['id'])
                        chunk_id = pl.get('chunk_id')
                        if not isinstance(chunk_id,str) or not chunk_id:
                            raise Stop('point_chunk_id_missing')
                        if point['id'] != int(hashlib.sha1(chunk_id.encode()).hexdigest()[:15],16):
                            raise Stop('point_identity_invalid')
                        out.write(canonical(point) + '\n')
                        points_count += 1
                        count += 1
                    offset = page.get('next_page_offset')
                    if offset is None:
                        break
                if expected_ids:
                    raise Stop('projection_points_missing:'+scope['projection_id'])
                counts[scope['projection_id']] = count
        expected = conn.execute(sql.SQL('SELECT count(*) n FROM ({}) q').format(queries['retrieval_chunks'])).fetchone()['n']
        if points_count != expected:
            raise Stop('point_count_mismatch:' + str(points_count) + ':' + str(expected))
        manifest['qdrant'] = {'vectors':cfg,'count':points_count,'counts':counts,'sha256':_sha256(package/'points.jsonl')}
        manifest['source_embedding_identity'] = sorted(identities)
    manifest['source_roots'] = source_roots
    required_artifact_members(package,manifest)
    manifest['complete'] = True
    manifest['elapsed_seconds'] = round(time.monotonic()-started,3)
    dump(package / 'manifest.json', manifest)
    return {'verdict':'OK','documents':len(manifest['scopes']),'points':points_count,'seconds':manifest['elapsed_seconds']}


def required_artifact_members(package,manifest):
    declared={f['source'] for f in manifest['files']}
    for row in rows(package/'tables/document_parse_runs.jsonl'):
        paths=json.loads(row.get('artifact_paths_json') or '{}')
        required=[str(Path(paths.get('generation_dir',''))/'source_manifest.json')]+list((paths.get('files') or {}).values())
        if any(path not in declared for path in required):
            raise Stop('package_ir_artifact_member_missing')
    for table,filename in (('document_structure_annotations','structure_annotation_manifest.json'),('document_retrieval_projections','retrieval_projection_manifest.json')):
        for row in rows(package/'tables'/(table+'.jsonl')):
            artifact=row.get('artifact_path')
            if not artifact or artifact not in declared or str(Path(artifact).parent/filename) not in declared:
                raise Stop('package_artifact_manifest_member_missing:'+table)


def validate_package(package):
    m = load(package / 'manifest.json')
    if m.get('format') != FORMAT or not m.get('complete') or tuple(m['tables']) != tuple(sorted(TABLES)):
        raise Stop('manifest_format_or_table_allowlist_invalid')
    if m.get('type_policy') not in (None,TYPE_POLICY):
        raise Stop('package_type_policy_unsupported')
    for table,info in (m.get('acl_policy') or {}).get('tables',{}).items():
        if table not in ACL_FIELDS or info['path']!='acl/'+table+'.jsonl' or _sha256(package/info['path'])!=info['sha256']:
            raise Stop('package_acl_audit_invalid')
    for table, info in m['tables'].items():
        path = package / 'tables' / (table + '.jsonl')
        if not path.is_file() or _sha256(path) != info['sha256']:
            raise Stop('table_integrity_failed:' + table)
    if _sha256(package / 'points.jsonl') != m['qdrant']['sha256']:
        raise Stop('points_integrity_failed')
    for f in m['files']:
        p = Path(f['relative'])
        if p.is_absolute() or '..' in p.parts or f['root'] not in ROOT_NAMES:
            raise Stop('unsafe_file_destination')
        blob = package / 'blobs' / f['sha256']
        if not blob.is_file() or blob.stat().st_size != f['bytes'] or _sha256(blob) != f['sha256']:
            raise Stop('file_integrity_failed:' + f['sha256'])
    required_artifact_members(package,m)
    scopes={(x['doc_id'],x['parse_run_id'],x['projection_id']) for x in m['scopes']}
    expected={}
    for row in rows(package/'tables/retrieval_chunks.jsonl'):
        triple=(row.get('doc_id'),row.get('run_id'),row.get('projection_id'))
        chunk_id=row.get('chunk_id')
        if row.get('source_scope')!='kb' or row.get('case_id') or triple not in scopes or not isinstance(chunk_id,str) or not chunk_id:
            raise Stop('package_retrieval_scope_invalid')
        point_id=int(hashlib.sha1(chunk_id.encode()).hexdigest()[:15],16)
        if point_id in expected:
            raise Stop('package_duplicate_point_identity')
        expected[point_id]=(chunk_id,triple)
    point_count=0
    for point in rows(package/'points.jsonl'):
        payload=point.get('payload') or {}
        identity=(payload.get('chunk_id'),(payload.get('doc_id'),payload.get('run_id'),payload.get('projection_id')))
        if payload.get('source_scope')!='kb' or payload.get('case_id') or expected.pop(point.get('id'),None)!=identity:
            raise Stop('package_point_membership_invalid')
        point_count+=1
    if expected or point_count!=m['qdrant']['count'] or point_count!=m['tables']['retrieval_chunks']['count']:
        raise Stop('package_point_membership_incomplete')
    return m


def mapped_row(table, row, manifest, target_roots, omitted=()):
    mapping = {prefix: target_roots[name.split('_')[0]] for name,prefix in manifest['source_roots'].items()}
    result = rewrite_path_prefixes(row, mapping)
    if table == 'files' and result.get('storage_key'):
        result['stored_path'] = str(Path(target_roots['storage']) / result['storage_key'])
    for name in omitted:
        result.pop(name, None)
    if prefix_residues(result, [p for p in mapping if p not in mapping.values()]):
        raise Stop('source_prefix_residue:' + table)
    return result


def stage(conn, package, manifest, target_roots, omissions, conversions):
    """COPY into temporary tables; only used by import, never preflight."""
    for table in TABLES:
        name = 'kbpkg_' + table
        conn.execute(sql.SQL('CREATE TEMP TABLE {} ON COMMIT DROP AS SELECT * FROM {} WITH NO DATA').format(sql.Identifier(name),sql.Identifier(table)))
        for column in conversions.get(table,{}):
            conn.execute(sql.SQL('ALTER TABLE {} ALTER COLUMN {} TYPE TEXT').format(sql.Identifier(name),sql.Identifier(column)))
        cols = [x['name'] for x in manifest['tables'][table]['columns'] if not x['generated'] and x['name'] not in omissions.get(table,())]
        with conn.cursor() as cur, cur.copy(sql.SQL('COPY {} ({}) FROM STDIN').format(sql.Identifier(name),sql.SQL(',').join(map(sql.Identifier,cols)))) as copy:
            types = {x['name']:x['type'] for x in manifest['tables'][table]['columns']}
            for row in rows(package/'tables'/(table+'.jsonl')):
                row = mapped_row(table,row,manifest,target_roots,omissions.get(table,()))
                copy.write_row([Jsonb(row[col]) if types[col] in ('jsonb','json') and row[col] is not None else row[col] for col in cols])


def actual_rows(conn, table, expected_batch, pk, json_columns=(), *, exact_hashes=False, target_json_columns=()):
    clauses=sql.SQL(' OR ').join(sql.SQL('(')+sql.SQL(' AND ').join(sql.SQL('t.{}=%s').format(sql.Identifier(k)) for k in pk)+sql.SQL(')') for _ in expected_batch)
    params=tuple(row[k] for row in expected_batch for k in pk)
    null_columns=sorted(set(json_columns)|set(target_json_columns))
    query=sql.SQL('SELECT row_to_json(t)::text AS row,{} AS json_nulls FROM {} t WHERE {}').format(json_null_expression(null_columns),sql.Identifier(table),clauses)
    found=conn.execute(query,params).fetchall(); result={}
    for record in found:
        row=json.loads(record['row'])
        if json_columns:
            precise=json.loads(record['row'],parse_float=Decimal,parse_int=Decimal)
            for column in json_columns:
                row[column]=precise.get(column)
            row['__kbpkg_json_sql_nulls']=record['json_nulls']
        if exact_hashes:
            row['__kbpkg_exact_hash']=exact_row_hash(record['row'],record['json_nulls'])
        result[tuple(row[k] for k in pk)]=row
    return result


def validate_json_batch(conn,table,column,target_type,values):
    for value in values:
        try:
            strict_json(value)
        except (ValueError,UnicodeError,TypeError):
            raise Stop('invalid_json_value:'+table+'.'+column) from None
    try:
        # The target PG parser is authoritative for numeric/Unicode constraints.
        # A failed cast ends this read-only preflight transaction and no writes occur.
        statement=sql.SQL('SELECT count(value::{}) AS checked FROM unnest(%s::text[]) v(value)').format(sql.SQL(target_type))
        return conn.execute(statement,(values,)).fetchone()['checked']
    except (psycopg.Error,UnicodeError):
        raise Stop('invalid_json_value_for_target:'+table+'.'+column) from None


def preflight(package, report=None):
    started = time.monotonic()
    problems, omissions, skips, duplicates = [], {}, {}, []
    equivalences=[]; conversions={}
    acl={'private_documents':0,'private_documents_missing_target_owner':0}
    try:
        m = validate_package(package)
        target_roots = roots()
        with connection() as conn:
            for table in TABLES:
                meta = m['tables'][table]
                target=schema(conn,table); target_by_name={x['name']:x for x in target}
                enabled=m.get('type_policy')==TYPE_POLICY
                p, omitted = compare_columns(table,meta['columns'],target,meta['defaults'],equivalence=enabled)
                conversions[table]={}
                for col in meta['columns']:
                    if col['name'] in target_by_name:
                        kind=type_equivalence(col['type'],target_by_name[col['name']]['type'],enabled)
                        if kind and kind!='exact':
                            equivalences.append({'table':table,'column':col['name'],'source_type':col['type'],'target_type':target_by_name[col['name']]['type'],'rule':kind,'non_null_checked':0})
                            if kind=='validated_text_to_json':
                                conversions[table][col['name']]=target_by_name[col['name']]['type']
                problems.extend(p)
                omissions[table] = omitted
                if p:
                    continue
                if pk_columns(conn,table) != meta['pk']:
                    problems.append('primary_key_mismatch:' + table)
                    continue
                skips[table] = 0
                for group in batches(rows(package/'tables'/(table+'.jsonl')),100):
                    expected = [mapped_row(table,r,m,target_roots,omitted) for r in group]
                    for column,target_type in conversions[table].items():
                        values=[row[column] for row in expected if row[column] is not None]
                        checked=validate_json_batch(conn,table,column,target_type,values) if values else 0
                        next(x for x in equivalences if x['table']==table and x['column']==column)['non_null_checked']+=checked
                    found = actual_rows(conn,table,expected,meta['pk'],conversions[table])
                    for row in expected:
                        key = tuple(row[k] for k in meta['pk'])
                        if key in found:
                            if row_conflict(row,found[key],conversions[table]):
                                problems.append('primary_key_content_conflict:' + table + ':' + digest(key)[:12])
                            else:
                                skips[table] += 1
                if table == 'files':
                    hashes = [r['file_sha256'] for r in rows(package/'tables/files.jsonl')]
                    duplicates = [dict(r) for r in conn.execute('SELECT file_id,file_sha256 FROM files WHERE file_sha256=ANY(%s)',(hashes,))]
            private=[r for r in rows(package/'tables/kb_documents.jsonl') if r.get('visibility_scope')=='user']
            acl['private_documents']=len(private)
            owner_ids=list({r.get('owner_user_id') for r in private if r.get('owner_user_id')})
            if owner_ids and schema(conn,'users'):
                existing={r['user_id'] for r in conn.execute('SELECT user_id FROM users WHERE user_id=ANY(%s)',(owner_ids,))}
                acl['private_documents_missing_target_owner']=sum(r.get('owner_user_id') not in existing for r in private)
            protected=['kb_documents']+[t for t in ('text_supplement_drafts','text_supplement_events','text_supplement_page_images') if m['tables'][t]['count']]
            privileges=conn.execute("""SELECT c.relname,pg_has_role(current_user,c.relowner,'USAGE') OR (SELECT rolsuper FROM pg_roles WHERE rolname=current_user) AS can_alter FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname=ANY(%s)""",(protected,)).fetchall()
            for item in privileges:
                if not item['can_alter']:
                    problems.append('rollback_privilege_missing:'+item['relname'])
        cfg = qdrant('GET',collection_suffix())['config']['params']['vectors']
        if any(cfg.get(k) != m['qdrant']['vectors'].get(k) for k in ('size','distance')):
            problems.append('qdrant_vector_config_mismatch')
        point_skips = 0
        for group in batches(rows(package/'points.jsonl')):
            found = {p['id']:p for p in qdrant('POST',collection_suffix()+'/points',{'ids':[p['id'] for p in group],'with_payload':True,'with_vector':True})}
            for point in group:
                old = found.get(point['id'])
                if old is not None:
                    if canonical(old) != canonical(point):
                        problems.append('point_content_conflict:' + str(point['id']))
                    else:
                        point_skips += 1
        required_by_device = {}
        for root in set(target_roots.values()):
            ancestor = Path(root)
            while not ancestor.exists() and ancestor.parent != ancestor:
                ancestor = ancestor.parent
            if not ancestor.is_dir() or not os.access(ancestor,os.W_OK|os.X_OK):
                problems.append('target_root_not_writable:' + root)
            required_by_device[ancestor.stat().st_dev] = (ancestor,0)
        for f in m['files']:
            target = Path(target_roots[f['root']])/f['relative']
            if target.exists():
                if not target.is_file() or _sha256(target) != f['sha256']:
                    problems.append('target_file_content_conflict:' + f['relative'])
            else:
                ancestor = target.parent
                while not ancestor.exists():
                    ancestor = ancestor.parent
                a,size = required_by_device[ancestor.stat().st_dev]
                required_by_device[ancestor.stat().st_dev] = (a,size+f['bytes'])
        for ancestor,size in required_by_device.values():
            if shutil.disk_usage(ancestor).free < size*1.2 + 64*1024*1024:
                problems.append('insufficient_file_disk_space')
        result = {'verdict':'STOP' if problems else 'OK','reasons':problems,'omitted_columns':omissions,
                  'identical_rows':skips,'identical_points':point_skips,'duplicate_files':duplicates,'acl':acl,
                  'warnings':['private_documents_keep_source_acl_target_owner_missing'] if acl['private_documents_missing_target_owner'] else [],
                  'manifest_sha256':_sha256(package/'manifest.json'),'type_equivalences':equivalences,'json_conversions':conversions,'seconds':round(time.monotonic()-started,3)}
    except Stop as exc:
        result = {'verdict':'STOP','reasons':[str(exc)]}
    if report:
        dump(report,result)
    return result


def target_fingerprint():
    from psycopg.conninfo import conninfo_to_dict
    from urllib.parse import urlsplit
    s=settings(); info=conninfo_to_dict(s.pg_dsn); url=urlsplit(str(s.qdrant_url))
    return digest({'database':{k:info.get(k,'') for k in ('host','port','dbname')},
                   'qdrant':{'scheme':url.scheme,'host':url.hostname,'port':url.port,'path':url.path,'collection':str(s.qdrant_collection)}})


def receipt_log_path(receipt_path, name):
    return receipt_path.with_name(receipt_path.name + '.' + name + '.jsonl')


def append_log(path, values):
    with path.open('a',encoding='ascii') as handle:
        for value in values:
            handle.write(canonical(value)+'\n')
        handle.flush(); os.fsync(handle.fileno())


def _import_package_body(package, receipt_path):
    started=time.monotonic()
    if receipt_path.exists():
        receipt=load(receipt_path)
        if receipt.get('target_fingerprint')!=target_fingerprint():
            raise Stop('receipt_target_mismatch')
        if receipt.get('complete') and not receipt.get('rolled_back') and receipt.get('manifest_sha256')==_sha256(package/'manifest.json'):
            result=verify_package(package)
            if result['verdict']!='OK':
                raise Stop('repeat_import_conflict_or_missing_data')
            return {'verdict':'OK','idempotent':True,'inserted_rows':0,'inserted_points':0}
        raise Stop('receipt_exists_incomplete_use_rollback')
    check=preflight(package)
    if check['verdict']!='OK':
        return check
    m=validate_package(package); target_roots=roots()
    receipt={'format':FORMAT,'manifest_sha256':_sha256(package/'manifest.json'),
             'row_hash_policy':ROW_HASH_POLICY,'target_fingerprint':target_fingerprint(),'roots':target_roots,'rows':{},
             'points':{'path':receipt_log_path(receipt_path,'points').name,'count':0},
             'files':[],'directories':[],'staging_files':[],'complete':False,'db_committed':False}
    dump(receipt_path,receipt)
    with connection(readonly=False) as conn:
        for f in m['files']:
            target=Path(target_roots[f['root']])/f['relative']
            if target.exists():
                if _sha256(target)!=f['sha256']:
                    raise Stop('target_file_changed_after_preflight')
                continue
            missing=[]; ancestor=target.parent
            while not ancestor.exists():
                missing.append(str(ancestor)); ancestor=ancestor.parent
            receipt['directories'].extend(x for x in reversed(missing) if x not in receipt['directories'])
            receipt['files'].append({'path':str(target),'sha256':f['sha256']})
            dump(receipt_path,receipt)
            target.parent.mkdir(parents=True,exist_ok=True)
            staging_file=target.with_name('.'+target.name+'.kbpkg-'+digest(str(receipt_path))[:12]+'.staging')
            try:
                with staging_file.open('xb') as out,(package/'blobs'/f['sha256']).open('rb') as source:
                    created=os.fstat(out.fileno())
                    receipt['staging_files'].append({'path':str(staging_file),'device':created.st_dev,'inode':created.st_ino})
                    dump(receipt_path,receipt)
                    shutil.copyfileobj(source,out,1024*1024)
                    out.flush(); os.fsync(out.fileno())
                stat=staging_file.stat()
                receipt['files'][-1]['device']=stat.st_dev
                receipt['files'][-1]['inode']=stat.st_ino
                dump(receipt_path,receipt)
                os.link(staging_file,target)
                staging_file.unlink()
            except FileExistsError:
                raise Stop('file_creation_race') from None
        stage(conn,package,m,target_roots,check['omitted_columns'],check['json_conversions'])
        for table in TABLES:
            conn.execute(sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(sql.Identifier(table)))
        # Re-check under table locks. Stage only rows this import owns.
        for table in TABLES:
            meta=m['tables'][table]
            for group in batches(rows(package/'tables'/(table+'.jsonl')),500):
                expected=[mapped_row(table,r,m,target_roots,check['omitted_columns'][table]) for r in group]
                found=actual_rows(conn,table,expected,meta['pk'],check['json_conversions'][table])
                for row in expected:
                    old=found.get(tuple(row[k] for k in meta['pk']))
                    if old is not None and row_conflict(row,old,check['json_conversions'][table]):
                        raise Stop('row_changed_after_preflight:'+table)
            join=sql.SQL(' AND ').join(sql.SQL('t.{}=s.{}').format(sql.Identifier(k),sql.Identifier(k)) for k in meta['pk'])
            conn.execute(sql.SQL('CREATE TEMP TABLE {} ON COMMIT DROP AS SELECT s.* FROM {} s WHERE NOT EXISTS (SELECT 1 FROM {} t WHERE {})').format(sql.Identifier('kbpkg_new_'+table),sql.Identifier('kbpkg_'+table),sql.Identifier(table),join))
        for table in TABLES:
            cols=[c['name'] for c in m['tables'][table]['columns'] if not c['generated'] and c['name'] not in check['omitted_columns'][table]]
            expressions=[sql.SQL('NULL') if table=='kb_documents' and c in ('active_parse_run_id','latest_parse_run_id','active_retrieval_projection_id','active_projection_hash') else (sql.SQL('s.{}::{}').format(sql.Identifier(c),sql.SQL(check['json_conversions'][table][c])) if c in check['json_conversions'][table] else sql.SQL('s.{}').format(sql.Identifier(c))) for c in cols]
            statement=sql.SQL('INSERT INTO {} ({}) SELECT {} FROM {} s').format(sql.Identifier(table),sql.SQL(',').join(map(sql.Identifier,cols)),sql.SQL(',').join(expressions),sql.Identifier('kbpkg_new_'+table))
            if table=='document_structure_nodes':
                statement+=sql.SQL(' ORDER BY level NULLS FIRST,structure_node_id')
            conn.execute(statement)
        conn.execute('UPDATE kb_documents t SET active_parse_run_id=s.active_parse_run_id,latest_parse_run_id=s.latest_parse_run_id,active_retrieval_projection_id=s.active_retrieval_projection_id,active_projection_hash=s.active_projection_hash FROM kbpkg_new_kb_documents s WHERE t.doc_id=s.doc_id')
        # Durable planned receipt before commit, with actual full target row hashes.
        for table in TABLES:
            meta=m['tables'][table]
            join=sql.SQL(' AND ').join(sql.SQL('t.{}=s.{}').format(sql.Identifier(k),sql.Identifier(k)) for k in meta['pk'])
            json_cols=[c['name'] for c in schema(conn,table) if c['type'] in ('json','jsonb')]
            query=sql.SQL('COPY (SELECT row_to_json(t)::text,{}::text FROM {} t JOIN {} s ON {}) TO STDOUT').format(json_null_expression(json_cols),sql.Identifier(table),sql.Identifier('kbpkg_new_'+table),join)
            path=receipt_log_path(receipt_path,table); count=0
            with path.open('x',encoding='ascii') as handle,conn.cursor() as cur,cur.copy(query) as copy:
                for value in copy.rows():
                    row=json.loads(value[0]);handle.write(canonical({'pk':[row[k] for k in meta['pk']],'hash':exact_row_hash(value[0],json.loads(value[1]))})+'\n');count+=1
                handle.flush();os.fsync(handle.fileno())
            receipt['rows'][table]={'path':path.name,'count':count,'sha256':_sha256(path)}
        dump(receipt_path,receipt)
        conn.commit()
    receipt['db_committed']=True
    dump(receipt_path,receipt)
    point_log=receipt_path.parent/receipt['points']['path']
    if not point_log.exists():
        point_log.touch()
    for group in batches(rows(package/'points.jsonl'),256):
        old={p['id']:p for p in qdrant('POST',collection_suffix()+'/points',{'ids':[p['id'] for p in group],'with_payload':True,'with_vector':True})}
        new=[]
        for point in group:
            if point['id'] in old:
                if canonical(point)!=canonical(old[point['id']]):
                    raise Stop('point_changed_after_preflight')
            else:
                new.append(point)
        # A log is append-only; never rewrite millions of row keys per point batch.
        append_log(point_log,[{'id':p['id'],'hash':digest(p)} for p in new])
        if new:
            qdrant('PUT',collection_suffix()+'/points?wait=true',{'points':new})
        receipt['points']['count']+=len(new)
    receipt['points']['sha256']=_sha256(point_log)
    receipt['complete']=True;receipt['elapsed_seconds']=round(time.monotonic()-started,3)
    dump(receipt_path,receipt)
    return {'verdict':'OK','inserted_rows':sum(v['count'] for v in receipt['rows'].values()),'inserted_points':receipt['points']['count'],'new_files':len(receipt['files']),'seconds':receipt['elapsed_seconds']}


def verify_package(package, report=None):
    started=time.monotonic()
    m=validate_package(package)
    result=preflight(package)
    errors=result.get('reasons',[])[:]
    for table in TABLES:
        if result.get('identical_rows',{}).get(table)!=m['tables'][table]['count']:
            errors.append('row_count_or_hash_mismatch:'+table)
    if result.get('identical_points')!=m['qdrant']['count']:
        errors.append('point_count_or_exact_vector_mismatch')
    target_roots=roots()
    for f in m['files']:
        path=Path(target_roots[f['root']])/f['relative']
        if not path.is_file() or _sha256(path)!=f['sha256']:
            errors.append('target_file_integrity_failed:'+f['relative'])
    answer={'verdict':'STOP' if errors else 'OK','reasons':errors,'row_counts':result.get('identical_rows',{}),
            'points':result.get('identical_points',0),'files':len(m['files']), 'source_prefix_residues':0 if not any('prefix_residue' in x for x in errors) else None,
            'all_vectors_compared':True,'seconds':round(time.monotonic()-started,3)}
    if report:
        dump(report,answer)
    return answer


def _rollback_body(receipt_path, execute=False):
    receipt=load(receipt_path)
    if receipt.get('roots')!=roots() or receipt.get('target_fingerprint')!=target_fingerprint():
        raise Stop('rollback_target_mismatch')
    if receipt.get('rolled_back'):
        return {'verdict':'OK','already_rolled_back':True}
    with connection(readonly=not execute) as conn:
        if execute:
            for table in TABLES:
                conn.execute(sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(sql.Identifier(table)))
        for table,meta in receipt['rows'].items():
            path=receipt_path.parent/meta['path']
            if _sha256(path)!=meta['sha256']:
                raise Stop('receipt_log_integrity_failed')
            pk=pk_columns(conn,table)
            json_cols=[c['name'] for c in schema(conn,table) if c['type'] in ('json','jsonb')]
            exact=receipt.get('row_hash_policy')==ROW_HASH_POLICY
            for group in batches(rows(path),500):
                expected=[dict(zip(pk,item['pk'])) for item in group]
                found=actual_rows(conn,table,expected,pk,exact_hashes=exact,target_json_columns=json_cols if exact else ())
                for item in group:
                    row=found.get(tuple(item['pk']))
                    if row is not None and (row['__kbpkg_exact_hash'] if exact else digest(row))!=item['hash']:
                        raise Stop('rollback_row_modified:'+table)
        point_log=receipt_path.parent/receipt['points']['path']
        if receipt['points'].get('sha256') and _sha256(point_log)!=receipt['points']['sha256']:
            raise Stop('receipt_point_log_integrity_failed')
        if point_log.exists():
            for group in batches(rows(point_log),256):
                found={p['id']:p for p in qdrant('POST',collection_suffix()+'/points',{'ids':[p['id'] for p in group],'with_payload':True,'with_vector':True})}
                for item in group:
                    if item['id'] in found and digest(found[item['id']])!=item['hash']:
                        raise Stop('rollback_point_modified')
        for item in receipt['files']:
            path=Path(item['path'])
            if path.exists():
                stat=path.stat()
                if item.get('device')!=stat.st_dev or item.get('inode')!=stat.st_ino:
                    continue
                if _sha256(path)!=item['sha256']:
                    raise Stop('rollback_file_modified')
        if not execute:
            return {'verdict':'OK','dry_run':True,'rows':sum(x['count'] for x in receipt['rows'].values()),'points':receipt['points']['count'],'files':len(receipt['files'])}
        # Only the named append-only audit trigger is disabled; all FKs remain on.
        triggers=conn.execute("""SELECT c.relname,t.tgname,t.tgenabled FROM pg_trigger t
          JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_proc p ON p.oid=t.tgfoid
          WHERE NOT t.tgisinternal AND ((c.relname=ANY(%s) AND p.proname='text_supplement_append_only') OR (c.relname='kb_documents' AND t.tgname='trg_kb_document_identity_cleanup'))""",(['text_supplement_drafts','text_supplement_events','text_supplement_page_images'],)).fetchall()
        for tr in triggers:
            if tr['tgenabled']!='D':
                conn.execute(sql.SQL('ALTER TABLE {} DISABLE TRIGGER {}').format(sql.Identifier(tr['relname']),sql.Identifier(tr['tgname'])))
        for table in TABLES:
            conn.execute(sql.SQL('CREATE TEMP TABLE {} ON COMMIT DROP AS SELECT * FROM {} WITH NO DATA').format(sql.Identifier('kbpkg_rollback_'+table),sql.Identifier(table)))
            meta=receipt['rows'].get(table)
            if not meta:
                continue
            pk=pk_columns(conn,table)
            with conn.cursor() as cur,cur.copy(sql.SQL('COPY {} ({}) FROM STDIN').format(sql.Identifier('kbpkg_rollback_'+table),sql.SQL(',').join(map(sql.Identifier,pk)))) as copy:
                for item in rows(receipt_path.parent/meta['path']):
                    copy.write_row(item['pk'])
        conn.execute('UPDATE kb_documents t SET active_parse_run_id=NULL,latest_parse_run_id=NULL,active_retrieval_projection_id=NULL,active_projection_hash=NULL FROM kbpkg_rollback_kb_documents s WHERE t.doc_id=s.doc_id')
        for table in reversed(TABLES):
            pk=pk_columns(conn,table)
            join=sql.SQL(' AND ').join(sql.SQL('t.{}=s.{}').format(sql.Identifier(k),sql.Identifier(k)) for k in pk)
            conn.execute(sql.SQL('DELETE FROM {} t USING {} s WHERE {}').format(sql.Identifier(table),sql.Identifier('kbpkg_rollback_'+table),join))
        for tr in triggers:
            option={'O':'ENABLE','A':'ENABLE ALWAYS','R':'ENABLE REPLICA','D':'DISABLE'}[tr['tgenabled']]
            conn.execute(sql.SQL('ALTER TABLE {} '+option+' TRIGGER {}').format(sql.Identifier(tr['relname']),sql.Identifier(tr['tgname'])))
        conn.commit()
    if point_log.exists():
        for group in batches(rows(point_log),256):
            qdrant('POST',collection_suffix()+'/points/delete?wait=true',{'points':[x['id'] for x in group]})
    for value in receipt.get('staging_files',[]):
        path=Path(value['path'])
        if path.exists():
            stat=path.stat()
            if value['device']==stat.st_dev and value['inode']==stat.st_ino:
                path.unlink()
    preserved_external_files=0
    for item in receipt['files']:
        path=Path(item['path'])
        if path.exists():
            stat=path.stat()
            if item.get('device')==stat.st_dev and item.get('inode')==stat.st_ino:
                if _sha256(path)!=item['sha256']:
                    raise Stop('rollback_file_modified_after_validation')
                path.unlink()
            else:
                preserved_external_files+=1
    for value in reversed(receipt['directories']):
        try:
            Path(value).rmdir()
        except OSError:
            pass
    receipt['rolled_back']=True
    dump(receipt_path,receipt)
    return {'verdict':'OK','rolled_back':True,'preserved_external_files':preserved_external_files}


@contextlib.contextmanager
def target_operation_lock():
    # A session lock spans DB commit, point upserts/deletes and file cleanup.
    # Concurrent package commands cannot claim the same newly-created object.
    with psycopg.connect(settings().pg_dsn,autocommit=True) as lock:
        lock.execute('SELECT pg_advisory_lock(618191914)')
        yield


def import_package(package,receipt_path):
    with target_operation_lock():
        return _import_package_body(package,receipt_path)


def rollback(receipt_path,execute=False):
    if not execute:
        return _rollback_body(receipt_path,False)
    with target_operation_lock():
        return _rollback_body(receipt_path,True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    for command in ('export','preflight','import','verify','rollback'):
        p=commands.add_parser(command)
        if command!='rollback':
            p.add_argument('--package',type=Path,required=True)
        if command=='export':
            p.add_argument('--doc-ids',type=Path)
            p.add_argument('--source-commit-file',type=Path)
            p.add_argument('--acl',choices=('keep','system'),default='keep')
        if command in ('preflight','verify'):
            p.add_argument('--report',type=Path)
        if command in ('import','rollback'):
            p.add_argument('--receipt',type=Path,required=True)
        if command=='rollback':
            p.add_argument('--execute',action='store_true')
    args=parser.parse_args()
    try:
        if args.command=='export':
            ids=None
            if args.doc_ids:
                ids=[x.strip() for x in args.doc_ids.read_text(encoding='ascii').splitlines() if x.strip()]
            result=export_package(args.package,ids,args.source_commit_file,args.acl)
        elif args.command=='preflight':
            result=preflight(args.package,args.report)
        elif args.command=='import':
            result=import_package(args.package,args.receipt)
        elif args.command=='verify':
            result=verify_package(args.package,args.report)
        else:
            result=rollback(args.receipt,args.execute)
    except Stop as exc:
        result={'verdict':'STOP','reasons':[str(exc)]}
    except Exception as exc:
        # Error messages may contain DSNs, provider credentials or SQL values.
        result={'verdict':'STOP','reasons':['operation_failed:'+type(exc).__name__]}
    print(canonical(result))
    return 0 if result['verdict']=='OK' else 2


if __name__=='__main__':
    sys.exit(main())
