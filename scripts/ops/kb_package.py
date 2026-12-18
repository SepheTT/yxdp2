#!/usr/bin/env python3
"""Offline active KB package. No service startup, model calls or schema migration.

Run with the source/target backend on PYTHONPATH. Credentials are read only from
platform settings. The directory package is intentionally transparent and uses
streaming PostgreSQL COPY JSONL plus exact Qdrant float JSON representations.
"""
from __future__ import annotations

import argparse
import base64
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
import unicodedata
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
UPDATE_FORMAT = 'kb-offline-package/v2'
MEMBER_FORMAT = 'kb-offline-package/v2-document'
BASELINE_FORMAT = 'kb-package-target-baseline/v1'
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


def require_json_object(value, reason):
    if not isinstance(value, dict):
        raise Stop(reason)
    return value


def load_json_object(path, reason):
    try:
        return require_json_object(load(path), reason)
    except (ValueError, RecursionError):
        raise Stop(reason) from None


def decode_json(raw, reason):
    if not isinstance(raw, str):
        raise Stop(reason)
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        raise Stop(reason) from None


def decode_json_object(raw, reason):
    return require_json_object(decode_json(raw, reason), reason)


def matches_shape(value, shape):
    if isinstance(shape, dict):
        return isinstance(value, dict) and all(
            key in value and matches_shape(value[key], field) for key, field in shape.items()
        )
    if isinstance(shape, list):
        return isinstance(value, list) and all(matches_shape(item, shape[0]) for item in value)
    if isinstance(shape, tuple):
        return type(value) in shape
    if isinstance(shape, type):
        return type(value) is shape
    return shape(value)


def require_shape(value, shape, reason):
    if not matches_shape(value, shape):
        raise Stop(reason)
    return value


def optional_shape(value, fields, reason):
    for key, shape in fields.items():
        if key in value:
            require_shape(value[key], shape, reason)


def nonempty_text(value):
    return isinstance(value, str) and bool(value) and '\0' not in value


def nonnegative_int(value):
    return type(value) is int and value >= 0


def leaf_name(value):
    return nonempty_text(value) and Path(value).name == value and value != '..'


def string_map(value):
    return isinstance(value, dict) and all(nonempty_text(item) for item in value.values())


def rows(path: Path, *, reason='package_jsonl_record_invalid'):
    try:
        with path.open(encoding='utf-8') as handle:
            for line in handle:
                if line.strip():
                    yield decode_json_object(line, reason)
    except UnicodeError:
        raise Stop(reason) from None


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


def select_queries(conn, docs, retained=()):
    ids = [x['doc_id'] for x in docs]
    runs = [x['active_parse_run_id'] for x in docs]
    projections = [x['active_retrieval_projection_id'] for x in docs]
    file_ids = [x['source_file_id'] for x in docs]
    quote_list = lambda values: sql.SQL(',').join(sql.Literal(x) for x in values) if values else sql.SQL('NULL')
    if retained:
        runs.extend(x['parse_run_id'] for x in retained)
        projections.extend(x['projection_id'] for x in retained)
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
    local_table_bases = sql.SQL("""SELECT repair.repair_payload_json::jsonb->'base' AS base
        FROM document_structure_repairs repair
        WHERE repair.repair_id IN (SELECT structure_repair_id FROM document_parse_runs WHERE parse_run_id IN ({}))
          AND repair.repair_kind='table'
          AND repair.repair_payload_json::jsonb->>'schema_version'='local-table-repair/v1'""").format(all_runs)
    all_projections = sql.SQL("""{} UNION SELECT p.projection_id
        FROM ({}) repair JOIN document_retrieval_projections p
          ON p.projection_id=repair.base->>'base_projection_id'
          AND p.projection_hash=repair.base->>'base_projection_hash'
          AND p.parse_run_id=repair.base->>'base_parse_run_id'
          AND p.source_document_id=repair.base->>'doc_id'""").format(all_projections, local_table_bases)
    result = {}
    result['library_folders'] = sql.SQL('SELECT * FROM library_folders WHERE folder_id IN (WITH RECURSIVE selected AS (SELECT f.* FROM library_folders f JOIN files s ON s.folder_id=f.folder_id WHERE s.file_id IN ({}) UNION SELECT p.* FROM library_folders p JOIN selected c ON c.parent_folder_id=p.folder_id) SELECT folder_id FROM selected)').format(fileset)
    result['files'] = sql.SQL('SELECT * FROM files WHERE file_id IN ({})').format(fileset)
    result['documents'] = sql.SQL("SELECT * FROM documents WHERE owner_kind='knowledge' AND document_id IN ({})").format(docset)
    result['kb_documents'] = sql.SQL('SELECT * FROM kb_documents WHERE doc_id IN ({})').format(docset)
    for t in ('document_parse_runs', 'document_parse_pages', 'document_content_units', *_PARSE_MEMBER_TABLES):
        result[t] = sql.SQL('SELECT * FROM {} WHERE parse_run_id IN ({})').format(sql.Identifier(t), runset)
    result['document_parse_pages'] = sql.SQL("""SELECT * FROM document_parse_pages
        WHERE parse_run_id IN ({}) OR parse_run_id IN (
          SELECT base->>'base_parse_run_id' FROM ({}) repair)""").format(runset, local_table_bases)
    result['document_structure_repairs'] = sql.SQL('SELECT * FROM document_structure_repairs WHERE repair_id IN (SELECT structure_repair_id FROM document_parse_runs WHERE parse_run_id IN ({}))').format(all_runs)
    result['document_parse_runs'] = sql.SQL('SELECT * FROM document_parse_runs WHERE parse_run_id IN ({})').format(all_runs)
    result['document_structure_annotations'] = sql.SQL('SELECT * FROM document_structure_annotations WHERE annotation_id IN (SELECT structure_annotation_id FROM document_retrieval_projections WHERE projection_id IN ({}))').format(all_projections)
    result['document_structure_nodes'] = sql.SQL('SELECT * FROM document_structure_nodes WHERE annotation_id IN (SELECT structure_annotation_id FROM document_retrieval_projections WHERE projection_id IN ({})) ORDER BY level NULLS FIRST,structure_node_id').format(all_projections)
    result['document_retrieval_projections'] = sql.SQL('SELECT * FROM document_retrieval_projections WHERE projection_id IN ({})').format(all_projections)
    for t in ('kb_chunks', 'retrieval_chunks', 'trigraph_entities', 'trigraph_edges'):
        run_column='run_id' if t=='retrieval_chunks' else 'parse_run_id'
        condition=sql.SQL("x.source_scope='kb' AND ") if t=='retrieval_chunks' else sql.SQL('')
        result[t]=sql.SQL('SELECT x.* FROM {} x JOIN document_retrieval_projections p ON p.source_document_id=x.doc_id AND p.parse_run_id=x.{} AND p.projection_id=x.projection_id WHERE {}p.projection_id IN ({})').format(sql.Identifier(t),sql.Identifier(run_column),condition,proset)

    for t in ('kb_document_identity_events', 'text_supplement_drafts', 'text_supplement_events', 'text_supplement_page_images'):
        result[t] = sql.SQL('SELECT * FROM {} WHERE doc_id IN ({})').format(sql.Identifier(t), docset)
    return result


def supplement_rollback_scopes(conn, doc_id, active_scope):
    """Carry complete retained body versions when there is a supplement ledger."""
    if not conn.execute(
        "SELECT 1 FROM text_supplement_events WHERE doc_id=%s AND event_kind IN ('served','rollback') LIMIT 1",
        (doc_id,),
    ).fetchone():
        return []
    retained = [dict(row) for row in conn.execute(
        """SELECT p.source_document_id AS doc_id,p.parse_run_id,p.projection_id
           FROM document_retrieval_projections p
           WHERE p.source_document_id=%s AND p.projection_id<>%s
             AND p.activated_at IS NOT NULL AND p.status IN ('superseded','verified')
             AND (p.chunk_count=0 OR EXISTS (
                 SELECT 1 FROM retrieval_chunks r WHERE r.source_scope='kb'
                   AND r.doc_id=p.source_document_id AND r.run_id=p.parse_run_id
                   AND r.projection_id=p.projection_id))
           ORDER BY p.projection_id""",
        (doc_id, active_scope['projection_id']),
    )]
    pairs = {(scope['parse_run_id'], scope['projection_id']) for scope in [active_scope, *retained]}
    for event in conn.execute(
        "SELECT payload_json FROM text_supplement_events WHERE doc_id=%s AND event_kind='rollback'", (doc_id,),
    ):
        payload = load_supplement_event_payload({**event, 'event_kind': 'rollback'})
        for key in ('from_pair', 'to_pair'):
            pair = payload[key]
            if (pair['parse_run_id'], pair['projection_id']) not in pairs:
                raise Stop('supplement_rollback_pair_not_retained')
    return retained


def member_rollback_scopes(conn, doc_id, active_scope):
    """Select signed rollback dependencies even before the first ledger event."""
    retained = supplement_rollback_scopes(conn, doc_id, active_scope)
    runs = {r['parse_run_id']: r for r in conn.execute(
        'SELECT * FROM document_parse_runs WHERE source_document_id=%s', (doc_id,))}
    repairs = {r['repair_id']: r for r in conn.execute(
        'SELECT * FROM document_structure_repairs WHERE source_document_id=%s', (doc_id,))}
    projections = {r['projection_id']: r for r in conn.execute(
        'SELECT * FROM document_retrieval_projections WHERE source_document_id=%s', (doc_id,))}
    required = required_cell_repair_scopes([active_scope, *retained], runs, repairs, projections)
    keys = ('doc_id', 'parse_run_id', 'projection_id')
    required.update(tuple(scope[key] for key in keys) for scope in retained)
    required.discard(tuple(active_scope[key] for key in keys))
    return [dict(zip(keys, pair)) for pair in sorted(required)]


def index_contract(collection):
    from app.retrieval.vector_qdrant import QDRANT_KEYWORD_FILTER_FIELDS
    from app.services.canonical_ingest_service import _embedding_identity_from_settings
    from app.services.document_ingest_contract import (
        LEXICAL_ANALYZER_VERSION, UNICODE_TOKENIZER_VERSION, VNEXT_RETRIEVAL_PROJECTION_SCHEMA_VERSION,
    )

    embedding = _embedding_identity_from_settings()
    params = collection['config']['params']
    vector = params['vectors']
    payload = collection.get('payload_schema') or {}
    indexes = {field: (payload.get(field) or {}).get('data_type') for field in QDRANT_KEYWORD_FILTER_FIELDS}
    if (not isinstance(vector, dict) or vector.get('size') != embedding['dimension']
            or not vector.get('distance') or any(kind != 'keyword' for kind in indexes.values())
            or settings().vector_backend != 'qdrant'):
        raise Stop('qdrant_index_contract_unsupported')
    return {
        'embedding_identity': embedding, 'dense_vectors': vector, 'payload_indexes': indexes,
        'sparse_vectors': params.get('sparse_vectors') or {},
        'projection_schema_version': VNEXT_RETRIEVAL_PROJECTION_SCHEMA_VERSION,
        'lexical_analyzer_version': LEXICAL_ANALYZER_VERSION,
        'tokenizer_version': UNICODE_TOKENIZER_VERSION,
    }


def check_projection_contract(package, manifest):
    contract = manifest['index_contract']
    blobs = {f['source']: f['sha256'] for f in manifest['files']}
    for row in load_table_rows(package, 'document_retrieval_projections', manifest):
        artifact = load_projection_blob(package/'blobs'/blobs[row['artifact_path']])
        actual = {
            'embedding_identity': artifact['embedding_identity'],
            'lexical_analyzer_version': artifact['lexical_analyzer_version'],
            'tokenizer_version': artifact['chunk_policy']['tokenizer_version'],
            'projection_schema_version': artifact['schema_version'],
        }
        for key, value in actual.items():
            if value != contract[key]:
                raise Stop('package_projection_index_contract_mismatch:' + key)
    for point in load_package_points(package):
        vector = point['vector']
        if len(vector) != contract['embedding_identity']['dimension']:
            raise Stop('package_vector_dimension_mismatch')


PROJECTION_IDENTITY_FIELDS = {key: nonempty_text for key in (
    'projection_id', 'source_document_id', 'parse_run_id', 'structure_annotation_id', 'document_ir_hash',
    'annotation_hash', 'projection_identity_hash', 'projection_hash',
)}
ANNOTATION_IDENTITY_FIELDS = {key: nonempty_text for key in (
    'annotation_id', 'source_document_id', 'parse_run_id', 'document_ir_hash',
    'annotation_identity_hash', 'annotation_hash',
)}


def load_projection_blob(path):
    from app.services.document_structure_contract import FIGURE_TEXT_KIND
    from app.services.document_ocr_quality import EXCLUDED_PAGES
    from app.services.document_retrieval_projection_service import ProjectionV3Error, validate_document_retrieval_projection_v3

    reason = 'document_projection_artifact_invalid'
    artifact = require_shape(load_json_object(path, reason), {
        **PROJECTION_IDENTITY_FIELDS, 'schema_version': nonempty_text, 'lexical_analyzer_version': nonempty_text,
        'chunk_policy': {'tokenizer_version': nonempty_text}, 'embedding_identity': EMBEDDING_FIELDS,
        'stats': dict, 'chunks': [{'chunk_id': nonempty_text, 'evidence_text': str, 'source_ref': dict,
                                  'source_unit_id': nonempty_text, 'paragraph_id': nonempty_text, 'chunk_order': int}],
        'semantic_parents': [{'semantic_parent_id': nonempty_text, 'child_chunk_ids': [nonempty_text]}],
        'unit_coverage': [{'unit_id': nonempty_text, 'unit_kind': nonempty_text, 'chunk_ids': [nonempty_text]}],
        'excluded_units': [dict],
    }, reason)
    optional_shape(artifact, {'reading_groups': [{'members': [dict]}]}, reason)
    optional_shape(artifact['chunk_policy'], {
        EXCLUDED_PAGES: [int], 'child_max_tokens': int, 'parent_max_tokens': int, 'token_overlap': int,
        'table_continuation_policy': (str, type(None)),
    }, reason)
    optional_shape(artifact['stats'], {EXCLUDED_PAGES: [int], 'table_page_safety': dict}, reason)
    nullable_text = (str, type(None))
    for chunk in artifact['chunks']:
        optional_shape(chunk, {'semantic_parent_id': nullable_text, 'child_order_in_parent': (int, type(None)),
                               'token_count': int, 'page_no': (int, type(None))}, reason)
        ref = chunk['source_ref']
        optional_shape(ref, {'source_boundary_receipt': (dict, type(None)), 'source_item_id': nullable_text,
                             'role_hint': nullable_text, 'block_kind': nullable_text, 'window_policy': dict}, reason)
        boundary = ref.get('source_boundary_receipt')
        if boundary is not None:
            optional_shape(boundary, {'repair_kind': nullable_text}, reason)
            if ref.get('source_item_id') and ref.get('unit_kind') == 'block':
                require_shape(ref, {'block_id': nonempty_text}, reason)
        if ref.get('unit_kind') == FIGURE_TEXT_KIND:
            require_shape(ref, {'source_boundary_receipt': dict}, reason)
            require_shape(artifact['chunk_policy'], {'child_max_tokens': int, 'token_overlap': int}, reason)
    for parent in artifact['semantic_parents']:
        optional_shape(parent, {'token_count': int}, reason)
    try:
        return validate_document_retrieval_projection_v3(artifact)
    except ProjectionV3Error:
        raise Stop(reason) from None


