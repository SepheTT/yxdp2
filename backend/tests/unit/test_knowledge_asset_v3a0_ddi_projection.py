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
from app.graph.nodes.load_skill_version import load_skill_version
from app.graph.nodes.run_prescription_review_engine import run_prescription_review_engine
from app.services.knowledge_asset_v3a0 import (
    build_ppi_clopidogrel_state,
    load_json,
    project_ddi_item_to_asset,
    run_direct_ddi_engine_needle,
)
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

    def test_direct_engine_needle_hits_ddi_finding(self) -> None:
        result = run_direct_ddi_engine_needle(self.item)

        self.assertEqual(result["finding_count"], 1)
        self.assertEqual(result["rule_ids"], ["v3a0_ppi_ddi_clopidogrel_omeprazole_v3a0_rule"])
        finding = result["findings"][0]
        self.assertEqual(finding["finding_type"], "needs_plan")
        self.assertEqual(finding["payload"]["clinical_action"]["severity"], "high")
        asset_ids = {
            asset.get("asset_id")
            for asset in finding["payload"]["matched_assets"]
            if asset.get("asset_type") == "ddi_catalog_entry"
        }
        self.assertIn("clopidogrel", asset_ids)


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

    def test_db_backed_asset_loader_runs_projected_ddi_rule(self) -> None:
        projection = project_ddi_item_to_asset(self.item)
        with get_conn() as conn:
            self.fixture.seed_skill(conn, asset_source_mode="asset", compiled_dsl={"rules": []})
            collection_id = self.fixture.seed_asset(
                conn,
                rules=projection.rules,
                dictionaries=projection.dictionaries,
            )
            conn.commit()

        state = build_ppi_clopidogrel_state()
        state["runtime_options"] = {"selected_skill_ids": [self.fixture.skill_id]}
        with get_conn() as conn:
            loaded = load_skill_version(state, conn)
            result = run_prescription_review_engine(loaded, conn=conn)

        self.assertFalse((loaded.get("flags") or {}).get("blocked"), loaded.get("errors"))
        self.assertFalse((result.get("flags") or {}).get("blocked"), result.get("errors"))
        self.assertEqual(result["asset_rule_source"]["collection_id"], collection_id)
        self.assertEqual(result["asset_rule_source"]["content_hash"], projection.content_hash)
        self.assertEqual(
            [finding["rule_id"] for finding in result.get("findings") or []],
            ["v3a0_ppi_ddi_clopidogrel_omeprazole_v3a0_rule"],
        )


if __name__ == "__main__":
    unittest.main()
