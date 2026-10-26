"""Round 7: the stored body flag, the title walk and the lazy admission tail
never change results, whatever the backfill state."""
import re
import unittest
from unittest.mock import patch

from app.retrieval import pg_fts
from app.services.document_ingest_contract import LEXICAL_ANALYZER_VERSION, analyze_search_text
from tests.unit.test_lexical_index_admission import ScopeScanConnection

TABLE = "lexical_body_flag"


class BodyFlagDdlTests(unittest.TestCase):
    def test_ddl_only_adds_and_indexes_are_online(self):
        ddl, indexes = pg_fts.body_flag_ddl("public.retrieval_chunks", "public")
        self.assertTrue(ddl[0].startswith("ALTER TABLE public.retrieval_chunks ADD COLUMN IF NOT EXISTS"))
        self.assertIn("BOOLEAN", ddl[0])
        self.assertNotIn("DEFAULT", ddl[0])
        self.assertTrue(all(s.startswith("CREATE OR REPLACE") for s in ddl[1:]))
        self.assertTrue(all(s.startswith("CREATE INDEX CONCURRENTLY IF NOT EXISTS") for s in indexes))
        for statement in ddl + indexes:
            self.assertNotRegex(statement, r"\b(DROP|DELETE|TRUNCATE)\b|ALTER COLUMN|SET DATA TYPE")
        # The partial-index predicate is the exact text the scan uses.
        self.assertIn(pg_fts._unproven_sql(), indexes[0])
        self.assertIn(f"'{LEXICAL_ANALYZER_VERSION}'", indexes[0])


class BodyFlagStatesPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.core.database import get_conn
        cls.manager = get_conn()
        try:
            cls.conn = cls.manager.__enter__()
        except Exception as exc:
            raise unittest.SkipTest(f"local PostgreSQL unavailable ({type(exc).__name__})") from None
        try:
            conn = cls.conn
            conn.execute(f"CREATE TEMP TABLE {TABLE} (LIKE retrieval_chunks INCLUDING ALL)")
            conn.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS lexical_body_in_search BOOLEAN")
            v = LEXICAL_ANALYZER_VERSION
            long_title = "长" * 800  # 2400 bytes: outside the title cover index
            rows = [
                # key, doc, run, title, body, search, version
                ("body", "d0", "r", "普通标题", "甲乙丙 中文条目", "甲乙丙 中文条目", v),
                ("enriched", "d1", "r", "普通标题", "甲乙丙", "章节：第一章\n甲乙丙", v),
                ("unindexed", "d2", "r", "普通标题", "甲乙丙", "异文", v),
                ("legacy", "d3", "r", "普通标题", "甲乙丙", "甲乙丙", None),
                ("null_search", "d4", "r", "普通标题", "甲乙丙", None, v),
                ("latin", "d5", "r", "Case Title", "PPI 20mg 甲乙", "PPI 20mg 甲乙", v),
                ("latin_unindexed", "d6", "r", "普通标题", "PPI dosing", "异文", v),
                ("single_only", "d7", "r", "普通标题", "丁", "丁", v),
                ("null_title", "d8", "r", None, "甲乙丙", "甲乙丙", v),
                ("long_title", "d9", "r", long_title, "甲乙丙", "甲乙丙", v),
                ("long_title_2", "d9", "r", long_title + "乙", "无关正文", "无关正文", v),
                ("two_titles", "d10", "r", "甲乙丙手册", "无关正文", "无关正文", v),
                ("two_titles_b", "d10", "r", "其他标题", "甲乙丙", "甲乙丙", v),
                ("stale_run", "d10", "old", "甲乙丙旧版", "甲乙丙", "甲乙丙", v),
            ]
            # A frequent title term (non-selective) with title-only and
            # admission-only rows, plus fallback-only rows.
            for i in range(8):
                rows.append((f"manual_{i}", f"m{i}", "r", f"第{i}号说明书", "丁" if i % 2 else "无关正文",
                             "丁" if i % 2 else "无关正文", v))
            for key, doc, run, title, body, search, version in rows:
                conn.execute(
                    f"INSERT INTO {TABLE} (chunk_id,source_scope,doc_id,run_id,projection_id,doc_title,chunk_text,"
                    "search_text,evidence_text,chunk_tsv,lexical_analyzer_version,is_searchable,lifecycle_status,"
                    "updated_at) VALUES (%s,'kb',%s,%s,'p',%s,%s,%s,%s,to_tsvector('simple',%s),%s,true,'active',"
                    "'2026-10-19')",
                    (key, doc, run, title, body, search, body,
                     analyze_search_text(search or "") if version else "", version))
            conn.execute(f"ANALYZE {TABLE}")
            cls.docs = sorted({row[1] for row in rows})
        except BaseException:
            cls.conn.rollback()
            cls.manager.__exit__(None, None, None)
            raise

    @classmethod
    def tearDownClass(cls):
        cls.conn.rollback()
        cls.manager.__exit__(None, None, None)

    def set_state(self, state):
        flag = "COALESCE(position(chunk_text IN search_text), 0) > 0"
        self.conn.execute(f"UPDATE {TABLE} SET lexical_body_in_search = NULL")
        if state == "half":
            self.conn.execute(f"UPDATE {TABLE} SET lexical_body_in_search = {flag} "
                              "WHERE chunk_id IN (SELECT chunk_id FROM lexical_body_flag ORDER BY chunk_id "
                              "LIMIT (SELECT count(*) / 2 FROM lexical_body_flag))")
        elif state == "filled":
            self.conn.execute(f"UPDATE {TABLE} SET lexical_body_in_search = {flag}")

    def run_all(self, table=TABLE):
        out = {}
        shapes = [("kb", {"doc_projection_triples": [(d, "r", "p") for d in self.docs]}),
                  ("kb", {"doc_run_pairs": [(d, "r") for d in self.docs]}),
                  ("kb", {"doc_ids": self.docs})]
        queries = ["甲乙丙", "中文条目", "ppi 20mg", "dosing", "说明书 丁", "丁", "甲乙丙 说明书", "长", "其他标题 甲乙"]
        with patch.object(pg_fts, "_table_name", return_value=table), \
             patch.object(pg_fts, "pg_available", return_value=True):
            for source, shape in shapes:
                for query in queries:
                    for facets in (False, True):
                        for limit in (3, 40):
                            kwargs = dict(source_scope=source, require_searchable=True, prioritize_query_terms=True,
                                          query_facet_ranking=facets, query_title_context=True, limit=limit, **shape)
                            key = (next(iter(shape)), query, facets, limit)
                            out[key] = pg_fts.search_retrieval_chunks_fts(query, conn=self.conn, **kwargs)
                            reference = pg_fts.search_retrieval_chunks_fts(
                                query, conn=ScopeScanConnection(self.conn, kwargs), **kwargs)
                            self.assertTrue(out[key] == reference, f"{key[0]} differs from scope-scan reference")
        return out

    def test_unfilled_half_and_filled_states_return_identical_results(self):
        results = {}
        for state in ("unfilled", "half", "filled"):
            with self.subTest(state=state):
                self.set_state(state)
                results[state] = self.run_all()
        self.assertTrue(results["unfilled"] == results["half"] == results["filled"], "backfill state changed results")
        # The corpus exercises the paths that changed.
        hits = {r["chunk_id"] for r in results["filled"][("doc_projection_triples", "甲乙丙", False, 40)]}
        self.assertTrue({"unindexed", "legacy", "null_title", "long_title", "enriched"} <= hits)
        manual = {r["chunk_id"] for r in results["filled"][("doc_projection_triples", "说明书 丁", False, 40)]}
        # manual_1: frequent-title hit admitted by the tsquery (admission_title_ids);
        # single_only: no term hit, admission tail; manual_0: title hit only.
        self.assertTrue({"manual_1", "single_only"} <= manual)
        self.assertNotIn("manual_0", manual)

    def test_missing_column_falls_back_then_uses_it_once_added(self):
        """Code deployed before the DDL: no column means "never computed"."""
        nocol = "lexical_body_flag_nocol"
        self.set_state("filled")
        expected = self.run_all()
        conn = self.conn
        conn.execute("SAVEPOINT body_flag_missing_column")
        try:
            conn.execute(f"CREATE TEMP TABLE {nocol} (LIKE {TABLE} INCLUDING ALL)")
            conn.execute(f"INSERT INTO {nocol} SELECT * FROM {TABLE}")
            conn.execute(f"ALTER TABLE {nocol} DROP COLUMN lexical_body_in_search")
            conn.execute(f"ANALYZE {nocol}")
            self.assertEqual(pg_fts._body_flag_schema(conn, nocol), (False, False))
            self.assertTrue(self.run_all(nocol) == expected, "missing column changed results")
            # Same process, column added (still uncommitted here, so nothing
            # is cached and the next search sees it), NULL and then filled.
            conn.execute(f"ALTER TABLE {nocol} ADD COLUMN lexical_body_in_search BOOLEAN")
            self.assertEqual(pg_fts._body_flag_schema(conn, nocol)[0], True)
            self.assertTrue(self.run_all(nocol) == expected, "results changed after the column appeared")
            conn.execute(f"UPDATE {nocol} SET lexical_body_in_search = "
                         "COALESCE(position(chunk_text IN search_text), 0) > 0")
            self.assertTrue(self.run_all(nocol) == expected, "results changed once the column was used")
            self.assertFalse(any(key[-1] == nocol for key in pg_fts._body_flag_state),
                             "a state read inside a writing transaction was cached")
        finally:
            conn.execute("ROLLBACK TO SAVEPOINT body_flag_missing_column")
            conn.execute("RELEASE SAVEPOINT body_flag_missing_column")

    def test_sql_without_the_column_never_names_it(self):
        from tests.unit.test_lexical_index_admission import capture_search
        with patch.object(pg_fts, "_body_flag_schema", return_value=(False, False)):
            for query in ("中文条目", "中文 abc"):
                sql = capture_search(query, source_scope="kb", doc_ids=["d"]).sql
                self.assertNotIn("lexical_body_in_search", sql)
                self.assertNotIn("source_scope || ''", sql)
        with patch.object(pg_fts, "_body_flag_schema", return_value=(True, True)):
            sql = capture_search("中文条目", source_scope="kb", doc_ids=["d"]).sql
            self.assertIn("lexical_body_in_search", sql)
            self.assertIn("source_scope || ''", sql)

    def test_split_title_read_matches_the_original_distinct_titles(self):
        class Grab:
            def cursor(s): return s
            def __enter__(s): return s
            def __exit__(s, *a): pass
            def execute(s, sql, params): s.sql, s.params = sql, params
            def fetchall(s): return []
        triples = [(d, "r", "p") for d in self.docs]
        base = ("source_scope = 'kb' AND retrieval_tier IS DISTINCT FROM 'semantic_search_unit' "
                "AND lifecycle_status = 'active' AND is_searchable = TRUE")
        for shape, where, values in [
            ({"doc_projection_triples": triples},
             "(doc_id, run_id, projection_id) IN (SELECT * FROM unnest(%s::text[], %s::text[], %s::text[]))",
             [list(x) for x in zip(*triples)]),
            ({"doc_ids": self.docs}, "doc_id = ANY(%s)", [self.docs]),
            ({"doc_run_pairs": [(d, "old") for d in self.docs]},
             "(doc_id, run_id) IN (SELECT * FROM unnest(%s::text[], %s::text[]))",
             [self.docs, ["old"] * len(self.docs)]),
        ]:
            with self.subTest(shape=next(iter(shape))):
                g = Grab()
                with patch.object(pg_fts, "_table_name", return_value=TABLE), \
                     patch.object(pg_fts, "pg_available", return_value=True):
                    pg_fts.search_retrieval_chunks_fts("甲乙丙", source_scope="kb", conn=g,
                                                       require_searchable=True, **shape)
                head = g.sql[:g.sql.index("), frequencies AS MATERIALIZED")]
                walk = self.conn.execute(head + ") SELECT doc_id, title_lower FROM scope_titles",
                                         list(g.params)[:head.count("%s")]).fetchall()
                original = self.conn.execute(
                    f"SELECT DISTINCT doc_id, lower(COALESCE(doc_title, '')) AS title_lower FROM {TABLE} "
                    f"WHERE {where} AND {base}", values).fetchall()
                as_set = lambda rows: {(r["doc_id"], r["title_lower"]) for r in rows}
                self.assertEqual(len(walk), len(as_set(walk)))
                self.assertTrue(as_set(walk) == as_set(original), "split title read differs from distinct titles")
                if "doc_projection_triples" in shape:
                    self.assertTrue(len(original) > len(self.docs))  # multi-title, NULL and long titles

    def test_no_write_fails_on_the_new_indexes_and_results_hold(self):
        """Rows near and far beyond the btree entry limit: indexes build,
        an old-style upsert succeeds, and the title read stays complete."""
        import random
        rng = random.Random(7)
        han = lambda n: "".join(chr(rng.randint(0x4E00, 0x9FFF)) for _ in range(n))
        conn = self.conn
        sized = "lexical_body_flag_sized"
        conn.execute("SAVEPOINT body_flag_sized")
        try:
            # Only the round-7 indexes (plus the key), independent of whatever
            # indexes the database under test carries.
            conn.execute(f"CREATE TEMP TABLE {sized} (LIKE {TABLE} INCLUDING DEFAULTS)")
            conn.execute(f"ALTER TABLE {sized} ADD PRIMARY KEY (chunk_id)")
            conn.execute(f"INSERT INTO {sized} SELECT * FROM {TABLE}")
            _, indexes = pg_fts.body_flag_ddl(sized, "pg_temp")
            for statement in indexes:  # inside a transaction: plain build
                conn.execute(statement.replace("CONCURRENTLY ", ""))
            v = LEXICAL_ANALYZER_VERSION
            rows = [("near_limit", "dn", han(600), "x" * 100),       # ~1900 bytes in the entry
                    ("over_limit", "do", han(800), han(500)),        # ~3900 bytes, overflow branch
                    ("title_limit", "dt", han(900), "x")]            # long title alone
            for key, doc, title, identity in rows:
                conn.execute(
                    f"INSERT INTO {sized} (chunk_id,source_scope,doc_id,run_id,projection_id,doc_title,chunk_text,"
                    "search_text,evidence_text,chunk_tsv,lexical_analyzer_version,is_searchable,lifecycle_status,"
                    "lifecycle_identity,updated_at) VALUES (%s,'kb',%s,'r','p',%s,'甲乙丙','甲乙丙','甲乙丙',"
                    "to_tsvector('simple',%s),%s,true,'active',%s,'2026-10-19')",
                    (key, doc, title, analyze_search_text("甲乙丙"), v, identity))
            overflow = lambda: [r["chunk_id"] for r in conn.execute(
                f"SELECT chunk_id FROM {sized} WHERE NOT {pg_fts._title_entry_fits_sql()} ORDER BY 1").fetchall()]
            # ~1.9 KB fits the cover index; the others take the overflow branch.
            self.assertEqual(overflow(), ["long_title", "long_title_2", "over_limit", "title_limit"])
            # The old program's upsert (explicit columns, no new column) grows
            # the near-limit row past the bound: it moves to the overflow index.
            conn.execute(
                f"INSERT INTO {sized} (chunk_id,source_scope,doc_id,doc_title,chunk_text,chunk_tsv,lifecycle_identity) "
                "VALUES ('near_limit','kb','dn',%s,'甲乙丙',to_tsvector('simple',%s),%s) "
                "ON CONFLICT (chunk_id) DO UPDATE SET doc_title=EXCLUDED.doc_title, chunk_text=EXCLUDED.chunk_text, "
                "lifecycle_identity=EXCLUDED.lifecycle_identity",
                (han(650), analyze_search_text("甲乙丙"), han(400)))
            conn.execute(f"ANALYZE {sized}")
            self.assertEqual(overflow(), ["long_title", "long_title_2", "near_limit", "over_limit", "title_limit"])
            docs = self.docs + ["dn", "do", "dt"]
            with patch.object(pg_fts, "_table_name", return_value=sized), \
                 patch.object(pg_fts, "pg_available", return_value=True):
                for query in ["甲乙丙", "长"]:
                    for facets in (False, True):
                        kwargs = dict(source_scope="kb", require_searchable=True, prioritize_query_terms=True,
                                      query_facet_ranking=facets, query_title_context=True, limit=60,
                                      doc_projection_triples=[(d, "r", "p") for d in docs])
                        with self.subTest(query=query, facets=facets):
                            actual = pg_fts.search_retrieval_chunks_fts(query, conn=conn, **kwargs)
                            reference = pg_fts.search_retrieval_chunks_fts(
                                query, conn=ScopeScanConnection(conn, kwargs), **kwargs)
                            self.assertTrue(actual == reference, "oversized rows changed results")
                            if query == "甲乙丙" and not facets:
                                self.assertTrue({"over_limit", "title_limit"} <= {r["chunk_id"] for r in actual})
        finally:
            conn.execute("ROLLBACK TO SAVEPOINT body_flag_sized")
            conn.execute("RELEASE SAVEPOINT body_flag_sized")

    def test_trigger_keeps_the_flag_derived_on_every_write(self):
        conn = self.conn
        conn.execute("SAVEPOINT body_flag_trigger")
        try:
            conn.execute(f"CREATE FUNCTION pg_temp.{pg_fts.BODY_FLAG_FUNCTION}() RETURNS trigger "
                         f"LANGUAGE plpgsql AS $$ {pg_fts.BODY_FLAG_BODY} $$")
            ddl, _ = pg_fts.body_flag_ddl(TABLE, "pg_temp")
            conn.execute(ddl[2])
            flag = lambda key: conn.execute(f"SELECT lexical_body_in_search AS f FROM {TABLE} WHERE chunk_id=%s",
                                            [key]).fetchone()["f"]
            conn.execute(f"INSERT INTO {TABLE} (chunk_id,source_scope,chunk_text,search_text,chunk_tsv) "
                         "VALUES ('t1','kb','甲','甲乙','') ")
            self.assertIs(flag("t1"), True)
            # An old program's upsert that changes the text, without the column.
            conn.execute(f"INSERT INTO {TABLE} (chunk_id,source_scope,chunk_text,search_text,chunk_tsv) "
                         "VALUES ('t1','kb','丙','甲乙','') ON CONFLICT (chunk_id) DO UPDATE SET "
                         "chunk_text=EXCLUDED.chunk_text, search_text=EXCLUDED.search_text")
            self.assertIs(flag("t1"), False)
            conn.execute(f"UPDATE {TABLE} SET lexical_body_in_search = TRUE WHERE chunk_id='t1'")
            self.assertIs(flag("t1"), False)  # an explicit wrong value is re-derived
            conn.execute(f"UPDATE {TABLE} SET doc_title = 'x' WHERE chunk_id='t1'")
            self.assertIs(flag("t1"), False)
            conn.execute(f"UPDATE {TABLE} SET search_text = NULL WHERE chunk_id='t1'")
            self.assertIs(flag("t1"), False)
            conn.execute(f"UPDATE {TABLE} SET search_text = '丙丁' WHERE chunk_id='t1'")
            self.assertIs(flag("t1"), True)
        finally:
            conn.execute("ROLLBACK TO SAVEPOINT body_flag_trigger")
            conn.execute("RELEASE SAVEPOINT body_flag_trigger")