def load_artifact_manifest(path, filename, identity_fields, reason):
    manifest = require_shape(load_json_object(path, reason), {
        **identity_fields, 'schema_version': nonempty_text, 'artifact_hashes': {filename: nonempty_text},
    }, reason)
    require_shape(manifest['artifact_hashes'], string_map, reason)
    return manifest


def load_annotation_blob(path):
    from app.services.document_structure_annotation_service import (
        StructureAnnotationError, validate_document_structure_annotation,
    )

    reason = 'document_annotation_artifact_invalid'
    annotation = require_shape(load_json_object(path, reason), {
        **ANNOTATION_IDENTITY_FIELDS, 'schema_version': nonempty_text, 'ruleset_version': nonempty_text,
        'structure_nodes': [{'structure_node_id': nonempty_text}],
        'unit_annotations': [{'source_unit_id': nonempty_text}],
    }, reason)
    for node in annotation['structure_nodes']:
        require_shape(node, {'span_conflict_reasons': [str], 'source_provenance_json': list}, reason)
    try:
        return validate_document_structure_annotation(annotation)
    except StructureAnnotationError:
        raise Stop(reason) from None


UPDATE_GOVERNANCE_TABLES = {'kb_documents', 'documents', 'files', 'library_folders', 'kb_document_identity_events'}
REPAIR_LEDGERS = {
    'document_structure_repairs': 'source_document_id',
    'text_supplement_drafts': 'doc_id',
    'text_supplement_events': 'doc_id',
    'text_supplement_page_images': 'doc_id',
}
ACTIVE_FIELDS = {
    'latest_parse_run_id', 'active_parse_run_id', 'active_retrieval_projection_id', 'active_projection_hash',
    'retrieval_tier', 'lifecycle_identity', 'lifecycle_hash', 'graph_status', 'graph_domain',
    'graph_entity_count', 'graph_domain_stale', 'availability_state', 'ingest_warning_codes_json',
    'index_status', 'parse_status', 'is_searchable', 'status_updated_at', 'last_ingest_stage',
    'last_index_error_text', 'last_parse_error_text',
}
SWITCH_DOCUMENT_FIELDS = ACTIVE_FIELDS - {
    'active_parse_run_id', 'active_retrieval_projection_id', 'active_projection_hash', 'status_updated_at',
}


def document_baseline(conn, doc_id):
    document = conn.execute(
        """SELECT d.*, f.file_sha256, f.lifecycle_status AS file_lifecycle,
                  r.document_ir_hash, n.owner_kind
           FROM kb_documents d LEFT JOIN files f ON f.file_id=d.source_file_id
           LEFT JOIN documents n ON n.document_id=d.doc_id
           LEFT JOIN document_parse_runs r
             ON r.parse_run_id=d.active_parse_run_id AND r.source_document_id=d.doc_id
           WHERE d.doc_id=%s""", (doc_id,),
    ).fetchone()
    if document is None:
        return None
    governance = {key: document[key] for key in (
        *ACL_FIELDS['kb_documents'], 'source_channel', 'doc_type', 'doc_title',
        'document_family_key', 'source_version_state', 'replaced_by_doc_id',
        'replacement_target_doc_id', 'default_retrieval_excluded', 'owner_kind',
    )}
    governance['document'] = conn.execute(
        'SELECT * FROM documents WHERE document_id=%s', (doc_id,),
    ).fetchone()
    governance['file'] = conn.execute(
        """SELECT visibility_scope,owner_user_id,department_id,uploaded_by,folder_id,
                  source_channel,lifecycle_status FROM files WHERE file_id=%s""",
        (document['source_file_id'],),
    ).fetchone()
    governance['folders'] = conn.execute(
        """WITH RECURSIVE parents AS (
             SELECT l.* FROM library_folders l JOIN files f ON f.folder_id=l.folder_id WHERE f.file_id=%s
             UNION SELECT l.* FROM library_folders l JOIN parents p ON l.folder_id=p.parent_folder_id
           ) SELECT * FROM parents ORDER BY folder_id""", (document['source_file_id'],),
    ).fetchall()
    governance['bindings'] = conn.execute(
        """SELECT binding_id,skill_id,binding_scope,binding_role,enabled,priority
           FROM skill_kb_bindings WHERE doc_id=%s ORDER BY binding_id""", (doc_id,),
    ).fetchall()
    governance['managed_assets'] = conn.execute(
        """SELECT target_environment_key,asset_type,asset_key,lifecycle_state,target_refs_json
           FROM content_managed_assets WHERE target_refs_json::jsonb->>'kb_doc_id'=%s
           ORDER BY target_environment_key,asset_type,asset_key""", (doc_id,),
    ).fetchall()
    repairs = conn.execute(
        """WITH RECURSIVE ancestry(parse_run_id) AS (
             SELECT CAST(%s AS varchar) UNION
             SELECT repair.base_parse_run_id FROM ancestry a JOIN document_parse_runs r USING(parse_run_id)
               JOIN document_structure_repairs repair ON repair.repair_id=r.structure_repair_id
           )
           SELECT repair.repair_id,repair.repair_hash,repair.repair_kind
           FROM ancestry a JOIN document_parse_runs r USING(parse_run_id)
             JOIN document_structure_repairs repair ON repair.repair_id=r.structure_repair_id
           ORDER BY repair.repair_id""", (document['active_parse_run_id'],),
    ).fetchall()
    return {
        'doc_id': doc_id, 'source_file_id': document['source_file_id'], 'file_sha256': document['file_sha256'],
        'parse_run_id': document['active_parse_run_id'], 'projection_id': document['active_retrieval_projection_id'],
        'projection_hash': document['active_projection_hash'], 'document_ir_hash': document['document_ir_hash'],
        'repairs_sha256': digest(repairs), 'governance_sha256': digest(governance),
        'ready': bool(document['is_searchable'] and document['index_status'] == 'success'
                      and document['parse_status'] == 'success' and document['owner_kind'] == 'knowledge'
                      and document['file_lifecycle'] == 'active' and document['document_ir_hash']
                      and document['active_retrieval_projection_id'] and document['active_projection_hash']
                      and document['source_version_state'] == 'current'
                      and not document['current_ingest_request_id'] and not document['active_job_id']),
    }


def check_repair_ledgers(conn, package, manifest, doc_id):
    for table, owner in REPAIR_LEDGERS.items():
        metadata = manifest['tables'][table]
        keys = metadata['pk']
        source_keys = {tuple(r[key] for key in keys) for r in load_table_rows(package, table, manifest)}
        if table == 'document_structure_repairs':
            # A ledger row can exist before a repair builds or activates a
            # parse run. Match the export's dependency rule for the target's
            # active parse and its ancestors, independent of attempt state.
            query = sql.SQL("""WITH RECURSIVE ancestry(parse_run_id) AS (
                SELECT active_parse_run_id FROM kb_documents WHERE doc_id=%s
                UNION
                SELECT repair.base_parse_run_id FROM ancestry a
                   JOIN document_parse_runs r USING(parse_run_id)
                   JOIN document_structure_repairs repair ON repair.repair_id=r.structure_repair_id
            )
            SELECT r.structure_repair_id AS repair_id FROM ancestry a
               JOIN document_parse_runs r USING(parse_run_id)
            WHERE r.structure_repair_id IS NOT NULL""")
        else:
            query = sql.SQL('SELECT {} FROM {} WHERE {}=%s').format(
                sql.SQL(',').join(map(sql.Identifier, keys)), sql.Identifier(table), sql.Identifier(owner),
            )
        if any(tuple(record[key] for key in keys) not in source_keys for record in conn.execute(query, (doc_id,))):
            raise Stop('target_only_repair:' + table)


def target_original(conn, baseline):
    from app.core.storage import require_local_path

    row = conn.execute('SELECT * FROM files WHERE file_id=%s', (baseline['source_file_id'],)).fetchone()
    if not row or row['file_sha256'] != baseline['file_sha256']:
        raise Stop('target_original_identity_changed')
    try:
        path = require_local_path(row).resolve()
        if not path.is_file():
            raise Stop('target_original_missing')
        actual = _sha256(path)
    except FileNotFoundError:
        raise Stop('target_original_missing') from None
    except OSError:
        raise Stop('target_original_unreadable') from None
    if actual != baseline['file_sha256']:
        raise Stop('target_original_sha_mismatch')
    return digest([row['file_id'], str(path), actual])


def load_ir_artifact_paths(raw):
    reason = 'package_ir_artifact_paths_invalid'
    return require_shape(decode_json_object(raw, reason), {
        'generation_dir': nonempty_text, 'files': string_map, 'hashes': string_map,
    }, reason)


def load_member_ir(package, manifest):
    from app.services.document_distillation_scope import canonical_hash
    from app.services.document_ir_repository_service import DOCUMENT_IR_FILE

    scope = manifest['scopes'][0]
    run = next((row for row in load_table_rows(package, 'document_parse_runs', manifest)
                if row['parse_run_id'] == scope['parse_run_id']), None)
    if not run or run['source_document_id'] != scope['doc_id']:
        raise Stop('member_ir_scope_invalid')
    paths = load_ir_artifact_paths(run['artifact_paths_json'])
    ir_path = paths['files'].get(DOCUMENT_IR_FILE)
    blob = next((member for member in manifest['files'] if member['source'] == ir_path), None)
    if not blob:
        raise Stop('member_ir_missing')
    ir = load_document_ir_blob(package/'blobs'/blob['sha256'], supplement_dependencies=True)
    if (ir['parse_run_id'] != scope['parse_run_id']
            or ir['ir_hash'] != run['document_ir_hash']
            or ir['ir_hash'] != manifest['source_baseline']['document_ir_hash']
            or canonical_hash(ir) != paths['hashes'].get(DOCUMENT_IR_FILE)):
        raise Stop('member_ir_identity_mismatch')
    return ir


def target_supplement_snapshot(conn, baseline):
    from app.services.document_ir_repository_service import DOCUMENT_IR_FILE, verify_document_ir_artifacts

    row = conn.execute(
        'SELECT artifact_paths_json FROM document_parse_runs WHERE parse_run_id=%s AND source_document_id=%s',
        (baseline['parse_run_id'], baseline['doc_id']),
    ).fetchone()
    if not row:
        raise Stop('target_active_ir_missing')
    paths = load_ir_artifact_paths(row['artifact_paths_json'])
    ir_path = paths['files'].get(DOCUMENT_IR_FILE)
    ir_hash = paths['hashes'].get(DOCUMENT_IR_FILE)
    if not ir_path or not ir_hash:
        raise Stop('target_active_ir_missing')
    try:
        ir = verify_document_ir_artifacts(
            {'files': {DOCUMENT_IR_FILE: ir_path}, 'hashes': {DOCUMENT_IR_FILE: ir_hash}},
            expected_document_ir_hash=baseline['document_ir_hash'],
        )[DOCUMENT_IR_FILE]
    except AttributeError:
        raise Stop('document_ir_artifact_invalid') from None
    validate_ir_shape(ir, 'document_ir_artifact_invalid')
    if ir.get('parse_run_id') != baseline['parse_run_id']:
        raise Stop('target_active_ir_identity_mismatch')
    return supplement_snapshot(ir)


def load_document_ir_blob(path, *, supplement_dependencies=False):
    reason = 'member_ir_structure_invalid'
    ir = load_json_object(path, reason)
    validate_ir_shape(ir, reason)
    if supplement_dependencies:
        from app.services.text_supplement_contract import effective_inverse_operations, effective_operations

        for operation in effective_operations(ir) + effective_inverse_operations(ir):
            require_shape(operation, {
                'confirmation_receipt': {'render_id': nonempty_text, 'page_image_sha256': nonempty_text},
                'draft_id': nonempty_text, 'revision': nonnegative_int, 'payload_hash': nonempty_text,
                'page_no': nonnegative_int,
            }, reason)
    return ir


def validate_ir_shape(ir, reason):
    from app.services.text_supplement_contract import MANIFEST_KEY

    block_id = {'block_id': nonempty_text}
    require_shape(ir, {'parse_run_id': nonempty_text, 'ir_hash': nonempty_text, 'blocks': [block_id]}, reason)
    optional_shape(ir, {
        MANIFEST_KEY: [{'operation_id': nonempty_text}],
        'text_supplement_inverse_markers': string_map,
        **{key: [dict] for key in ('tables', 'table_rows', 'table_cells', 'figures')},
    }, reason)
    for block in ir['blocks']:
        optional_shape(block, {'text_supplement_segments': [{'text': str}]}, reason)
        for segment in block.get('text_supplement_segments', []):
            optional_shape(segment, {'operation_id': (str, type(None)), 'revert_operation_id': (str, type(None))}, reason)
    for operation in ir.get(MANIFEST_KEY, []):
        optional_shape(operation, {
            'anchor': (dict, type(None)), 'ranges': [{'unit_id': nonempty_text}],
            'inverse': (dict, type(None)), 'confirmation_receipt': dict,
        }, reason)
        if operation.get('anchor') is not None:
            optional_shape(operation['anchor'], {
                'anchor_unit_id': (str, type(None)), 'next_unit_id': (str, type(None)),
            }, reason)
        if operation.get('confirmation_receipt') is not None:
            require_shape(operation['confirmation_receipt'], SUPPLEMENT_CONFIRMATION_FIELDS, reason)
        if operation.get('operation_kind') == 'revert':
            require_shape(operation, {'reverts_operation_id': nonempty_text}, reason)
        inverse = operation.get('inverse')
        if not inverse:
            continue
        if inverse.get('mode') == 'segments':
            require_shape(inverse, {'expected_text': str, 'restore_segments': [dict]}, reason)
            for segment in inverse['restore_segments']:
                optional_shape(segment, {'source_block': (dict, type(None)), 'confirmation_receipt': (dict, type(None)),
                                         'receipt_hash': (str, type(None))}, reason)
                if segment.get('source_block') is not None:
                    optional_shape(segment['source_block'], {'source_ref': (dict, type(None))}, reason)
        else:
            require_shape(inverse, {'before_blocks': [block_id], 'after_blocks': [block_id]}, reason)


