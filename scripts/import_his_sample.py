#!/usr/bin/env python3
"""Development-only loader: allowlisted literal INSERTs into the two source tables.

Private SQL stays outside the repository. Does not call the product API or models.
"""
from __future__ import annotations
import argparse
from pathlib import Path
import re
import sys

TABLES={'mda_medcase_info','mda_medcase_data'}
TOKEN=re.compile(r"\s+|--[^\n]*(?:\n|$)|/\*.*?\*/|E'(?:[^'\\]|\\.|'')*'|'(?:[^']|'')*'|\"[A-Za-z_][A-Za-z_0-9]*\"|[A-Za-z_][A-Za-z_0-9]*|[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|::|[(),.;]",re.S)
TYPES={'text','varchar','uuid','int4','integer','date','timestamptz','timestamp','jsonb','vector'}


def read_sample(path):
    path=Path(path).expanduser().resolve()
    if path.suffix.lower()!='.sql' or not path.is_relative_to(Path.home()/'.yxdp2/his-samples'):
        raise ValueError('PRIVATE_SAMPLE_SQL_REQUIRED')
    value=path.read_text()
    tokens=[]; pos=0
    while pos<len(value):
        match=TOKEN.match(value,pos)
        if not match: raise ValueError('UNSUPPORTED_SQL_TOKEN')
        token=match.group(); pos=match.end()
        if not token.isspace() and not token.startswith(('--','/*')): tokens.append(token)
    return normalize_sample(tokens)


def normalize_sample(tokens):
    """Reject executable expressions, other relations, DDL, COPY and functions."""
    i=0; result=[]
    def take(expected=None):
        nonlocal i
        if i>=len(tokens): raise ValueError('INCOMPLETE_SQL')
        value=tokens[i]; i+=1
        if expected is not None and value.upper()!=expected: raise ValueError('UNSUPPORTED_SQL_GRAMMAR')
        return value
    def name():
        value=take().strip('"')
        if not re.fullmatch('[A-Za-z_][A-Za-z_0-9]*',value): raise ValueError('INVALID_SQL_IDENTIFIER')
        return value
    while i<len(tokens):
        take('INSERT'); take('INTO'); table=name()
        if i<len(tokens) and tokens[i]=='.':
            if table!='public': raise ValueError('UNSUPPORTED_SQL_SCHEMA')
            take('.'); table=name()
        if table not in TABLES: raise ValueError('UNSUPPORTED_SQL_TABLE')
        take('('); columns=[name()]
        while tokens[i]==',': take(','); columns.append(name())
        take(')'); take('VALUES'); rows=[]
        while True:
            take('('); values=[]
            while True:
                literal=take()
                if not (literal.startswith(("'","E'")) or literal.upper() in {'NULL','TRUE','FALSE'} or re.fullmatch(r'[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?',literal)):
                    raise ValueError('SQL_LITERAL_REQUIRED')
                if i<len(tokens) and tokens[i]=='::':
                    take('::'); kind=name().lower()
                    if kind not in TYPES: raise ValueError('UNSUPPORTED_SQL_TYPE')
                    literal+='::'+kind
                values.append(literal)
                if tokens[i]!=',': break
                take(',')
            take(')')
            if len(values)!=len(columns): raise ValueError('SQL_COLUMN_COUNT_MISMATCH')
            rows.append(values)
            if i>=len(tokens) or tokens[i]!=',': break
            take(',')
        take(';'); result.append((table,columns,rows))
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sql-file',required=True)
    parser.add_argument('--target-dsn-file',required=True,help='Private file containing the explicitly chosen local target DSN')
    args=parser.parse_args()
    try:
        inserts=read_sample(args.sql_file)
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import conninfo_to_dict
        dsn=Path(args.target_dsn_file).expanduser().read_text().strip()
        parts=conninfo_to_dict(dsn)
        if parts.get('host') not in {'127.0.0.1','localhost','::1'} or not parts.get('dbname'):
            raise ValueError('LOCAL_EXPLICIT_TARGET_REQUIRED')
        counts={table:0 for table in TABLES}
        with psycopg.connect(dsn) as conn:
            for table,columns,rows in inserts:
                available={r[0] for r in conn.execute('SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=%s',(table,))}
                if not available or set(columns)-available-{'embedding'}:
                    raise ValueError('SOURCE_SCHEMA_MISMATCH')
                chosen=[n for n,c in enumerate(columns) if c in available]
                if not chosen: raise ValueError('SOURCE_SCHEMA_MISMATCH')
                for values in rows:
                    statement=sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(
                        sql.Identifier(table),sql.SQL(',').join(sql.Identifier(columns[n]) for n in chosen),
                        sql.SQL(',').join(sql.SQL(values[n]) for n in chosen))
                    conn.execute(statement); counts[table]+=1
        print('source_rows_loaded='+str(sum(counts.values())))
        return 0
    except Exception:
        # SQL errors may contain the raw row. Never expose them in stdout/logs.
        print('HIS_SAMPLE_LOAD_FAILED',file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