class BodyFlagCacheTests(unittest.TestCase):
    """The schema state is cached per server/database (per session for
    unqualified names) and never from a transaction that has written."""

    class Conn:
        def __init__(self, dbname, pid, row):
            self.info = type("Info", (), {"host": "h", "port": 5432, "dbname": dbname, "backend_pid": pid})()
            self.row, self.calls = row, 0

        def cursor(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, sql, params):
            self.calls += 1

        def fetchall(self):
            return [self.row]

    def setUp(self):
        pg_fts._body_flag_state.clear()

    def tearDown(self):
        pg_fts._body_flag_state.clear()

    def row(self, column, index=True, writes=False):
        return {"has_column": column, "has_title_index": index, "uncommitted_writes": writes}

    def test_two_databases_with_the_same_table_name_are_kept_apart(self):
        a = self.Conn("db_a", 1, self.row(True))
        b = self.Conn("db_b", 2, self.row(False, False))
        for _ in range(3):
            self.assertEqual(pg_fts._body_flag_schema(a, "public.retrieval_chunks"), (True, True))
            self.assertEqual(pg_fts._body_flag_schema(b, "public.retrieval_chunks"), (False, False))
        self.assertEqual((a.calls, b.calls), (1, 1))  # cached after the first read

    def test_unqualified_names_are_per_session(self):
        a, b = self.Conn("db", 1, self.row(True)), self.Conn("db", 2, self.row(False, False))
        self.assertEqual(pg_fts._body_flag_schema(a, "temp_chunks"), (True, True))
        self.assertEqual(pg_fts._body_flag_schema(b, "temp_chunks"), (False, False))

    def test_uncommitted_writes_and_unidentified_connections_are_not_cached(self):
        inside = self.Conn("db", 1, self.row(True, writes=True))
        pg_fts._body_flag_schema(inside, "public.retrieval_chunks")
        pg_fts._body_flag_schema(inside, "public.retrieval_chunks")
        self.assertEqual(inside.calls, 2)
        anonymous = self.Conn("db", 1, self.row(True))
        anonymous.info = None
        pg_fts._body_flag_schema(anonymous, "public.retrieval_chunks")
        pg_fts._body_flag_schema(anonymous, "public.retrieval_chunks")
        self.assertEqual(anonymous.calls, 2)

    def test_states_are_rechecked(self):
        import time
        c = self.Conn("db", 1, self.row(True))
        pg_fts._body_flag_schema(c, "public.retrieval_chunks")
        key = next(iter(pg_fts._body_flag_state))
        state, _ = pg_fts._body_flag_state[key]
        pg_fts._body_flag_state[key] = (state, time.monotonic() - 601)
        pg_fts._body_flag_schema(c, "public.retrieval_chunks")
        self.assertEqual(c.calls, 2)
        pg_fts.forget_body_flag_state("public.retrieval_chunks")
        self.assertEqual(pg_fts._body_flag_state, {})