def supplement_snapshot(ir):
    from app.services.text_supplement_contract import (
        SupplementError, effective_inverse_operations, effective_operations, inverse_block_hash,
        require_segment_inverse,
    )

    operations = effective_operations(ir)
    blocks = {block['block_id']: block for block in ir['blocks']}
    snapshot = {}
    for operation in operations:
        operation_id = operation['operation_id']
        inverse = operation.get('inverse') or {}
        if operation_id in snapshot or not inverse:
            raise Stop('effective_supplement_inverse_missing_or_duplicate')
        if inverse.get('mode') == 'segments':
            restore_segments = inverse['restore_segments']
            source_proof = all(
                (s.get('source_block') or {}).get('source_ref')
                or s.get('confirmation_receipt') or s.get('receipt_hash')
                for s in restore_segments
            )
            try:
                require_segment_inverse(ir, operation_id, inverse)
                inverse_conflict = []
            except SupplementError as exc:
                inverse_conflict = ['conflict', *exc.detail.get('dependencies', [])]
            removed = {
                block_id for block_id, block in blocks.items()
                if not restore_segments and block.get('text_supplement_segments')
                and all(s.get('operation_id') == operation_id for s in block['text_supplement_segments'])
            }
        else:
            source_proof = all(block.get('source_ref') for block in inverse['before_blocks'])
            removed = {b['block_id'] for b in inverse['after_blocks']} - {
                b['block_id'] for b in inverse['before_blocks']
            }
            inverse_conflict = sorted(
                block['block_id'] for block in inverse['after_blocks']
                if block['block_id'] not in blocks
                or inverse_block_hash(block) != inverse_block_hash(blocks[block['block_id']])
            )
        dependents = sorted(
            op['operation_id'] for op in operations if op['operation_id'] != operation_id
            and (any((op.get('anchor') or {}).get(key) in removed
                     for key in ('anchor_unit_id', 'next_unit_id'))
                 or any(r['unit_id'] in removed for r in op.get('ranges') or []))
        )
        snapshot[operation_id] = {'operation': operation, 'inverse_conflict': inverse_conflict,
                                  'removed_blocks': sorted(removed), 'inverse_dependents': dependents,
                                  'inverse_source_proof': source_proof}
    for operation in effective_inverse_operations(ir):
        snapshot[operation['operation_id']] = {'operation': operation}
    return snapshot


def check_member_supplements(package, manifest):
    ir = load_member_ir(package, manifest)
    snapshot = supplement_snapshot(ir)
    scopes = {(s['parse_run_id'], s['projection_id'])
              for s in manifest['scopes'] + manifest['retained_scopes']}
    confirmations = set()
    for event in load_table_rows(package, 'text_supplement_events', manifest):
        if event['doc_id'] != manifest['scopes'][0]['doc_id']:
            raise Stop('member_supplement_scope_invalid')
        body = load_supplement_event_payload(event)
        if event['event_kind'] == 'rollback':
            if any((body[key]['parse_run_id'], body[key]['projection_id']) not in scopes
                   for key in ('from_pair', 'to_pair')):
                raise Stop('supplement_rollback_pair_not_retained')
        elif event['event_kind'] == 'confirm':
            confirmations.add((event['subject_id'], digest(body)))
    images = {}
    doc_id = manifest['scopes'][0]['doc_id']
    for image in load_table_rows(package, 'text_supplement_page_images', manifest):
        metadata, png_sha = load_supplement_image(image)
        if image['doc_id'] == doc_id:
            images[image['render_id']] = image, metadata, png_sha
    if snapshot:
        drafts = {(d['draft_id'], d['revision'], d['payload_hash'])
                  for d in load_table_rows(package, 'text_supplement_drafts', manifest) if d['doc_id'] == doc_id}
        for entry in snapshot.values():
            op = entry['operation']
            confirmation = op['confirmation_receipt']
            image, metadata, png_sha = images.get(confirmation['render_id'], (None, None, None))
            if (not entry.get('inverse_source_proof', True)
                    or (op['draft_id'], op['revision'], op['payload_hash']) not in drafts
                    or (op['draft_id'], digest(confirmation)) not in confirmations
                    or not image or image['file_sha256'] != manifest['source_baseline']['file_sha256']
                    or image['page_no'] != op['page_no']
                    or metadata['sha256'] != confirmation['page_image_sha256']
                    or png_sha != confirmation['page_image_sha256']):
                raise Stop('effective_supplement_dependency_missing_or_changed')
    return snapshot


def check_supplement_preservation(current, incoming):
    if current.keys() - incoming.keys():
        raise Stop('target_effective_supplement_missing_from_package')
    if any(incoming[key] != value for key, value in current.items()):
        raise Stop('target_effective_supplement_changed_in_package')


def normalized_title(value):
    return ''.join(unicodedata.normalize('NFKC', value or '').casefold().split())


def classify_document(conn, source, expected, *, allow_update):
    doc_id = source['doc_id']
    same_sha = {r['doc_id'] for r in conn.execute(
        """SELECT d.doc_id FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id
           WHERE f.file_sha256=%s""", (source['file_sha256'],),
    )}
    if same_sha - {doc_id}:
        raise Stop('other_document_same_source_sha')
    current = document_baseline(conn, doc_id)
    if current is None:
        candidates = conn.execute(
            """SELECT doc_title,doc_type,document_family_key FROM kb_documents
               WHERE doc_type=%s OR document_family_key=%s""",
            (source['doc_type'], source.get('document_family_key')),
        )
        name = normalized_title(source['doc_title'])
        family = source.get('document_family_key')
        if any((family and item['document_family_key'] == family)
               or (item['doc_type'] == source['doc_type'] and normalized_title(item['doc_title']) == name)
               for item in candidates):
            raise Stop('same_name_or_family_requires_review')
        return 'add', None
    if current['file_sha256'] != source['file_sha256']:
        raise Stop('same_document_different_source_sha')
    if current['source_file_id'] != source['source_file_id']:
        raise Stop('same_document_different_source_file_id')
    if not current['ready']:
        raise Stop('target_document_not_ready')
    if all(current[field] == source[field] for field in ('parse_run_id', 'projection_id', 'projection_hash')):
        return 'already_active', current
    if not allow_update:
        raise Stop('existing_document_requires_explicit_update')
    if not expected or current != expected:
        raise Stop('target_baseline_mismatch')
    return 'update', current


def check_new_document_acl(conn, package, manifest):
    for table in ACL_FIELDS:
        for row in load_table_rows(package, table, manifest):
            tier = row.get('kb_tier')
            owner = row.get('owner_user_id')
            scope = row.get('visibility_scope')
            if tier == 'department':
                department = row.get('department_id')
                if not department or not conn.execute(
                    'SELECT 1 FROM departments WHERE department_id=%s AND is_active IS TRUE', (department,),
                ).fetchone():
                    raise Stop('new_document_target_department_missing:'+table)
            elif tier == 'personal' or (not tier and scope == 'user' and owner != 'default'):
                if not owner or not conn.execute(
                    'SELECT 1 FROM users WHERE user_id=%s AND is_active IS TRUE', (owner,),
                ).fetchone():
                    raise Stop('new_document_target_owner_missing:'+table)
            elif tier != 'system' and (tier or scope not in ('system', 'shared', 'user')):
                raise Stop('new_document_visibility_unresolved:'+table)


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


