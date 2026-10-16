"""Delete one owned aggregate using PostgreSQL's actual foreign keys.

No transaction boundary here: callers retain their authorization checks and own
commit/rollback. References owned by another skill never authorize deleting or changing its data.
"""
from __future__ import annotations

from app.core.database import execute, fetch_all, fetch_one


CATALOG_SQL = """
SELECT ns.nspname AS child_schema, child.relname AS child_table,
       pns.nspname AS parent_schema, parent.relname AS parent_table,
       array_agg(ca.attname ORDER BY k.ord) AS child_columns,
       array_agg(pa.attname ORDER BY k.ord) AS parent_columns,
       bool_and(NOT ca.attnotnull) AS nullable,
       array_agg(ca.attname ORDER BY k.ord) FILTER (WHERE NOT ca.attnotnull) AS nullable_columns,
       fk.confmatchtype AS match_type,
       EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid=child.oid
               AND a.attname='skill_id' AND NOT a.attisdropped) AS has_skill_id
FROM pg_constraint fk
JOIN pg_class child ON child.oid=fk.conrelid
JOIN pg_namespace ns ON ns.oid=child.relnamespace
JOIN pg_class parent ON parent.oid=fk.confrelid
JOIN pg_namespace pns ON pns.oid=parent.relnamespace
CROSS JOIN LATERAL unnest(fk.conkey, fk.confkey) WITH ORDINALITY k(cnum,pnum,ord)
JOIN pg_attribute ca ON ca.attrelid=child.oid AND ca.attnum=k.cnum
JOIN pg_attribute pa ON pa.attrelid=parent.oid AND pa.attnum=k.pnum
WHERE fk.contype='f' AND ns.nspname='public' AND pns.nspname='public'
GROUP BY fk.oid, fk.confmatchtype, ns.nspname, child.relname, child.oid, pns.nspname, parent.relname
ORDER BY ns.nspname, child.relname, fk.oid
"""


def _ident(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def delete_owned_rows(conn, table: str, key: str, value: str, *, skill_id: str | None = None) -> None:
    """Follow composite FKs, deleting children first and breaking nullable cycles.

    For skills, rows explicitly owned by another skill are kept. A cross-owner reference
    is an error, so the caller can roll the operation back.
    Self references (replacement, parent run) are detached instead of traversed.
    """
    edges = fetch_all(conn, CATALOG_SQL, ())

    def qualified(name):
        return '"public".' + _ident(name)

    def visit(name, predicate, params, ancestors=()):
        if not fetch_one(conn, f'SELECT 1 AS present FROM {qualified(name)} AS target WHERE {predicate} LIMIT 1', params):
            return
        for edge in edges:
            if edge['parent_table'] != name:
                continue
            child = edge['child_table']
            # Each level has a unique alias, including in nested EXISTS clauses.
            parent_alias = f'p{len(ancestors)}'
            parent_predicate = predicate.replace('target.', parent_alias + '.')
            matches = ' AND '.join(f'target.{_ident(c)}={parent_alias}.{_ident(p)}'
                for c, p in zip(edge['child_columns'], edge['parent_columns']))
            child_predicate = f'EXISTS (SELECT 1 FROM {qualified(name)} AS {parent_alias} WHERE ({parent_predicate}) AND {matches})'
            child_params = params
            if skill_id is not None and edge['has_skill_id'] and child != name:
                foreign = child_predicate + ' AND target."skill_id" IS NOT NULL AND target."skill_id" <> %s'
                if fetch_one(conn, f'SELECT 1 AS present FROM {qualified(child)} AS target WHERE {foreign} LIMIT 1', (*params, skill_id)):
                    raise ValueError('无法删除：其他能力仍引用这项能力的记录')
                child_predicate += ' AND (target."skill_id" IS NULL OR target."skill_id"=%s)'
                child_params = (*params, skill_id)
            if child == name or child in ancestors:
                # MATCH SIMPLE permits breaking a composite reference by its
                # nullable columns; never null an ownership/primary-key column.
                nullable = edge.get('nullable_columns') or []
                if not nullable and edge['nullable']:
                    nullable = edge['child_columns']
                can_detach = bool(nullable) and (edge.get('match_type', 's') != 'f' or edge['nullable'])
                if not can_detach:
                    if fetch_one(conn, f'SELECT 1 AS present FROM {qualified(child)} AS target WHERE {child_predicate} LIMIT 1', child_params):
                        raise ValueError('无法删除：存在不能解除的循环引用')
                else:
                    nulls = ', '.join(f'{_ident(c)}=NULL' for c in nullable)
                    execute(conn, f'UPDATE {qualified(child)} AS target SET {nulls} WHERE {child_predicate}', child_params)
                continue
            visit(child, child_predicate, child_params, (*ancestors, name))
        execute(conn, f'DELETE FROM {qualified(name)} AS target WHERE {predicate}', params)

    visit(table, f'target.{_ident(key)}=%s', (value,))
