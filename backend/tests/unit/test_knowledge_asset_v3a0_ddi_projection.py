from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import os
import unittest
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg
from psycopg import sql

from app.core.database import close_pool, get_conn, init_db
from app.services.knowledge_asset_v3a0 import load_json, project_ddi_item_to_asset
from app.skills_runtime.prescription_review_engine.facts import CLINICAL_DICTIONARY_FILES
from backend.tests.support.asset_v1a_utils import AssetV1aDbFixture


ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = ROOT / "tasks" / "knowledge-asset-v3a0-fixtures"
PG_DSN = os.environ.get("PG_DSN", DEFAULT_TEST_PG_DSN)


def _dsn_with_search_path(dsn: str, schema: str) -> str:
    parts = urlsplit(dsn)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.append(("options", f"-csearch_path={schema}"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _clear_runtime_caches() -> None:
    from app.core import database, database_pg
    from app.core.config import get_settings

    database.close_pool()
    get_settings.cache_clear()
    database_pg.get_engine.cache_clear()


class KnowledgeAssetV3a0DdiProjectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.item = load_json(FIXTURE_DIR / "knowledge_items.json")[0]

    def test_ddi_projection_preserves_engine_dictionary_keyset(self) -> None:
        projection = project_ddi_item_to_asset(self.item)

        self.assertEqual(set(projection.dictionaries), set(CLINICAL_DICTIONARY_FILES))
        self.assertIn("v3a0_ppi_ddi_clopidogrel_omeprazole_v3a0_rule", projection.rules)
        entries = projection.dictionaries["ddi_catalog"]["interacting_drugs"]
        self.assertTrue(any(entry.get("drug") == "clopidogrel" for entry in entries))



class KnowledgeAssetV3a0DdiDbSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = f"test_knowledge_asset_v3a0_{uuid.uuid4().hex[:12]}"
        cls._orig_pg_dsn = os.environ.get("PG_DSN")
        cls.schema_dsn = _dsn_with_search_path(PG_DSN, cls.schema)
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        os.environ["PG_DSN"] = cls.schema_dsn
        _clear_runtime_caches()
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()
        _clear_runtime_caches()
        if cls._orig_pg_dsn is None:
            os.environ.pop("PG_DSN", None)
        else:
            os.environ["PG_DSN"] = cls._orig_pg_dsn
        _clear_runtime_caches()
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(cls.schema)))

    def setUp(self) -> None:
        self.fixture = AssetV1aDbFixture()
        self.item = load_json(FIXTURE_DIR / "knowledge_items.json")[0]

    def tearDown(self) -> None:
        with get_conn() as conn:
            self.fixture.cleanup(conn)
            conn.commit()



if __name__ == "__main__":
    unittest.main()