def export_package(package: Path, doc_ids=None, source_commit_file=None, acl="keep", *, v2_member=False):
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
    manifest = {'format': MEMBER_FORMAT if v2_member else FORMAT, 'tables': {}, 'files': [], 'source_roots': source_roots,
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
        retained = []
        if v2_member:
            retained = member_rollback_scopes(conn, docs[0]['doc_id'], manifest['scopes'][0])
            manifest['retained_scopes'] = retained
            manifest['source_baseline'] = document_baseline(conn, docs[0]['doc_id'])
        queries = select_queries(conn, docs, retained)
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
        triples={(d['doc_id'],d['parse_run_id'],d['projection_id']) for d in manifest['scopes'] + retained}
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
            if v2_member:
                manifest['original_source_path'] = str(original)
        # Include entire immutable generation, not only its manifest entries.
        for row in rows(package / 'tables/document_parse_runs.jsonl'):
            raw = load_ir_artifact_paths(row['artifact_paths_json'])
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
            artifact = load_json_object(Path(row['artifact_path']), 'document_projection_artifact_invalid')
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
        collection = qdrant('GET', base)
        cfg = collection['config']['params']['vectors']
        if not isinstance(cfg, dict) or not isinstance(cfg.get('size'), int):
            raise Stop('unnamed_dense_vector_required')
        points_count, counts = 0, {}
        with (package / 'points.jsonl').open('w', encoding='ascii') as out:
            for scope in manifest['scopes'] + retained:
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
        if v2_member:
            manifest['index_contract'] = index_contract(collection)
            check_projection_contract(package, manifest)
    manifest['source_roots'] = source_roots
    required_artifact_members(package,manifest)
    if v2_member:
        validate_local_table_dependencies(package, manifest)
    manifest['complete'] = True
    manifest['elapsed_seconds'] = round(time.monotonic()-started,3)
    dump(package / 'manifest.json', manifest)
    return {'verdict':'OK','documents':len(manifest['scopes']),'points':points_count,'seconds':manifest['elapsed_seconds']}


def required_artifact_members(package, manifest, *, validate_json=False):
    from app.services.document_ir_repository_service import DOCUMENT_IR_FILE, MANIFEST_FILE
    from app.services.document_retrieval_projection_repository_service import PROJECTION_FILE
    from app.services.document_structure_annotation_repository_service import ANNOTATION_FILE

    declared = {f['source']: package/'blobs'/f['sha256'] for f in manifest['files']}
    for row in load_table_rows(package, 'document_parse_runs', manifest):
        paths = load_ir_artifact_paths(row['artifact_paths_json'])
        source_manifest = str(Path(paths['generation_dir'])/MANIFEST_FILE)
        required = [source_manifest, *paths['files'].values()]
        if any(path not in declared for path in required):
            raise Stop('package_ir_artifact_member_missing')
        if validate_json:
            ir_path = paths['files'].get(DOCUMENT_IR_FILE)
            if ir_path is None:
                raise Stop('member_ir_missing')
            load_document_ir_blob(declared[ir_path])
            load_artifact_manifest(declared[source_manifest], DOCUMENT_IR_FILE, {
                'source_document_id': nonempty_text, 'parse_run_id': nonempty_text,
                'document_ir_hash': nonempty_text, 'projection_write_token': nonempty_text,
            }, 'document_ir_manifest_structure_invalid')
    for table, artifact_name, filename, identity, reason in (
        ('document_structure_annotations', ANNOTATION_FILE, 'structure_annotation_manifest.json', ANNOTATION_IDENTITY_FIELDS,
         'document_annotation_manifest_structure_invalid'),
        ('document_retrieval_projections', PROJECTION_FILE, 'retrieval_projection_manifest.json', PROJECTION_IDENTITY_FIELDS,
         'document_projection_manifest_structure_invalid'),
    ):
        for row in load_table_rows(package, table, manifest):
            artifact = row['artifact_path']
            sibling = str(Path(artifact).parent/filename)
            if artifact not in declared or sibling not in declared:
                raise Stop('package_artifact_manifest_member_missing:'+table)
            if validate_json:
                if Path(artifact).name != artifact_name:
                    raise Stop(reason)
                load_artifact_manifest(declared[sibling], artifact_name, identity, reason)
                if table == 'document_structure_annotations':
                    load_annotation_blob(declared[artifact])


COLUMN_FIELDS = {'name': nonempty_text, 'type': nonempty_text, 'generated': str}
VECTOR_CONFIG_FIELDS = {'size': nonnegative_int, 'distance': nonempty_text}
EMBEDDING_FIELDS = {'model': nonempty_text, 'revision': nonempty_text, 'dimension': nonnegative_int}
INDEX_CONTRACT_FIELDS = {
    'embedding_identity': EMBEDDING_FIELDS, 'dense_vectors': VECTOR_CONFIG_FIELDS,
    'payload_indexes': string_map, 'sparse_vectors': dict, 'projection_schema_version': nonempty_text,
    'lexical_analyzer_version': nonempty_text, 'tokenizer_version': nonempty_text,
}
TABLE_ROW_FIELDS = {
    'files': {'file_id': nonempty_text, 'file_sha256': nonempty_text},
    'kb_documents': {'doc_id': nonempty_text, 'doc_title': str, 'doc_type': nonempty_text,
                     'document_family_key': (str, type(None)), 'source_file_id': nonempty_text,
                     'active_projection_hash': nonempty_text},
    'document_parse_runs': {'parse_run_id': nonempty_text, 'source_document_id': nonempty_text,
                            'document_ir_hash': nonempty_text, 'artifact_paths_json': str},
    'document_structure_repairs': {'repair_id': nonempty_text, 'source_document_id': nonempty_text},
    'document_structure_annotations': {'artifact_path': nonempty_text},
    'document_retrieval_projections': {'artifact_path': nonempty_text},
    'retrieval_chunks': {'doc_id': nonempty_text, 'run_id': nonempty_text, 'projection_id': nonempty_text,
                         'chunk_id': nonempty_text, 'source_scope': nonempty_text},
    'text_supplement_events': {'doc_id': nonempty_text, 'subject_id': nonempty_text,
                               'event_kind': nonempty_text, 'payload_json': str},
    'text_supplement_drafts': {'doc_id': nonempty_text, 'draft_id': nonempty_text,
                               'revision': nonnegative_int, 'payload_hash': str},
    'text_supplement_page_images': {'doc_id': nonempty_text, 'render_id': nonempty_text, 'file_sha256': nonempty_text,
                                    'page_no': nonnegative_int, 'png_base64': str, 'metadata_json': str},
}


def column_shape(kind):
    if kind.endswith('[]'):
        return (list, type(None))
    if kind in ('json', 'jsonb'):
        return lambda value: True
    if kind in ('smallint', 'integer', 'bigint'):
        return (int, type(None))
    if kind == 'boolean':
        return (bool, type(None))
    if kind in ('real', 'double precision') or kind.startswith('numeric'):
        return (int, float, type(None))
    return (str, type(None))


def load_table_rows(package, table, manifest):
    reason = 'package_table_row_structure_invalid:' + table
    info = manifest['tables'][table]
    fields = {c['name']: column_shape(c['type']) for c in info['columns'] if not c['generated']}
    fields.update({key: (str, int, float, bool) for key in info['pk']})
    fields.update(TABLE_ROW_FIELDS.get(table, {}))
    for row in rows(package/'tables'/(table+'.jsonl')):
        require_shape(row, fields, reason)
        if table in ACL_FIELDS:
            optional_shape(row, {key: (str, type(None)) for key in ACL_FIELDS[table]}, reason)
        if table == 'files':
            optional_shape(row, {'storage_key': (str, type(None))}, reason)
        if table == 'document_parse_runs' and row.get('ocr_quality_json') is not None:
            quality = row['ocr_quality_json']
            if isinstance(quality, str):
                quality = decode_json_object(quality, reason)
            require_shape(quality, dict, reason)
            optional_shape(quality, {'hits': [{'page': int}], 'outcome': str}, reason)
        if table == 'document_structure_repairs' and manifest['format'] != MEMBER_FORMAT:
            payload = decode_json_object(row.get('repair_payload_json'), reason)
            edit = payload.get('edit')
            if isinstance(edit, dict) and edit.get('operation') == 'correct_cell_text':
                raise Stop('local_table_cell_text_member_format_required')
        if manifest['format'] == MEMBER_FORMAT:
            if table == 'document_structure_repairs':
                validate_repair_payloads(row)
            elif table == 'text_supplement_drafts':
                validate_supplement_draft(row)
        yield row


def load_single_row(package, table, manifest):
    records = load_table_rows(package, table, manifest)
    try:
        row = next(records, None)
        if row is None or next(records, None) is not None:
            raise Stop('package_table_row_count_invalid:' + table)
        return row
    finally:
        records.close()


def load_package_points(package):
    reason = 'package_point_membership_invalid'
    for point in rows(package/'points.jsonl'):
        require_shape(point, {'id': nonnegative_int, 'payload': dict, 'vector': [(int, float)]}, reason)
        optional_shape(point['payload'], {
            key: (str, type(None)) for key in ('chunk_id', 'doc_id', 'run_id', 'projection_id', 'source_scope', 'case_id')
        }, reason)
        yield point


SUPPLEMENT_CONFIRMATION_FIELDS = {'render_id': nonempty_text, 'page_image_sha256': nonempty_text}
VERSION_PAIR_FIELDS = {'parse_run_id': nonempty_text, 'projection_id': nonempty_text}


def validate_supplement_draft(row):
    reason = 'member_supplement_draft_payload_invalid'
    body = decode_json_object(row.get('payload_json'), reason)
    require_shape(body, {'base': dict, 'page_no': nonnegative_int, 'operation_kind': nonempty_text}, reason)
    optional_shape(body, {'anchor': (dict, type(None)), 'inverse': (dict, type(None)),
                          'ranges': [{'unit_id': nonempty_text}], 'comparison_regions': [{'bbox': [(int, float)]}]}, reason)


def validate_repair_payloads(row):
    reason = 'member_structure_repair_payload_invalid'
    require_shape(row, {key: str for key in (
        'source_blocks_json', 'source_span_receipts_json', 'repair_payload_json',
    )}, reason)
    require_shape(decode_json(row['source_blocks_json'], reason), [{'block_id': nonempty_text}], reason)
    require_shape(decode_json(row['source_span_receipts_json'], reason), [dict], reason)
    payload = decode_json_object(row['repair_payload_json'], reason)
    kind = row.get('repair_kind') or 'table'
    if kind == 'table' and payload.get('schema_version') == 'local-table-repair/v1':
        from app.services.document_local_table_repair import DocumentStructureRepairError, validate_record

        require_shape(payload, {'base': {key: nonempty_text for key in (
            'doc_id', 'file_id', 'source_file_sha256', 'base_parse_run_id', 'base_projection_id',
            'base_document_ir_hash', 'raw_artifact_hash', 'base_projection_hash',
            'physical_coverage_hash', 'coverage_state_hash',
        )}, 'crop_hash': nonempty_text, 'edit': dict}, reason)
        try:
            validate_record(row, payload)
        except DocumentStructureRepairError:
            raise Stop(reason) from None
        return
    shapes = {
        'table': {'matrix': [[str]], 'caption': [str], 'footnote': [str]},
        'figure_graph': {'nodes': [dict], 'edges': [dict], 'caption': [str]},
        'text_supplement': {'operations': [dict], 'expected_active_pair': VERSION_PAIR_FIELDS},
        'page_text': {'identity': dict, 'pages': [{'render': dict}]},
    }
    require_shape(payload, shapes.get(kind, {}), reason)


def load_supplement_event_payload(event):
    reason = 'member_supplement_payload_invalid'
    body = decode_json_object(event['payload_json'], reason)
    if event['event_kind'] == 'rollback':
        require_shape(body, {'from_pair': VERSION_PAIR_FIELDS, 'to_pair': VERSION_PAIR_FIELDS}, reason)
    elif event['event_kind'] == 'confirm':
        require_shape(body, SUPPLEMENT_CONFIRMATION_FIELDS, reason)
    return body


def load_supplement_image(image):
    reason = 'member_supplement_image_metadata_invalid'
    metadata = require_shape(decode_json_object(image['metadata_json'], reason), {'sha256': nonempty_text}, reason)
    optional_shape(metadata, {'render_spec': dict}, reason)
    if 'render_spec' in metadata:
        optional_shape(metadata['render_spec'], {'unrotated_page_size': [(int, float)]}, reason)
    try:
        png_sha = hashlib.sha256(base64.b64decode(image['png_base64'], validate=True)).hexdigest()
    except ValueError:
        raise Stop('member_supplement_image_data_invalid') from None
    return metadata, png_sha


def load_package_manifest(path, *, version=None):
    reason = 'manifest_format_or_table_allowlist_invalid'
    m = load_json_object(path, 'package_v2_manifest_invalid' if version == UPDATE_FORMAT else reason)
    if version == UPDATE_FORMAT or (version is None and m.get('format') == UPDATE_FORMAT):
        reason = 'package_v2_manifest_invalid'
        require_shape(m, {'format': lambda value: value == UPDATE_FORMAT,
                          'complete': lambda value: value is True, 'documents': dict}, reason)
        if not m['documents']:
            raise Stop(reason)
        return m

    require_shape(m, {
        'complete': lambda value: value is True, 'tables': dict, 'scopes': [SCOPE_FIELDS],
        'qdrant': {'sha256': leaf_name, 'count': nonnegative_int, 'vectors': VECTOR_CONFIG_FIELDS},
        'source_roots': string_map,
        'files': [{'source': nonempty_text, 'sha256': leaf_name, 'bytes': nonnegative_int,
                   'root': nonempty_text, 'relative': nonempty_text}],
    }, reason)
    optional_shape(m, {'retained_scopes': [SCOPE_FIELDS], 'original_source_path': nonempty_text}, reason)
    tables = m['tables']
    if (m.get('format') not in (FORMAT, MEMBER_FORMAT) or (version is not None and m['format'] != version)
            or tuple(tables) != tuple(sorted(TABLES))
            or any(name.split('_')[0] not in ROOT_NAMES for name in m['source_roots'])):
        raise Stop(reason)
    for info in tables.values():
        require_shape(info, {'count': nonnegative_int, 'sha256': leaf_name, 'pk': [nonempty_text],
                             'columns': [COLUMN_FIELDS], 'defaults': dict}, reason)
        names = {column['name'] for column in info['columns']}
        if not info['pk'] or not set(info['pk']) <= names:
            raise Stop(reason)
    if m['format'] == MEMBER_FORMAT:
        require_shape(m, {'retained_scopes': [SCOPE_FIELDS],
                          'source_baseline': {**PAIR_FIELDS, 'ready': bool, 'document_ir_hash': nonempty_text},
                          'index_contract': INDEX_CONTRACT_FIELDS}, reason)
    if m.get('type_policy') not in (None,TYPE_POLICY):
        raise Stop('package_type_policy_unsupported')
    optional_shape(m, {'acl_policy': dict}, 'package_acl_audit_invalid')
    acl_tables = m.get('acl_policy', {}).get('tables', {})
    require_shape(acl_tables, dict, 'package_acl_audit_invalid')
    for table,info in acl_tables.items():
        require_shape(info, {'path': nonempty_text, 'sha256': leaf_name}, 'package_acl_audit_invalid')
    return m


def required_cell_repair_scopes(scopes, runs, repairs, projections):
    """Derive rollback ancestors from signed versions, independently of retained declarations."""
    from app.services.document_page_text_repair_service import confirmation_hash

    required = set()
    for scope in scopes:
        doc, parse, _ = (scope[key] for key in ('doc_id', 'parse_run_id', 'projection_id'))
        chain, seen = [], set()
        while parse:
            if parse in seen or parse not in runs:
                raise Stop('local_table_cell_repair_ancestry_invalid')
            seen.add(parse)
            run = runs[parse]
            if run.get('source_document_id') != doc:
                raise Stop('local_table_cell_repair_ancestry_invalid')
            repair_id = run.get('structure_repair_id')
            if not repair_id:
                break
            repair = repairs.get(repair_id)
            if not repair or repair.get('source_document_id') != doc:
                raise Stop('local_table_cell_repair_ancestry_invalid')
            payload = decode_json_object(repair['repair_payload_json'], 'member_structure_repair_payload_invalid')
            chain.append((parse, repair, payload))
            parse = repair.get('base_parse_run_id')
        cell_runs = {parse for parse, repair, payload in chain if repair.get('repair_kind') == 'table'
                     and payload.get('schema_version') == 'local-table-repair/v1'
                     and (payload.get('edit') or {}).get('operation') == 'correct_cell_text'}
        if not cell_runs:
            continue
        for parse, repair, payload in chain:
            if parse in cell_runs:
                base = payload['base']
                base_run, projection_id = base['base_parse_run_id'], base['base_projection_id']
                expected_hash, ir_hash = base['base_projection_hash'], base['base_document_ir_hash']
                file_id, source_sha = base['file_id'], base['source_file_sha256']
            elif repair.get('repair_kind') == 'page_text' and repair.get('base_parse_run_id') in cell_runs:
                identity = payload['identity']
                base_run, projection_id = identity['parse_run_id'], identity['projection_id']
                expected_hash, ir_hash = payload.get('base_projection_hash'), identity['ir_hash']
                file_id, source_sha = identity['file_id'], identity['source_sha256']
                if (identity['doc_id'] != doc or confirmation_hash(payload) != payload.get('confirmation_hash')
                        or repair.get('repair_hash') != payload.get('confirmation_hash')):
                    raise Stop('local_table_cell_repair_ancestry_invalid')
            else:
                continue
            run, projection = runs.get(base_run, {}), projections.get(projection_id, {})
            if (not expected_hash or repair.get('base_parse_run_id') != base_run
                    or repair.get('source_file_id') != file_id or repair.get('source_file_sha256') != source_sha
                    or repair.get('base_document_ir_hash') != ir_hash
                    or run.get('source_document_id') != doc or run.get('source_file_id') != file_id
                    or run.get('source_file_sha256') != source_sha or run.get('document_ir_hash') != ir_hash
                    or run.get('parse_status') != 'success' or projection.get('source_document_id') != doc
                    or projection.get('parse_run_id') != base_run or projection.get('projection_hash') != expected_hash
                    or projection.get('status') not in ('active', 'verified', 'superseded')
                    or (not projection.get('activated_at') and projection.get('status') != 'active')):
                raise Stop('local_table_cell_repair_ancestry_invalid')
            required.add((doc, base_run, projection_id))
    return required


def cell_scope_state(projection_row, *, active):
    """Published package roles must never contain an unactivated staging pair."""
    statuses = ('active',) if active else ('superseded', 'verified')
    if (projection_row.get('status') not in statuses or not projection_row.get('activated_at')
            or not projection_row.get('write_token')):
        raise Stop('local_table_cell_rollback_projection_state_invalid')
    return 'active' if active else 'superseded'


def validate_cell_rollback_members(package, manifest, runs, repairs, projections, declared):
    from app.services.document_structure_repair_service import DocumentStructureRepairError
    from app.services.document_table_cell_readback import validate_chunk_rows, validate_point_members, validate_structure_rows
    from app.services.document_ir_repository_service import DOCUMENT_IR_FILE

    scopes = manifest['scopes'] + manifest.get('retained_scopes', [])
    triples = {(row['doc_id'], row['parse_run_id'], row['projection_id']) for row in scopes}
    active_triples = {(row['doc_id'], row['parse_run_id'], row['projection_id']) for row in manifest['scopes']}
    if len(triples) != len(scopes):
        raise Stop('local_table_cell_rollback_scope_duplicate')
    if not required_cell_repair_scopes(scopes, runs, repairs, projections) <= triples:
        raise Stop('local_table_cell_rollback_scope_missing')
    local_rows = list(load_table_rows(package, 'kb_chunks', manifest))
    retrieval_rows = list(load_table_rows(package, 'retrieval_chunks', manifest))
    tables = list(load_table_rows(package, 'document_tables', manifest))
    cells = list(load_table_rows(package, 'document_table_cells', manifest))
    points = list(load_package_points(package))
    for doc, parse, projection_id in triples:
        projection_row = projections.get(projection_id, {})
        run = runs.get(parse, {})
        state = cell_scope_state(projection_row, active=(doc, parse, projection_id) in active_triples)
        if projection_row.get('artifact_path') not in declared or not run:
            raise Stop('local_table_cell_rollback_artifact_missing')
        path = load_ir_artifact_paths(run['artifact_paths_json'])['files'].get(DOCUMENT_IR_FILE)
        if path not in declared:
            raise Stop('local_table_cell_rollback_artifact_missing')
        projection = load_projection_blob(declared[projection_row['artifact_path']])
        ir = load_document_ir_blob(declared[path])
        if (projection['projection_id'] != projection_id or projection['source_document_id'] != doc
                or projection['parse_run_id'] != parse or projection['document_ir_hash'] != ir['ir_hash']
                or ir['ir_hash'] != run['document_ir_hash']
                or projection['projection_hash'] != projection_row['projection_hash']):
            raise Stop('local_table_cell_rollback_artifact_missing')
        try:
            validate_structure_rows(ir, [r for r in tables if r['parse_run_id'] == parse],
                                    [r for r in cells if r['parse_run_id'] == parse])
            validate_chunk_rows(projection, projection_row['write_token'],
                                [r for r in local_rows if (r['doc_id'], r['parse_run_id'], r['projection_id']) == (doc, parse, projection_id)],
                                [r for r in retrieval_rows if (r['doc_id'], r['run_id'], r['projection_id']) == (doc, parse, projection_id)],
                                state=state)
            validate_point_members(projection, [p for p in points if (p['payload'].get('doc_id'), p['payload'].get('run_id'),
                                                                       p['payload'].get('projection_id')) == (doc, parse, projection_id)],
                                   write_token=projection_row['write_token'])
        except DocumentStructureRepairError as exc:
            raise Stop(exc.code) from None


def validate_local_table_dependencies(package, manifest):
    from app.services.document_ir_repository_service import DOCUMENT_IR_FILE
    from app.services.document_distillation_scope import canonical_hash
    from app.services.document_local_table_repair import physical_page_rows

    repairs = {r['repair_id']: r for r in load_table_rows(package, 'document_structure_repairs', manifest)}
    runs = {r['parse_run_id']: r for r in load_table_rows(package, 'document_parse_runs', manifest)}
    if any(run.get('structure_repair_id') and run['structure_repair_id'] not in repairs for run in runs.values()):
        raise Stop('structure_repair_dependency_missing')
    local_bases, cell_repairs = [], []
    for repair in repairs.values():
        payload = decode_json_object(repair['repair_payload_json'], 'member_structure_repair_payload_invalid')
        if repair.get('repair_kind') == 'table' and payload.get('schema_version') == 'local-table-repair/v1':
            validate_repair_payloads(repair)
            local_bases.append(payload['base'])
            if (payload.get('edit') or {}).get('operation') == 'correct_cell_text':
                cell_repairs.append((repair, payload))
    if not local_bases:
        return
    projections = {r['projection_id']: r for r in load_table_rows(package, 'document_retrieval_projections', manifest)}
    declared = {f['source']: package / 'blobs' / f['sha256'] for f in manifest['files']}
    pages = list(load_table_rows(package, 'document_parse_pages', manifest))
    for base in local_bases:
        run = runs.get(base['base_parse_run_id'], {})
        projection = projections.get(base['base_projection_id'], {})
        if (run.get('source_document_id') != base['doc_id'] or run.get('source_file_id') != base['file_id']
                or run.get('source_file_sha256') != base['source_file_sha256'] or run.get('parse_status') != 'success'
                or run.get('document_ir_hash') != base['base_document_ir_hash']
                or run.get('raw_artifact_hash') != base['raw_artifact_hash']
                or run.get('coverage_state_hash') != base['coverage_state_hash']
                or projection.get('source_document_id') != base['doc_id']
                or projection.get('parse_run_id') != base['base_parse_run_id']
                or projection.get('projection_hash') != base['base_projection_hash']):
            raise Stop('local_table_base_dependency_missing_or_changed')
        paths = load_ir_artifact_paths(run['artifact_paths_json'])
        path = paths['files'].get(DOCUMENT_IR_FILE)
        if path not in declared:
            raise Stop('member_ir_missing')
        ir = load_document_ir_blob(declared[path])
        if (ir['parse_run_id'] != base['base_parse_run_id'] or ir['ir_hash'] != base['base_document_ir_hash']
                or canonical_hash(ir) != paths['hashes'].get(DOCUMENT_IR_FILE)):
            raise Stop('member_ir_identity_mismatch')
        receipt = ir.get('page_coverage') or {}
        if canonical_hash(receipt) != base['physical_coverage_hash']:
            raise Stop('local_table_base_page_receipt_changed')
        expected = physical_page_rows(receipt)
        stored = sorted(({key: p.get(key) for key in expected[0]} for p in pages
                         if p['parse_run_id'] == base['base_parse_run_id']), key=lambda p: p['page_no']) if expected else []
        if not expected or expected != stored:
            raise Stop('local_table_base_page_receipt_changed')
    if cell_repairs:
        validate_cell_rollback_members(package, manifest, runs, repairs, projections, declared)
        from app.services import document_table_cell_text_repair as cell_text
        from app.services import document_page_text_repair_service as page_text
        from app.services.document_distillation_ir_service import rebuild_document_ir_derived_fields
        from app.services.document_structure_repair_service import DocumentStructureRepairError

        for repair, payload in cell_repairs:
            base = payload['base']
            original = manifest.get('original_source_path')
            if original not in declared:
                raise Stop('local_table_cell_original_missing')
            path = load_ir_artifact_paths(runs[base['base_parse_run_id']]['artifact_paths_json'])['files'][DOCUMENT_IR_FILE]
            ir = load_document_ir_blob(declared[path])
            targets = [run for run in runs.values() if run.get('structure_repair_id') == repair['repair_id']
                       and run.get('parse_status') == 'success']
            if not targets:
                raise Stop('local_table_cell_target_missing')
            try:
                with page_text._open_pdf(declared[original], base['source_file_sha256']) as pdf:
                    render, png = page_text._render_page(pdf, cell_text.page_number(payload['edit']), base['source_file_sha256'], dpi=cell_text.RENDER_DPI)
                if render != payload['edit']['pages'][0]['render']:
                    raise Stop('local_table_cell_source_render_changed')
                cell_text.validate_portable(payload, png=png)
                derived, _, _ = cell_text.derive(ir, payload, repair['repair_hash'])
                for target in targets:
                    target_path = load_ir_artifact_paths(target['artifact_paths_json'])['files'].get(DOCUMENT_IR_FILE)
                    if target_path not in declared:
                        raise Stop('local_table_cell_target_missing')
                    actual = load_document_ir_blob(declared[target_path])
                    derived['parse_run_id'] = target['parse_run_id']
                    if rebuild_document_ir_derived_fields(derived) != actual:
                        raise Stop('local_table_cell_target_ir_changed')
            except (DocumentStructureRepairError, page_text.PageTextRepairError) as exc:
                raise Stop(exc.code) from None


def validate_package(package, manifest=None):
    m = manifest if manifest is not None else load_package_manifest(package/'manifest.json')
    if m['format'] not in (FORMAT, MEMBER_FORMAT):
        raise Stop('manifest_format_or_table_allowlist_invalid')
    for table,info in m.get('acl_policy', {}).get('tables', {}).items():
        if table not in ACL_FIELDS or info['path']!='acl/'+table+'.jsonl' or _sha256(package/info['path'])!=info['sha256']:
            raise Stop('package_acl_audit_invalid')
    parse_runs, structure_repairs = {}, {}
    for table, info in m['tables'].items():
        path = package / 'tables' / (table + '.jsonl')
        if not path.is_file() or _sha256(path) != info['sha256']:
            raise Stop('table_integrity_failed:' + table)
        for row in load_table_rows(package, table, m):
            if table == 'document_parse_runs':
                parse_runs[row['parse_run_id']] = (
                    row['source_document_id'], row.get('structure_repair_id'), row['document_ir_hash'],
                )
            elif table == 'document_structure_repairs':
                structure_repairs[row['repair_id']] = (
                    row['source_document_id'], row.get('base_parse_run_id'), row.get('base_document_ir_hash'),
                )
    for doc_id, repair_id, _ in parse_runs.values():
        if repair_id:
            repair_doc_id, base_run_id, expected_base_hash = structure_repairs.get(repair_id, (None, None, None))
            if repair_doc_id != doc_id:
                raise Stop('structure_repair_dependency_missing')
            base = parse_runs.get(base_run_id)
            if not base or base[0] != doc_id:
                raise Stop('structure_repair_base_dependency_missing')
            if base[2] != expected_base_hash:
                raise Stop('structure_repair_base_dependency_hash_mismatch')
    if _sha256(package / 'points.jsonl') != m['qdrant']['sha256']:
        raise Stop('points_integrity_failed')
    for f in m['files']:
        p = Path(f['relative'])
        if p.is_absolute() or '..' in p.parts or f['root'] not in ROOT_NAMES:
            raise Stop('unsafe_file_destination')
        blob = package / 'blobs' / f['sha256']
        if not blob.is_file() or blob.stat().st_size != f['bytes'] or _sha256(blob) != f['sha256']:
            raise Stop('file_integrity_failed:' + f['sha256'])
    required_artifact_members(package,m,validate_json=m['format'] == MEMBER_FORMAT)
    if m['format'] == MEMBER_FORMAT:
        validate_local_table_dependencies(package, m)
    scopes={(x['doc_id'],x['parse_run_id'],x['projection_id']) for x in m['scopes'] + m.get('retained_scopes', [])}
    expected={}
    for row in load_table_rows(package, 'retrieval_chunks', m):
        triple=(row['doc_id'],row['run_id'],row['projection_id'])
        chunk_id=row['chunk_id']
        if row['source_scope']!='kb' or row.get('case_id') or triple not in scopes:
            raise Stop('package_retrieval_scope_invalid')
        point_id=int(hashlib.sha1(chunk_id.encode()).hexdigest()[:15],16)
        if point_id in expected:
            raise Stop('package_duplicate_point_identity')
        expected[point_id]=(chunk_id,triple)
    point_count=0
    for point in load_package_points(package):
        payload=point['payload']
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
            for row in load_table_rows(package, table, manifest):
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


def comparable_row(table, row, *, preserving_target=False):
    if table == 'document_parse_runs':
        # Compare the portable row. Live request/job bindings are deliberately
        # nulled by export, while receipts and the target row stay untouched.
        row = {key: value for key, value in row.items()
               if value is not None or key not in OPERATIONAL_NULLS[table]}
    if not preserving_target:
        return row
    if table in UPDATE_GOVERNANCE_TABLES:
        return {}
    mutable = {
        'document_retrieval_projections': {'status', 'activated_at', 'superseded_at', 'updated_at'},
        'retrieval_chunks': {'is_searchable', 'lifecycle_status', 'updated_at'},
        'document_parse_runs': {'graph_status', 'updated_at'},
    }
    return {key: value for key, value in row.items() if key not in mutable.get(table, ())}


def receiving_files(manifest, *, preserving_target):
    if not preserving_target or manifest['format'] != MEMBER_FORMAT:
        return manifest['files']
    original = manifest.get('original_source_path')
    if not original:
        # Early v2 packages identified the original by its unique storage blob.
        candidates = [f['source'] for f in manifest['files']
                      if f['root'] == 'storage' and f['sha256'] == manifest['source_baseline']['file_sha256']]
        if len(candidates) != 1:
            raise Stop('member_original_identity_ambiguous')
        original = candidates[0]
    return [f for f in manifest['files'] if f['source'] != original]


def preflight(package, report=None, *, preserving_target=False, validated_manifest=None):
    started = time.monotonic()
    problems, omissions, skips, duplicates = [], {}, {}, []
    equivalences=[]; conversions={}
    acl={'private_documents':0,'private_documents_missing_target_owner':0}
    try:
        m = validated_manifest if validated_manifest is not None else validate_package(package)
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
                for group in batches(load_table_rows(package, table, m),100):
                    expected = [mapped_row(table,r,m,target_roots,omitted) for r in group]
                    for column,target_type in conversions[table].items():
                        values=[row[column] for row in expected if row[column] is not None]
                        checked=validate_json_batch(conn,table,column,target_type,values) if values else 0
                        next(x for x in equivalences if x['table']==table and x['column']==column)['non_null_checked']+=checked
                    found = actual_rows(conn,table,expected,meta['pk'],conversions[table])
                    for row in expected:
                        key = tuple(row[k] for k in meta['pk'])
                        if key in found:
                            comparison = comparable_row(table, row, preserving_target=preserving_target)
                            if row_conflict(comparison,found[key],conversions[table]):
                                problems.append('primary_key_content_conflict:' + table + ':' + digest(key)[:12])
                            else:
                                skips[table] += 1
                if table == 'files':
                    hashes = [r['file_sha256'] for r in load_table_rows(package, 'files', m)]
                    duplicates = [dict(r) for r in conn.execute('SELECT file_id,file_sha256 FROM files WHERE file_sha256=ANY(%s)',(hashes,))]
            private=[r for r in load_table_rows(package, 'kb_documents', m) if r.get('visibility_scope')=='user']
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
        for group in batches(load_package_points(package)):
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
        for f in receiving_files(m, preserving_target=preserving_target):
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


def verify_artifacts(conn, manifest, *, active=False):
    from app.services import document_ir_repository_service as ir
    from app.services import document_retrieval_projection_repository_service as projections
    from app.services import document_structure_annotation_repository_service as annotations
    from app.services.canonical_ingest_service import _verify_three_way_v3

    for scope in manifest['scopes'] + manifest.get('retained_scopes', []):
        parse_run_id, projection_id, doc_id = (scope[k] for k in ('parse_run_id', 'projection_id', 'doc_id'))
        try:
            loaded = ir.load_document_ir(conn, parse_run_id)
        except AttributeError:
            raise Stop('document_ir_artifact_invalid') from None
        row = conn.execute(
            """SELECT * FROM document_retrieval_projections WHERE projection_id=%s
                 AND parse_run_id=%s AND source_document_id=%s""", (projection_id, parse_run_id, doc_id),
        ).fetchone()
        annotation = conn.execute(
            "SELECT * FROM document_structure_annotations WHERE annotation_id=%s AND status='verified'",
            (row['structure_annotation_id'],),
        ).fetchone() if row else None
        if loaded['source_document_id'] != doc_id or not annotation:
            raise Stop('projection_artifact_scope_mismatch')
        try:
            artifact = projections.load_retrieval_projection(
                dict(row), structure_annotation=annotations.load_structure_annotation(dict(annotation)),
            )
        except AttributeError:
            raise Stop('document_projection_artifact_invalid') from None
        result = _verify_three_way_v3(
            conn, doc_id=doc_id, parse_run_id=parse_run_id, projection=artifact, write_token=row['write_token'],
            require_active_evidence=active and scope in manifest['scopes'],
        )
        if result['chunk_count'] != row['chunk_count'] or result['parent_count'] != row['parent_count']:
            raise Stop('projection_artifact_count_mismatch')


def has_cell_repairs(package, manifest):
    for repair in load_table_rows(package, 'document_structure_repairs', manifest):
        payload = decode_json_object(repair['repair_payload_json'], 'member_structure_repair_payload_invalid')
        if (repair['repair_kind'] == 'table' and payload.get('schema_version') == 'local-table-repair/v1'
                and (payload.get('edit') or {}).get('operation') == 'correct_cell_text'):
            return True
    return False


def verify_cell_package_states(conn, package, manifest):
    """Read the actual published rows after the final pointer switch."""
    from app.services.document_structure_repair_service import DocumentStructureRepairError
    from app.services.document_table_cell_readback import validate_chunk_rows

    if not has_cell_repairs(package, manifest):
        return
    for scope in manifest['scopes'] + manifest['retained_scopes']:
        doc, parse, projection_id = (scope[key] for key in ('doc_id', 'parse_run_id', 'projection_id'))
        row = conn.execute('SELECT * FROM document_retrieval_projections WHERE projection_id=%s AND source_document_id=%s AND parse_run_id=%s',
                           (projection_id, doc, parse)).fetchone() or {}
        state = cell_scope_state(row, active=scope in manifest['scopes'])
        if state == 'active':
            document = conn.execute('SELECT active_parse_run_id,active_retrieval_projection_id,active_projection_hash,is_searchable FROM kb_documents WHERE doc_id=%s', (doc,)).fetchone()
            if (not document or document['active_parse_run_id'] != parse
                    or document['active_retrieval_projection_id'] != projection_id
                    or document['active_projection_hash'] != row['projection_hash'] or document['is_searchable'] is not True):
                raise Stop('local_table_cell_readback_active_pair_changed')
        projection = load_projection_blob(Path(row['artifact_path']))
        local = conn.execute('SELECT * FROM kb_chunks WHERE projection_id=%s', (projection_id,)).fetchall()
        pg = conn.execute('SELECT * FROM retrieval_chunks WHERE projection_id=%s', (projection_id,)).fetchall()
        try:
            validate_chunk_rows(projection, row['write_token'], local, pg, state=state)
        except DocumentStructureRepairError as exc:
            raise Stop(exc.code) from None


def switch_package_pair(conn, destination, expected, *, source_document=None, prepared=None):
    from app.services.canonical_ingest_service import rollback_active_projection_pair

    rollback_active_projection_pair(
        conn, doc_id=destination['doc_id'],
        target_parse_run_id=destination['parse_run_id'],
        target_projection_id=destination['projection_id'],
        expected_current_active_parse_run_id=expected['parse_run_id'],
        expected_current_active_projection_id=expected['projection_id'],
        actor='kb_package', refresh_identity=False, prepared=prepared,
    )
    if source_document:
        fields = sorted(SWITCH_DOCUMENT_FIELDS)
        conn.execute(
            sql.SQL('UPDATE kb_documents SET {} WHERE doc_id=%s').format(
                sql.SQL(',').join(sql.SQL('{}=%s').format(sql.Identifier(field)) for field in fields),
            ), (*[source_document[field] for field in fields], destination['doc_id']),
        )


def write_and_verify_points(package, receipt_path, receipt, *, read_back=False):
    point_log=receipt_path.parent/receipt['points']['path']
    if not point_log.exists():
        point_log.touch()
    for group in batches(load_package_points(package),256):
        request = {'ids':[p['id'] for p in group],'with_payload':True,'with_vector':True}
        old={p['id']:p for p in qdrant('POST',collection_suffix()+'/points',request)}
        new=[]
        for point in group:
            if point['id'] in old:
                if canonical(point)!=canonical(old[point['id']]):
                    raise Stop('point_changed_after_preflight')
            else:
                new.append(point)
        # Record ownership before the request. The server may write the batch
        # even if the client never receives its acknowledgement.
        append_log(point_log,[{'id':p['id'],'hash':digest(p)} for p in new])
        if new:
            endpoint = '/points?wait=true&ordering=strong' if read_back else '/points?wait=true'
            qdrant('PUT',collection_suffix()+endpoint,{'points':new})
        receipt['points']['count']+=len(new)
        if read_back:
            found={p['id']:p for p in qdrant('POST',collection_suffix()+'/points',request)}
            if any(canonical(found.get(p['id'])) != canonical(p) for p in group):
                raise Stop('point_readback_mismatch')
    receipt['points']['sha256']=_sha256(point_log)
    dump(receipt_path,receipt)


def record_written_rows(conn, manifest, receipt_path, receipt):
    for table in TABLES:
        keys = manifest['tables'][table]['pk']
        join = sql.SQL(' AND ').join(
            sql.SQL('t.{}=s.{}').format(sql.Identifier(key), sql.Identifier(key)) for key in keys
        )
        json_cols = [column['name'] for column in schema(conn, table) if column['type'] in ('json', 'jsonb')]
        query = sql.SQL('COPY (SELECT row_to_json(t)::text,{}::text FROM {} t JOIN {} s ON {}) TO STDOUT').format(
            json_null_expression(json_cols), sql.Identifier(table), sql.Identifier('kbpkg_new_'+table), join,
        )
        path = receipt_log_path(receipt_path, table)
        count = 0
        with path.open('x', encoding='ascii') as handle, conn.cursor() as cur, cur.copy(query) as copy:
            for row_json, nulls_json in copy.rows():
                row = json.loads(row_json)
                handle.write(canonical({'pk': [row[key] for key in keys],
                                        'hash': exact_row_hash(row_json, json.loads(nulls_json))})+'\n')
                count += 1
            handle.flush()
            os.fsync(handle.fileno())
        receipt['rows'][table] = {'path': path.name, 'count': count, 'sha256': _sha256(path)}


def _import_package_body(package, receipt_path, *, intent=None):
    started=time.monotonic()
    if receipt_path.exists():
        receipt=load_receipt(receipt_path, member=intent is not None)
        if receipt.get('target_fingerprint')!=target_fingerprint():
            raise Stop('receipt_target_mismatch')
        if receipt.get('complete') and not receipt.get('rolled_back') and receipt.get('manifest_sha256')==_sha256(package/'manifest.json'):
            result=verify_package(package)
            if result['verdict']!='OK':
                raise Stop('repeat_import_conflict_or_missing_data')
            return {'verdict':'OK','idempotent':True,'inserted_rows':0,'inserted_points':0}
        raise Stop('receipt_exists_incomplete_use_rollback')
    preserving_target = bool(intent and intent['action'] == 'update')
    m=validate_package(package)
    check=preflight(package, preserving_target=preserving_target, validated_manifest=m)
    if check['verdict']!='OK':
        return check
    target_roots=roots()
    receiving = receiving_files(m, preserving_target=preserving_target)
    receipt={'format':FORMAT,'manifest_sha256':_sha256(package/'manifest.json'),
             'row_hash_policy':ROW_HASH_POLICY,'target_fingerprint':target_fingerprint(),'roots':target_roots,'rows':{},
             'points':{'path':receipt_log_path(receipt_path,'points').name,'count':0},
             'files':[],'directories':[],'staging_files':[],'complete':False,'db_committed':False}
    if intent:
        receipt['intent'] = intent
    dump(receipt_path,receipt)
    with connection(readonly=False) as conn:
        for f in receiving:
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
        if intent:
            write_and_verify_points(package, receipt_path, receipt, read_back=True)
            for f in receiving:
                target = Path(target_roots[f['root']])/f['relative']
                if not target.is_file() or _sha256(target) != f['sha256']:
                    raise Stop('file_readback_mismatch')
        stage(conn,package,m,target_roots,check['omitted_columns'],check['json_conversions'])
        if not preserving_target:
            for table in TABLES:
                conn.execute(sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(sql.Identifier(table)))
            if intent:
                action, _ = classify_document(conn, intent['source'], None, allow_update=False)
                if action != 'add':
                    raise Stop('target_baseline_changed_during_import')
                check_new_document_acl(conn, package, m)
        # Re-check under table locks. Stage only rows this import owns.
        for table in TABLES:
            meta=m['tables'][table]
            for group in batches(load_table_rows(package, table, m),500):
                expected=[mapped_row(table,r,m,target_roots,check['omitted_columns'][table]) for r in group]
                found=actual_rows(conn,table,expected,meta['pk'],check['json_conversions'][table])
                for row in expected:
                    old=found.get(tuple(row[k] for k in meta['pk']))
                    comparison = comparable_row(table, row, preserving_target=preserving_target)
                    if old is not None and row_conflict(comparison,old,check['json_conversions'][table]):
                        raise Stop('row_changed_after_preflight:'+table)
            join=sql.SQL(' AND ').join(sql.SQL('t.{}=s.{}').format(sql.Identifier(k),sql.Identifier(k)) for k in meta['pk'])
            conn.execute(sql.SQL('CREATE TEMP TABLE {} ON COMMIT DROP AS SELECT s.* FROM {} s WHERE NOT EXISTS (SELECT 1 FROM {} t WHERE {})').format(sql.Identifier('kbpkg_new_'+table),sql.Identifier('kbpkg_'+table),sql.Identifier(table),join))
        if preserving_target:
            # The current target metadata remains authoritative. Source rows
            # under these keys supplied dependencies and the original SHA only.
            for table in UPDATE_GOVERNANCE_TABLES:
                conn.execute(sql.SQL('TRUNCATE {}').format(sql.Identifier('kbpkg_new_'+table)))
            conn.execute("UPDATE kbpkg_new_document_retrieval_projections SET status='verified' WHERE status='active'")
            conn.execute("UPDATE kbpkg_new_retrieval_chunks SET is_searchable=FALSE WHERE projection_id=%s",
                         (intent['source']['projection_id'],))
        for table in TABLES:
            cols=[c['name'] for c in m['tables'][table]['columns'] if not c['generated'] and c['name'] not in check['omitted_columns'][table]]
            expressions=[sql.SQL('NULL') if table=='kb_documents' and c in ('active_parse_run_id','latest_parse_run_id','active_retrieval_projection_id','active_projection_hash') else (sql.SQL('s.{}::{}').format(sql.Identifier(c),sql.SQL(check['json_conversions'][table][c])) if c in check['json_conversions'][table] else sql.SQL('s.{}').format(sql.Identifier(c))) for c in cols]
            statement=sql.SQL('INSERT INTO {} ({}) SELECT {} FROM {} s').format(sql.Identifier(table),sql.SQL(',').join(map(sql.Identifier,cols)),sql.SQL(',').join(expressions),sql.Identifier('kbpkg_new_'+table))
            if table=='document_structure_nodes':
                statement+=sql.SQL(' ORDER BY level NULLS FIRST,structure_node_id')
            conn.execute(statement)
        if intent:
            verify_artifacts(conn, m)
        if preserving_target:
            from app.services.canonical_ingest_service import prepare_projection_pair_switch

            verify_artifacts(conn, {'scopes': [intent['old']]})
            source = intent['source']
            prepared = prepare_projection_pair_switch(
                conn, doc_id=source['doc_id'], target_parse_run_id=source['parse_run_id'],
                target_projection_id=source['projection_id'],
            )
            # Hash the actual staged rows before taking the publication locks.
            # The exact active pointer and its predecessor are recorded separately.
            record_written_rows(conn, m, receipt_path, receipt)
            receipt['row_snapshot'] = 'before_activation'
            locking_started = time.monotonic()
            first_lock = None
            for table in ('kb_documents', 'files', 'library_folders', 'documents',
                          'skill_kb_bindings', 'content_managed_assets', *REPAIR_LEDGERS):
                conn.execute(sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(sql.Identifier(table)))
                if first_lock is None:
                    first_lock = time.monotonic()
            conn.execute('SELECT doc_id FROM kb_documents WHERE doc_id=%s FOR UPDATE', (source['doc_id'],))
            receipt['publication_lock_acquisition_seconds'] = round(time.monotonic() - locking_started, 6)
            action, current = classify_document(conn, source, intent['old'], allow_update=True)
            if action != 'update' or current != intent['old']:
                raise Stop('target_baseline_changed_during_import')
            if target_original(conn, current) != intent['target_original']:
                raise Stop('target_original_changed_during_import')
            if digest(target_supplement_snapshot(conn, current)) != intent['target_supplement_sha256']:
                raise Stop('target_effective_supplement_changed_during_import')
            check_repair_ledgers(conn, package, m, source['doc_id'])
            intent['old_document'] = dict(conn.execute(
                sql.SQL('SELECT {} FROM kb_documents WHERE doc_id=%s').format(
                    sql.SQL(',').join(map(sql.Identifier, sorted(ACTIVE_FIELDS))),
                ), (intent['source']['doc_id'],),
            ).fetchone())
            switch_package_pair(
                conn, source, intent['old'], source_document=load_single_row(package, 'kb_documents', m),
                prepared=prepared,
            )
        else:
            conn.execute('UPDATE kb_documents t SET active_parse_run_id=s.active_parse_run_id,latest_parse_run_id=s.latest_parse_run_id,active_retrieval_projection_id=s.active_retrieval_projection_id,active_projection_hash=s.active_projection_hash FROM kbpkg_new_kb_documents s WHERE t.doc_id=s.doc_id')
            record_written_rows(conn, m, receipt_path, receipt)
        if intent:
            verify_cell_package_states(conn, package, m)
            receipt['transaction_id'] = conn.execute('SELECT pg_current_xact_id()::text AS id').fetchone()['id']
        receipt['db_ready']=True
        dump(receipt_path,receipt)
        conn.commit()
        if preserving_target:
            receipt['publication_lock_held_seconds'] = round(time.monotonic() - first_lock, 6)
    receipt['db_committed']=True
    dump(receipt_path,receipt)
    if not intent:
        write_and_verify_points(package, receipt_path, receipt)
    receipt['complete']=True;receipt['elapsed_seconds']=round(time.monotonic()-started,3)
    dump(receipt_path,receipt)
    return {'verdict':'OK','inserted_rows':sum(v['count'] for v in receipt['rows'].values()),'inserted_points':receipt['points']['count'],'new_files':len(receipt['files']),'seconds':receipt['elapsed_seconds'],
            **{key: value for key, value in receipt.items() if key.startswith('publication_lock_')}}


def verify_package(package, report=None, *, preserving_target=False, validated_manifest=None):
    started=time.monotonic()
    m=validated_manifest if validated_manifest is not None else validate_package(package)
    result=preflight(package, preserving_target=preserving_target, validated_manifest=m)
    errors=result.get('reasons',[])[:]
    for table in TABLES:
        if preserving_target and table in UPDATE_GOVERNANCE_TABLES:
            continue
        if result.get('identical_rows',{}).get(table)!=m['tables'][table]['count']:
            errors.append('row_count_or_hash_mismatch:'+table)
    if result.get('identical_points')!=m['qdrant']['count']:
        errors.append('point_count_or_exact_vector_mismatch')
    target_roots=roots()
    receiving = receiving_files(m, preserving_target=preserving_target)
    for f in receiving:
        path=Path(target_roots[f['root']])/f['relative']
        if not path.is_file() or _sha256(path)!=f['sha256']:
            errors.append('target_file_integrity_failed:'+f['relative'])
    answer={'verdict':'STOP' if errors else 'OK','reasons':errors,'row_counts':result.get('identical_rows',{}),
            'points':result.get('identical_points',0),'files':len(receiving), 'source_prefix_residues':0 if not any('prefix_residue' in x for x in errors) else None,
            'all_vectors_compared':True,'seconds':round(time.monotonic()-started,3)}
    if report:
        dump(report,answer)
    return answer


def check_uncommitted_cleanup(conn, intent):
    current = document_baseline(conn, intent['source']['doc_id'])
    untouched = current is None if intent['action'] == 'add' else same_pair(current, intent['old'])
    if not untouched:
        raise Stop('rollback_uncommitted_target_changed')


def check_uncommitted_file_references(conn, pending_files):
    from app.core.storage import FileResolverError, require_local_path

    if not pending_files:
        return
    for row in conn.execute(
        """SELECT storage_backend,storage_key,stored_path FROM files
           WHERE coalesce(storage_backend,'local')='local'
             AND (storage_key IS NOT NULL OR stored_path IS NOT NULL)""",
    ):
        try:
            path = require_local_path(row).resolve()
        except FileResolverError:
            raise Stop('rollback_file_isolation_unproven') from None
        if path in pending_files:
            raise Stop('rollback_uncommitted_file_referenced')
    # These repositories read sibling manifests and files through their generation directory.
    references = conn.execute(
        """SELECT artifact_paths_json AS path, FALSE AS siblings FROM document_parse_runs r
                JOIN kb_documents d ON d.doc_id=r.source_document_id
           UNION ALL SELECT artifact_path, TRUE FROM document_retrieval_projections
           UNION ALL SELECT artifact_path, TRUE FROM document_structure_annotations
           UNION ALL SELECT repair_payload_json, FALSE FROM document_structure_repairs
           UNION ALL SELECT source_span_receipts_json, FALSE FROM document_structure_repairs
           UNION ALL SELECT p.artifact_path, FALSE FROM document_parse_pages p
              JOIN document_parse_runs r USING (parse_run_id) JOIN kb_documents d ON d.doc_id=r.source_document_id
           UNION ALL SELECT p.raw_response_path, FALSE FROM document_parse_pages p
              JOIN document_parse_runs r USING (parse_run_id) JOIN kb_documents d ON d.doc_id=r.source_document_id""",
    )
    for row in references:
        for value in path_references(row['path'], ['/']):
            path = Path(value).resolve()
            directory = path.parent if row['siblings'] else path
            if path in pending_files or (directory.is_dir() and any(
                candidate.is_relative_to(directory) for candidate in pending_files
            )):
                raise Stop('rollback_uncommitted_file_referenced')


def load_receipt_rows(path, keys):
    reason = 'receipt_row_log_structure_invalid'
    for item in rows(path, reason=reason):
        require_shape(item, {'pk': [(str, int, float, bool)], 'hash': nonempty_text}, reason)
        if len(item['pk']) != len(keys):
            raise Stop(reason)
        yield item


def load_receipt_points(path):
    reason = 'receipt_point_log_structure_invalid'
    for item in rows(path, reason=reason):
        yield require_shape(item, {'id': nonnegative_int, 'hash': nonempty_text}, reason)


def _rollback_body(receipt_path, execute=False, *, uncommitted=False, receipt=None):
    if receipt is None:
        receipt = load_receipt(receipt_path)
    if receipt.get('roots')!=roots() or receipt.get('target_fingerprint')!=target_fingerprint():
        raise Stop('rollback_target_mismatch')
    if receipt.get('rolled_back'):
        return {'verdict':'OK','already_rolled_back':True}
    with connection(readonly=not execute) as conn:
        if execute:
            for table in TABLES:
                conn.execute(sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(sql.Identifier(table)))
        if uncommitted:
            check_uncommitted_cleanup(conn, receipt['intent'])
        for table,meta in receipt['rows'].items():
            path=receipt_path.parent/meta['path']
            if _sha256(path)!=meta['sha256']:
                raise Stop('receipt_log_integrity_failed')
            pk=pk_columns(conn,table)
            json_cols=[c['name'] for c in schema(conn,table) if c['type'] in ('json','jsonb')]
            exact=receipt.get('row_hash_policy')==ROW_HASH_POLICY
            for group in batches(load_receipt_rows(path, pk),500):
                expected=[dict(zip(pk,item['pk'])) for item in group]
                found=actual_rows(conn,table,expected,pk,exact_hashes=exact,target_json_columns=json_cols if exact else ())
                for item in group:
                    row=found.get(tuple(item['pk']))
                    if uncommitted and row is not None:
                        raise Stop('rollback_uncommitted_row_referenced:'+table)
                    if row is not None and (row['__kbpkg_exact_hash'] if exact else digest(row))!=item['hash']:
                        raise Stop('rollback_row_modified:'+table)
        point_log=receipt_path.parent/receipt['points']['path']
        if receipt['points'].get('sha256') and _sha256(point_log)!=receipt['points']['sha256']:
            raise Stop('receipt_point_log_integrity_failed')
        if point_log.exists():
            for group in batches(load_receipt_points(point_log),256):
                found={p['id']:p for p in qdrant('POST',collection_suffix()+'/points',{'ids':[p['id'] for p in group],'with_payload':True,'with_vector':True})}
                for item in group:
                    if item['id'] in found and digest(found[item['id']])!=item['hash']:
                        raise Stop('rollback_point_modified')
                if uncommitted and found:
                    payloads = [p.get('payload') or {} for p in found.values()]
                    if any(p.get('source_scope') != 'kb' or not p.get('chunk_id') or not p.get('projection_id')
                           for p in payloads):
                        raise Stop('rollback_point_isolation_unproven')
                    if conn.execute(
                        """SELECT 1 FROM retrieval_chunks WHERE chunk_id=ANY(%s)
                           UNION ALL SELECT 1 FROM document_retrieval_projections WHERE projection_id=ANY(%s)
                           LIMIT 1""",
                        ([p['chunk_id'] for p in payloads], [p['projection_id'] for p in payloads]),
                    ).fetchone():
                        raise Stop('rollback_uncommitted_point_referenced')
        pending_files = set()
        for item in receipt['files']:
            path=Path(item['path'])
            if path.exists():
                stat=path.stat()
                if item.get('device')!=stat.st_dev or item.get('inode')!=stat.st_ino:
                    continue
                if _sha256(path)!=item['sha256']:
                    raise Stop('rollback_file_modified')
                pending_files.add(path.resolve())
        if uncommitted:
            for item in receipt.get('staging_files', []):
                path = Path(item['path'])
                if path.exists():
                    stat = path.stat()
                    if (stat.st_dev, stat.st_ino) == (item['device'], item['inode']):
                        pending_files.add(path.resolve())
            check_uncommitted_file_references(conn, pending_files)
        if not execute:
            return {'verdict':'OK','dry_run':True,'rows':sum(x['count'] for x in receipt['rows'].values()),'points':receipt['points']['count'],'files':len(receipt['files'])}
        if uncommitted:
            # Keep the table locks through external cleanup.
            return remove_receipt_artifacts(receipt_path, receipt, point_log)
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
                for item in load_receipt_rows(receipt_path.parent/meta['path'], pk):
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
    return remove_receipt_artifacts(receipt_path, receipt, point_log)


def remove_receipt_artifacts(receipt_path, receipt, point_log):
    if point_log.exists():
        for group in batches(load_receipt_points(point_log),256):
            endpoint = '/points/delete?wait=true&ordering=strong' if receipt.get('intent') else '/points/delete?wait=true'
            qdrant('POST',collection_suffix()+endpoint,{'points':[x['id'] for x in group]})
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


def capture_baseline(doc_ids, output):
    with connection() as conn:
        entries = {doc_id: document_baseline(conn, doc_id) for doc_id in sorted(set(doc_ids))}
    dump(output, {'format': BASELINE_FORMAT, 'documents': entries})
    return {'verdict': 'OK', 'documents': len(entries)}


def load_target_baseline(path):
    reason = 'target_baseline_format_invalid'
    baseline = load_json_object(path, reason)
    require_shape(baseline, {'format': lambda value: value == BASELINE_FORMAT, 'documents': dict}, reason)
    for doc_id, document in baseline['documents'].items():
        load_baseline_document(document, doc_id, reason)
    return baseline


def load_baseline_document(document, doc_id, reason):
    nullable_text = (str, type(None))
    require_shape(document, {
        'doc_id': nonempty_text, 'source_file_id': nullable_text, 'file_sha256': nullable_text,
        'parse_run_id': nullable_text, 'projection_id': nullable_text, 'projection_hash': nullable_text,
        'document_ir_hash': nullable_text, 'repairs_sha256': nonempty_text,
        'governance_sha256': nonempty_text, 'ready': bool,
    }, reason)
    if document['doc_id'] != doc_id:
        raise Stop(reason)


def export_v2(package, doc_ids, source_commit_file, acl, baseline_path):
    if package.exists():
        raise Stop('package_already_exists')
    expected = load_target_baseline(baseline_path)['documents'] if baseline_path else {}
    if doc_ids is None:
        with connection() as conn:
            doc_ids = [row['doc_id'] for row in select_active_kb_documents(conn)]
    if not doc_ids:
        raise Stop('active_document_selection_incomplete')
    (package/'documents').mkdir(parents=True)
    entries = {}
    for doc_id in sorted(set(doc_ids)):
        member = package/'documents'/digest(doc_id)
        export_package(member, [doc_id], source_commit_file, acl, v2_member=True)
        manifest = load_package_manifest(member/'manifest.json', version=MEMBER_FORMAT)
        entries[doc_id] = {
            'manifest_sha256': _sha256(member/'manifest.json'),
            'expected_target': expected.get(doc_id),
            'source_sha256': manifest['source_baseline']['file_sha256'],
        }
    dump(package/'manifest.json', {'format': UPDATE_FORMAT, 'complete': True, 'documents': entries})
    return {'verdict': 'OK', 'documents': len(entries), 'manifest_sha256': _sha256(package/'manifest.json')}


def load_member_manifest_entry(entry, doc_id):
    reason = 'member_manifest_entry_invalid'
    require_shape(entry, {'source_sha256': nonempty_text, 'manifest_sha256': leaf_name,
                          'expected_target': (dict, type(None))}, reason)
    if entry['expected_target'] is not None:
        load_baseline_document(entry['expected_target'], doc_id, reason)
    return entry


def v2_members(package, manifest=None):
    outer = manifest if manifest is not None else load_package_manifest(package/'manifest.json', version=UPDATE_FORMAT)
    documents = outer['documents']
    counts, sources, headers, titles, families = {}, {}, {}, {}, {}
    for doc_id, entry in documents.items():
        try:
            sha = load_member_manifest_entry(entry, doc_id)['source_sha256']
        except Stop:
            continue
        sources[doc_id] = sha
        counts[sha] = counts.get(sha, 0) + 1
        member = package/'documents'/digest(doc_id)
        try:
            manifest_path = member/'manifest.json'
            if _sha256(manifest_path) != entry['manifest_sha256']:
                continue
            table = member/'tables/kb_documents.jsonl'
            manifest = load_package_manifest(manifest_path, version=MEMBER_FORMAT)
            if _sha256(table) != manifest['tables']['kb_documents']['sha256']:
                continue
            document = load_single_row(member, 'kb_documents', manifest)
            if document['doc_id'] != doc_id:
                continue
            title = (document['doc_type'], normalized_title(document['doc_title']))
            family = document.get('document_family_key')
        except (Stop, OSError):
            # The member boundary will report the invalid member.
            continue
        headers[doc_id] = (title, family)
        titles[title] = titles.get(title, 0) + 1
        if family:
            families[family] = families.get(family, 0) + 1
    for doc_id, entry in documents.items():
        member = package/'documents'/digest(doc_id)
        title, family = headers.get(doc_id, (None, None))
        name_conflict = titles.get(title, 0) > 1 or families.get(family, 0) > 1
        yield doc_id, entry, member, counts.get(sources.get(doc_id), 0) > 1, name_conflict


def check_member(member, doc_id, entry, duplicate, name_conflict, *, allow_update, verify=False):
    source_sha = load_member_manifest_entry(entry, doc_id)['source_sha256']
    if duplicate:
        raise Stop('same_source_sha_multiple_documents_in_package')
    if _sha256(member/'manifest.json') != entry['manifest_sha256']:
        raise Stop('member_manifest_integrity_failed')
    manifest = validate_package(member)
    if (manifest['format'] != MEMBER_FORMAT or len(manifest['scopes']) != 1
            or manifest['scopes'][0]['doc_id'] != doc_id
            or any(scope['doc_id'] != doc_id for scope in manifest['retained_scopes'])):
        raise Stop('member_document_scope_invalid')
    source_roots = manifest['source_roots']
    source = dict(manifest['source_baseline'])
    document = load_single_row(member, 'kb_documents', manifest)
    file = load_single_row(member, 'files', manifest)
    if (source['file_sha256'] != source_sha or file['file_sha256'] != source_sha
            or not source['ready'] or source['source_file_id'] != file['file_id']
            or source['source_file_id'] != document['source_file_id']
            or any(source[key] != manifest['scopes'][0][key] for key in SCOPE_FIELDS)
            or document['doc_id'] != doc_id or document['active_projection_hash'] != source['projection_hash']):
        raise Stop('member_source_identity_invalid')
    original = manifest.get('original_source_path')
    if original and not any(f['source'] == original and f['sha256'] == source['file_sha256']
                            for f in manifest['files']):
        raise Stop('member_original_identity_invalid')
    source.update({key: document[key] for key in ('doc_title', 'doc_type', 'document_family_key')})
    if (manifest['index_contract'] != index_contract(qdrant('GET', collection_suffix()))
            or manifest['index_contract']['dense_vectors'] != manifest['qdrant']['vectors']):
        raise Stop('target_index_contract_mismatch')
    check_projection_contract(member, manifest)
    incoming = check_member_supplements(member, manifest)
    intent = {'source': source}
    with connection() as conn:
        action, current = classify_document(conn, source, entry['expected_target'], allow_update=allow_update)
        if action == 'add':
            if name_conflict:
                raise Stop('same_name_or_family_multiple_documents_in_package')
            check_new_document_acl(conn, member, manifest)
        else:
            intent['target_original'] = target_original(conn, current)
            effective = target_supplement_snapshot(conn, current)
            if incoming:
                target_roots = roots()
                incoming = rewrite_path_prefixes(incoming, {
                    prefix: target_roots[name.split('_')[0]] for name, prefix in source_roots.items()
                })
            check_supplement_preservation(effective, incoming)
            intent['target_supplement_sha256'] = digest(effective)
            check_repair_ledgers(conn, member, manifest, doc_id)
        if verify and action == 'already_active':
            verify_artifacts(conn, manifest, active=True)
        if action == 'already_active':
            verify_cell_package_states(conn, member, manifest)
    if verify and action != 'already_active':
        raise Stop('packaged_projection_not_active')
    if action == 'already_active':
        check = verify_package(member, preserving_target=True, validated_manifest=manifest)
    else:
        check = preflight(member, preserving_target=action == 'update', validated_manifest=manifest)
    if check['verdict'] != 'OK':
        raise Stop(*check['reasons'])
    return {**intent, 'action': action, 'old': current}


@contextlib.contextmanager
def member_errors():
    from app.services.canonical_ingest_service import CanonicalIngestError
    from app.services.document_ir_repository_service import DocumentIrRepositoryError
    from app.services.document_retrieval_projection_repository_service import RetrievalProjectionRepositoryError
    from app.services.document_retrieval_projection_service import ProjectionV3Error
    from app.services.document_structure_annotation_repository_service import StructureAnnotationRepositoryError
    from app.services.text_supplement_contract import SupplementError

    try:
        yield
    except (CanonicalIngestError, SupplementError) as exc:
        raise Stop(exc.code) from None
    except DocumentIrRepositoryError:
        raise Stop('document_ir_artifact_invalid') from None
    except (RetrievalProjectionRepositoryError, ProjectionV3Error, StructureAnnotationRepositoryError):
        raise Stop('document_projection_artifact_invalid') from None
    except (ValueError, KeyError, TypeError, RuntimeError, OSError,
            psycopg.DataError, psycopg.IntegrityError) as exc:
        if isinstance(exc, Stop):
            raise
        raise Stop('member_operation_failed:' + type(exc).__name__) from None


def member_stop(exc):
    # Some v1 preflight reasons include a path. Keep the stable code in v2 receipts.
    path_codes = {'target_root_not_writable', 'target_file_content_conflict', 'target_file_integrity_failed'}
    reasons = []
    for reason in exc.args:
        code = reason.partition(':')[0]
        reasons.append(code if code in path_codes else reason)
    return {'verdict': 'STOP', 'reasons': reasons}


def check_v2(package, report, *, allow_update=False, verify=False, manifest=None):
    documents = {}
    for doc_id, entry, member, duplicate, name_conflict in v2_members(package, manifest):
        try:
            with member_errors():
                intent = check_member(member, doc_id, entry, duplicate, name_conflict,
                                      allow_update=allow_update, verify=verify)
            documents[doc_id] = {'action': intent['action'], 'verdict': 'OK'}
        except Stop as exc:
            documents[doc_id] = member_stop(exc)
    answer = v2_result(documents)
    if report:
        dump(report, answer)
    return answer


def v2_result(documents):
    return {'verdict': 'STOP' if any(row['verdict'] != 'OK' for row in documents.values()) else 'OK',
            'documents': documents, 'ocr_calls': 0, 'full_reembedding_calls': 0}


def same_pair(current, intended):
    return current is not None and intended is not None and all(
        current[key] == intended[key] for key in (
            'source_file_id', 'file_sha256', 'parse_run_id', 'projection_id', 'projection_hash',
        )
    )


def member_commit_status(conn, receipt):
    if receipt.get('db_committed'):
        return True
    if not receipt.get('db_ready'):
        return False
    if not receipt.get('transaction_id'):
        return None  # An early v2 receipt can predate the durable transaction ID.
    status = conn.execute(
        'SELECT pg_xact_status(%s::xid8) AS status', (receipt['transaction_id'],),
    ).fetchone()['status']
    if status not in ('committed', 'aborted'):
        raise Stop('receipt_transaction_outcome_unproven')
    return status == 'committed'


SCOPE_FIELDS = {key: nonempty_text for key in ('doc_id', 'parse_run_id', 'projection_id')}
PAIR_FIELDS = {**SCOPE_FIELDS, **{key: nonempty_text for key in ('source_file_id', 'file_sha256', 'projection_hash')}}
LOG_FIELDS = {'path': leaf_name, 'count': nonnegative_int}
FILE_ID_FIELDS = {'device': nonnegative_int, 'inode': nonnegative_int}


def load_receipt(path, *, member=False, parent=False, standalone=False):
    reason = ('member_receipt_structure_invalid' if member else
              'package_receipt_structure_invalid' if parent else 'receipt_structure_invalid')
    receipt = load_json_object(path, reason)
    if standalone and 'intent' in receipt:
        raise Stop('member_receipt_requires_parent_rollback')
    if parent or receipt.get('format') == UPDATE_FORMAT:
        if member or receipt.get('format') != UPDATE_FORMAT:
            raise Stop(reason)
        return require_shape(receipt, {'target_fingerprint': nonempty_text, 'manifest_sha256': nonempty_text,
                                       'allow_update': bool, 'documents': dict}, 'package_receipt_structure_invalid')

    require_shape(receipt, {
        'format': lambda value: value == FORMAT, 'target_fingerprint': nonempty_text, 'manifest_sha256': nonempty_text,
        'roots': string_map, 'rows': dict, 'points': LOG_FIELDS, 'files': [{'path': nonempty_text, 'sha256': nonempty_text}],
        'directories': [nonempty_text],
    }, reason)
    optional_shape(receipt, {
        **{key: bool for key in ('db_committed', 'db_ready', 'complete', 'rolled_back', 'rollback_started')},
        'transaction_id': nonempty_text, 'row_hash_policy': nonempty_text,
        'staging_files': [{'path': nonempty_text, **FILE_ID_FIELDS}],
    }, reason)
    optional_shape(receipt['points'], {'sha256': nonempty_text}, reason)
    for row in receipt['files']:
        optional_shape(row, FILE_ID_FIELDS, reason)
    for table, meta in receipt['rows'].items():
        if table not in TABLES:
            raise Stop(reason)
        require_shape(meta, {**LOG_FIELDS, 'sha256': nonempty_text}, reason)
    if member or 'intent' in receipt:
        intent = require_shape(receipt.get('intent'), {'source': PAIR_FIELDS, 'action': str, 'old': (dict, type(None))}, reason)
        if intent['action'] == 'update':
            require_shape(intent['old'], PAIR_FIELDS, reason)
            if receipt.get('db_ready') or receipt.get('db_committed'):
                require_shape(intent.get('old_document'), {
                    key: (str, int, bool, type(None)) for key in SWITCH_DOCUMENT_FIELDS
                }, reason)
            else:
                optional_shape(intent, {'old_document': dict}, reason)
        elif intent['action'] != 'add' or intent['old'] is not None:
            raise Stop(reason)
    return receipt


def load_member_receipt(child, doc_id=None):
    receipt = load_receipt(child, member=True)
    if doc_id is not None and receipt['intent']['source']['doc_id'] != doc_id:
        raise Stop('member_receipt_structure_invalid')
    return receipt


def load_receipt_member(state, *, for_import=False):
    reason = 'member_receipt_structure_invalid'
    require_shape(state, {'attempt': nonnegative_int} if for_import else {}, reason)
    optional_shape(state, {'child': leaf_name, 'verdict': str, 'action': str, 'reasons': [str]}, reason)
    return state


def rollback_v2_member(child, *, execute, doc_id=None, receipt=None):
    if receipt is None:
        receipt = load_member_receipt(child, doc_id)
    intent = receipt['intent']
    if receipt['target_fingerprint'] != target_fingerprint() or receipt['roots'] != roots():
        raise Stop('rollback_target_mismatch')
    if receipt.get('rolled_back'):
        return {'verdict': 'OK', 'already_rolled_back': True}
    with connection(readonly=not execute) as conn:
        doc_id = intent['source']['doc_id']
        committed = member_commit_status(conn, receipt)
        if committed is False:
            return _rollback_body(child, execute, uncommitted=True, receipt=receipt)
        if intent['action'] == 'add':
            if committed is None:
                return _rollback_body(child, execute, uncommitted=True, receipt=receipt)
            return _rollback_body(child, execute, receipt=receipt)
        if execute:
            conn.execute('SELECT doc_id FROM kb_documents WHERE doc_id=%s FOR UPDATE', (doc_id,))
        current = document_baseline(conn, doc_id)
        if same_pair(current, intent['source']):
            if committed is None:
                raise Stop('receipt_transaction_outcome_unproven')
            if not current['ready']:
                raise Stop('rollback_target_busy_or_unavailable')
            if not execute:
                verify_artifacts(conn, {'scopes': [intent['old']]})
                return {'verdict': 'OK', 'dry_run': True, 'action': 'restore_old_projection'}
            receipt['rollback_started'] = True
            dump(child, receipt)
            switch_package_pair(conn, intent['old'], intent['source'], source_document=intent['old_document'])
            conn.commit()
        elif same_pair(current, intent['old']) and committed is None and not receipt.get('rollback_started'):
            # The DB transaction had a durable write plan but never committed.
            conn.rollback()
            return _rollback_body(child, execute, uncommitted=True, receipt=receipt)
        elif not (same_pair(current, intent['old']) and receipt.get('rollback_started')):
            raise Stop('rollback_current_projection_changed')
    if execute:
        receipt['rolled_back'] = True
        dump(child, receipt)
    return {'verdict': 'OK', 'rolled_back': execute, 'dry_run': not execute}


def import_v2(package, receipt_path, *, allow_update, manifest=None):
    fingerprint = _sha256(package/'manifest.json')
    target = target_fingerprint()
    receipt = (load_receipt(receipt_path, parent=True) if receipt_path.exists() else
               {'format': UPDATE_FORMAT, 'manifest_sha256': fingerprint, 'target_fingerprint': target,
                'allow_update': allow_update, 'documents': {}})
    if (receipt.get('format') != UPDATE_FORMAT or receipt['manifest_sha256'] != fingerprint
            or receipt['target_fingerprint'] != target or receipt['allow_update'] != allow_update):
        raise Stop('receipt_target_package_or_mode_mismatch')
    dump(receipt_path, receipt)
    results = {}
    for doc_id, entry, member, duplicate, name_conflict in v2_members(package, manifest):
        state = receipt['documents'].setdefault(doc_id, {'attempt': 0})
        try:
            load_receipt_member(state, for_import=True)
        except Stop as exc:
            results[doc_id] = member_stop(exc)
            continue
        results[doc_id] = state
        try:
            with member_errors():
                if state.get('child'):
                    child = receipt_path.with_name(state['child'])
                    if child.exists():
                        prior = load_member_receipt(child, doc_id)
                        if not prior.get('rolled_back'):
                            with connection() as conn:
                                current = document_baseline(conn, doc_id)
                                committed = member_commit_status(conn, prior)
                            if same_pair(current, prior['intent']['source']):
                                if committed is not True:
                                    raise Stop('unowned_active_projection_during_retry')
                                check_member(member, doc_id, entry, duplicate, name_conflict, allow_update=allow_update, verify=True)
                                prior.update({'complete': True, 'db_committed': True})
                                dump(child, prior)
                                state.update({'verdict': 'OK', 'idempotent': True, 'action': prior['intent']['action'],
                                              'inserted_rows': 0, 'inserted_points': 0, 'new_files': 0})
                                state.pop('seconds', None)
                                continue
                            if committed is True:
                                raise Stop('active_projection_changed_since_import')
                            rollback_v2_member(child, execute=True, receipt=prior)
                        next_attempt = state['attempt'] + 1
                        state.clear()
                        state['attempt'] = next_attempt
                intent = check_member(member, doc_id, entry, duplicate, name_conflict, allow_update=allow_update)
                if intent['action'] == 'already_active':
                    state.update({'verdict': 'OK', 'action': 'already_active', 'idempotent': True,
                                  'inserted_rows': 0, 'inserted_points': 0, 'new_files': 0})
                    continue
                child = receipt_path.with_name(f"{receipt_path.name}.{digest(doc_id)}.{state['attempt']}.json")
                state.update({'child': child.name, 'action': intent['action']})
                dump(receipt_path, receipt)
                result = _import_package_body(member, child, intent=intent)
                if result['verdict'] != 'OK':
                    raise Stop(*result['reasons'])
                state.update(result)
        except Stop as exc:
            state.update(member_stop(exc))
        finally:
            if state.get('verdict') == 'OK':
                state.pop('reasons', None)
            dump(receipt_path, receipt)
    return v2_result(results)


def rollback_v2(receipt_path, *, execute, receipt=None):
    if receipt is None:
        receipt = load_receipt(receipt_path, parent=True)
    if receipt['target_fingerprint'] != target_fingerprint():
        raise Stop('rollback_target_mismatch')
    results = {}
    for doc_id, state in receipt['documents'].items():
        try:
            with member_errors():
                load_receipt_member(state)
                child = receipt_path.with_name(state['child']) if state.get('child') else None
                results[doc_id] = (rollback_v2_member(child, execute=execute, doc_id=doc_id) if child and child.exists()
                                   else {'verdict': 'OK', 'action': 'nothing_written'})
        except Stop as exc:
            results[doc_id] = member_stop(exc)
    return v2_result(results)


def import_package(package,receipt_path, *, allow_update=False):
    with target_operation_lock():
        manifest = load_package_manifest(package/'manifest.json')
        version = manifest['format']
        if version == UPDATE_FORMAT:
            return import_v2(package, receipt_path, allow_update=allow_update, manifest=manifest)
        if version != FORMAT:
            raise Stop('standalone_package_format_invalid')
        if allow_update:
            raise Stop('update_requires_v2_package')
        return _import_package_body(package,receipt_path)


def rollback(receipt_path,execute=False):
    receipt = load_receipt(receipt_path, standalone=True)
    v2 = receipt.get('format') == UPDATE_FORMAT
    with target_operation_lock() if execute or v2 else contextlib.nullcontext():
        if v2:
            return rollback_v2(receipt_path, execute=execute, receipt=receipt)
        return _rollback_body(receipt_path,execute,receipt=receipt)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    for command in ('baseline','export','preflight','import','verify','rollback'):
        p=commands.add_parser(command)
        if command not in ('rollback','baseline'):
            p.add_argument('--package',type=Path,required=True)
        if command == 'baseline':
            p.add_argument('--doc-ids',type=Path,required=True)
            p.add_argument('--output',type=Path,required=True)
        if command=='export':
            p.add_argument('--doc-ids',type=Path)
            p.add_argument('--source-commit-file',type=Path)
            p.add_argument('--acl',choices=('keep','system'),default='keep')
            p.add_argument('--format',choices=('v1','v2'),default='v1')
            p.add_argument('--baseline',type=Path)
        if command in ('preflight','import'):
            p.add_argument('--update-existing',action='store_true')
        if command in ('preflight','verify'):
            p.add_argument('--report',type=Path)
        if command in ('import','rollback'):
            p.add_argument('--receipt',type=Path,required=True)
        if command=='rollback':
            p.add_argument('--execute',action='store_true')
    args=parser.parse_args()
    try:
        if args.command in ('baseline','export'):
            ids=None
            if args.doc_ids:
                ids=[x.strip() for x in args.doc_ids.read_text(encoding='ascii').splitlines() if x.strip()]
            if args.command == 'baseline':
                result=capture_baseline(ids,args.output)
            elif args.format == 'v2':
                result=export_v2(args.package,ids,args.source_commit_file,args.acl,args.baseline)
            elif args.baseline:
                raise Stop('baseline_requires_v2_package')
            else:
                result=export_package(args.package,ids,args.source_commit_file,args.acl)
        elif args.command in ('preflight','verify'):
            manifest = load_package_manifest(args.package/'manifest.json')
            version = manifest['format']
            if version == UPDATE_FORMAT:
                result=check_v2(args.package,args.report,allow_update=getattr(args,'update_existing',False),
                                verify=args.command=='verify', manifest=manifest)
            elif version != FORMAT:
                raise Stop('standalone_package_format_invalid')
            elif getattr(args,'update_existing',False):
                raise Stop('update_requires_v2_package')
            elif args.command == 'preflight':
                result=preflight(args.package,args.report)
            else:
                result=verify_package(args.package,args.report)
        elif args.command=='import':
            result=import_package(args.package,args.receipt,allow_update=args.update_existing)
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