class BodyFlagSessionsPGTests(unittest.TestCase):
    """Real sessions: same-named temp tables with and without the column,
    and a column added in a transaction that rolls back."""

    def test_sessions_and_rolled_back_column(self):
        try:
            a, b = pg_fts._connect(), pg_fts._connect()
        except Exception as exc:
            raise unittest.SkipTest(f"local PostgreSQL unavailable ({type(exc).__name__})") from None
        name = "lexical_cache_probe"
        try:
            for conn, keep in ((a, True), (b, False)):
                conn.autocommit = True
                conn.execute(f"CREATE TEMP TABLE {name} (LIKE retrieval_chunks INCLUDING DEFAULTS)")
                conn.execute(f"ALTER TABLE {name} ADD COLUMN IF NOT EXISTS lexical_body_in_search BOOLEAN")
                if not keep:
                    conn.execute(f"ALTER TABLE {name} DROP COLUMN lexical_body_in_search")
                conn.execute(
                    f"INSERT INTO {name} (chunk_id,source_scope,doc_id,run_id,projection_id,doc_title,chunk_text,"
                    "search_text,chunk_tsv,lexical_analyzer_version,is_searchable,lifecycle_status) VALUES "
                    "('c','kb','d','r','p','标题','甲乙丙','甲乙丙',to_tsvector('simple',%s),%s,true,'active')",
                    (analyze_search_text("甲乙丙"), LEXICAL_ANALYZER_VERSION))
            kwargs = dict(source_scope="kb", require_searchable=True, prioritize_query_terms=True,
                          doc_projection_triples=[("d", "r", "p")], limit=5)

            def search(conn):
                with patch.object(pg_fts, "_table_name", return_value=name), \
                     patch.object(pg_fts, "pg_available", return_value=True):
                    return [r["chunk_id"] for r in pg_fts.search_retrieval_chunks_fts("甲乙丙", conn=conn, **kwargs)]

            self.assertEqual(search(a), ["c"])
            self.assertEqual(search(b), ["c"])
            self.assertEqual(pg_fts._body_flag_schema(a, name)[0], True)
            self.assertEqual(pg_fts._body_flag_schema(b, name)[0], False)
            # Column added in an open transaction, read there, rolled back.
            with b.transaction(force_rollback=True):
                b.execute(f"ALTER TABLE {name} ADD COLUMN lexical_body_in_search BOOLEAN")
                self.assertEqual(search(b), ["c"])
            self.assertEqual(pg_fts._body_flag_schema(b, name)[0], False)
            self.assertEqual(search(b), ["c"])
        finally:
            a.close()
            b.close()
            pg_fts.forget_body_flag_state(name)


if __name__ == "__main__":
    unittest.main()
