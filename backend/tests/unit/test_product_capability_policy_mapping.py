from __future__ import annotations

import json
import unittest
from pathlib import Path

from app.security.product_capability_policy_catalog import BACKEND_POLICY_REFERENCE_CATALOG


ROOT = Path(__file__).resolve().parents[3]
REGISTRY_PATH = ROOT / "frontend" / "src" / "lib" / "product-capability-registry.json"
ROLE_LEVEL = {"public": -1, "viewer": 0, "member": 1, "admin": 2}


class TestProductCapabilityPolicyMapping(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))

    def test_registry_policy_refs_are_known_audit_refs(self) -> None:
        unknown = sorted(
            f"{entry['id']}={entry['backendPolicyRef']}"
            for entry in self.registry["entries"]
            if entry["backendPolicyRef"] not in BACKEND_POLICY_REFERENCE_CATALOG
        )
        self.assertEqual(unknown, [])

    def test_frontend_audience_never_widens_backend_minimum_role(self) -> None:
        widened: list[str] = []
        for entry in self.registry["entries"]:
            policy = BACKEND_POLICY_REFERENCE_CATALOG[entry["backendPolicyRef"]]
            backend_minimum = ROLE_LEVEL[policy["minimum_role"]]
            audience = entry.get("audience") or []
            frontend_minimum = min((ROLE_LEVEL[role] for role in audience), default=-1)
            if frontend_minimum < backend_minimum:
                widened.append(
                    f"{entry['id']}: frontend={frontend_minimum}, backend={backend_minimum}"
                )
        self.assertEqual(widened, [])

    def test_policy_catalog_is_audit_only(self) -> None:
        source = (ROOT / "backend" / "app" / "security" / "product_capability_policy_catalog.py").read_text(encoding="utf-8")
        self.assertIn("never grants", source)
        production_imports = []
        for path in (ROOT / "backend" / "app").rglob("*.py"):
            if path.name == "product_capability_policy_catalog.py":
                continue
            if "product_capability_policy_catalog" in path.read_text(encoding="utf-8"):
                production_imports.append(str(path.relative_to(ROOT)))
        self.assertEqual(production_imports, [])

    def test_policy_evidence_paths_exist(self) -> None:
        missing: list[str] = []
        for policy_ref, policy in BACKEND_POLICY_REFERENCE_CATALOG.items():
            locator = policy["evidence"].split("::", 1)[0]
            matches = list(ROOT.glob(locator)) if "*" in locator else [ROOT / locator]
            if not matches or not all(path.is_file() for path in matches):
                missing.append(f"{policy_ref}: {locator}")
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
