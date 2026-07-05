from __future__ import annotations

import copy
import unittest
import uuid

from app.core.database import close_pool, get_conn
from app.core.database_pg import init_pg_tables
from app.skills_runtime.prescription_review_engine.facts import load_builtin_clinical_dictionaries
from backend.tests.support.asset_v1a_utils import (
    AssetV1aDbFixture,
    canonical_asset_content_hash,
    minimal_asset_rule,
)


class AssetLoaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_pg_tables()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def setUp(self) -> None:
        self.fixture = AssetV1aDbFixture()
        with get_conn() as conn:
            self.fixture.seed_skill(conn)
            conn.commit()

    def tearDown(self) -> None:
        with get_conn() as conn:
            self.fixture.cleanup(conn)
            conn.commit()

    def test_happy_path_atomic_rules_and_dicts(self) -> None:
        from app.skills_runtime.prescription_review_engine.asset_loader import load_published_asset_for_skill

        rule = minimal_asset_rule("asset_rule_happy_v1")
        dictionaries = copy.deepcopy(load_builtin_clinical_dictionaries())
        with get_conn() as conn:
            collection_id = self.fixture.seed_asset(
                conn,
                rules={"asset_rule_happy_v1": rule},
                dictionaries=dictionaries,
            )
            conn.commit()

        with get_conn() as conn:
            asset = load_published_asset_for_skill(conn, self.fixture.skill_id)

        self.assertEqual(asset.collection_id, collection_id)
        self.assertEqual(asset.rules, {"asset_rule_happy_v1": rule})
        self.assertEqual(asset.dictionaries, dictionaries)
        self.assertEqual(
            asset.content_hash,
            canonical_asset_content_hash(rules={"asset_rule_happy_v1": rule}, dictionaries=dictionaries),
        )
        self.assertEqual(asset.warnings, ())

    def test_zero_bound_assets_raise(self) -> None:
        from app.skills_runtime.prescription_review_engine.asset_loader import AssetLoadError, load_published_asset_for_skill

        with get_conn() as conn:
            with self.assertRaisesRegex(AssetLoadError, "expected_exactly_one_asset_binding"):
                load_published_asset_for_skill(conn, self.fixture.skill_id)

    def test_two_bound_assets_raise(self) -> None:
        from app.skills_runtime.prescription_review_engine.asset_loader import AssetLoadError, load_published_asset_for_skill

        with get_conn() as conn:
            first_rule = minimal_asset_rule("asset_first_binding_v1")
            second_rule = minimal_asset_rule("asset_second_binding_v1")
            self.fixture.seed_asset(
                conn,
                collection_id=f"asset-collection-a-{uuid.uuid4().hex}",
                rules={"asset_first_binding_v1": first_rule},
            )
            self.fixture.seed_asset(
                conn,
                collection_id=f"asset-collection-b-{uuid.uuid4().hex}",
                rules={"asset_second_binding_v1": second_rule},
            )
            conn.commit()

        with get_conn() as conn:
            with self.assertRaisesRegex(AssetLoadError, "expected_exactly_one_asset_binding"):
                load_published_asset_for_skill(conn, self.fixture.skill_id)

    def test_unpublished_or_unsigned_collection_rejected(self) -> None:
        from app.skills_runtime.prescription_review_engine.asset_loader import AssetLoadError, load_published_asset_for_skill

        with get_conn() as conn:
            self.fixture.seed_asset(conn, collection_status="signed")
            conn.commit()
        with get_conn() as conn:
            with self.assertRaisesRegex(AssetLoadError, "asset_collection_not_published_or_signed"):
                load_published_asset_for_skill(conn, self.fixture.skill_id)

        with get_conn() as conn:
            self.fixture.cleanup(conn)
            self.fixture = AssetV1aDbFixture()
            self.fixture.seed_skill(conn)
            self.fixture.seed_asset(conn, signed=False)
            conn.commit()
        with get_conn() as conn:
            with self.assertRaisesRegex(AssetLoadError, "asset_collection_not_published_or_signed"):
                load_published_asset_for_skill(conn, self.fixture.skill_id)

    def test_content_hash_mismatch_rejected(self) -> None:
        from app.skills_runtime.prescription_review_engine.asset_loader import AssetLoadError, load_published_asset_for_skill

        with get_conn() as conn:
            self.fixture.seed_asset(conn, content_hash="sha256:not-the-real-hash")
            conn.commit()

        with get_conn() as conn:
            with self.assertRaisesRegex(AssetLoadError, "asset_content_hash_mismatch"):
                load_published_asset_for_skill(conn, self.fixture.skill_id)

    def test_dictionaries_incomplete_keyset_rejected(self) -> None:
        from app.skills_runtime.prescription_review_engine.asset_loader import AssetLoadError, load_published_asset_for_skill

        dictionaries = copy.deepcopy(load_builtin_clinical_dictionaries())
        dictionaries.pop("ddi_catalog")
        rule = minimal_asset_rule("asset_rule_missing_dict_v1")
        with get_conn() as conn:
            self.fixture.seed_asset(
                conn,
                rules={"asset_rule_missing_dict_v1": rule},
                dictionaries=dictionaries,
            )
            conn.commit()

        with get_conn() as conn:
            with self.assertRaisesRegex(AssetLoadError, "asset_dictionaries_missing_keys"):
                load_published_asset_for_skill(conn, self.fixture.skill_id)

    def test_rule_id_mismatch_rejected(self) -> None:
        from app.skills_runtime.prescription_review_engine.asset_loader import AssetLoadError, load_published_asset_for_skill

        rule = minimal_asset_rule("asset_rule_outer_v1")
        rule["rule_id"] = "asset_rule_inner_v1"
        with get_conn() as conn:
            self.fixture.seed_asset(conn, rules={"asset_rule_outer_v1": rule})
            conn.commit()

        with get_conn() as conn:
            with self.assertRaisesRegex(AssetLoadError, "asset_rule_id_mismatch"):
                load_published_asset_for_skill(conn, self.fixture.skill_id)

    def test_unknown_operator_rejected_at_load(self) -> None:
        from app.skills_runtime.prescription_review_engine.asset_loader import AssetLoadError, load_published_asset_for_skill

        rule = minimal_asset_rule("asset_rule_unknown_op_v1", op="unsupported_asset_op")
        with get_conn() as conn:
            self.fixture.seed_asset(conn, rules={"asset_rule_unknown_op_v1": rule})
            conn.commit()

        with get_conn() as conn:
            with self.assertRaisesRegex(AssetLoadError, "unsupported_rule_pack_operator"):
                load_published_asset_for_skill(conn, self.fixture.skill_id)

    def test_legacy_domain_collection_invisible(self) -> None:
        from app.skills_runtime.prescription_review_engine.asset_loader import AssetLoadError, load_published_asset_for_skill

        with get_conn() as conn:
            self.fixture.seed_asset(conn, link_identity=False, bind_to_skill=False)
            conn.commit()

        with get_conn() as conn:
            with self.assertRaisesRegex(AssetLoadError, "expected_exactly_one_asset_binding"):
                load_published_asset_for_skill(conn, self.fixture.skill_id)

    def test_stale_returns_warning_not_error(self) -> None:
        from app.skills_runtime.prescription_review_engine.asset_loader import load_published_asset_for_skill

        with get_conn() as conn:
            collection_id = self.fixture.seed_asset(conn, stale=True)
            conn.commit()

        with get_conn() as conn:
            asset = load_published_asset_for_skill(conn, self.fixture.skill_id)

        self.assertEqual(asset.collection_id, collection_id)
        self.assertIn("asset_collection_stale", asset.warnings)


if __name__ == "__main__":
    unittest.main()
