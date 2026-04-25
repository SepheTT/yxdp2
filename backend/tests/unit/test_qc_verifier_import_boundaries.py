from __future__ import annotations

import ast
from pathlib import Path
import unittest

import app.qc_verifier


class TestQcVerifierImportBoundaries(unittest.TestCase):
    def test_qc_verifier_modules_do_not_import_graph_nodes(self) -> None:
        root = Path(app.qc_verifier.__file__).parent
        for path in root.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            imports: list[str] = []
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    imports.append(node.module)
                if isinstance(node, ast.Import):
                    imports.extend(alias.name for alias in node.names)
            offenders = [name for name in imports if name.startswith("app.graph.nodes")]
            self.assertEqual(offenders, [], path.name)

    def test_pure_mapping_and_fingerprint_import_only_stdlib(self) -> None:
        root = Path(app.qc_verifier.__file__).parent
        for filename in ("verdict_mapping.py", "fingerprint.py"):
            tree = ast.parse((root / filename).read_text(encoding="utf-8"))
            imports = [
                node.module
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module
            ]
            self.assertTrue(all(not name.startswith("app.") for name in imports), filename)


if __name__ == "__main__":
    unittest.main()
