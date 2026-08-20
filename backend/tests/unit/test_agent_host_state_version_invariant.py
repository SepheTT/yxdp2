from __future__ import annotations

import ast
from pathlib import Path
import re
import unittest


REPO_ROOT = Path(__file__).resolve().parents[3]


class AgentHostStateVersionInvariantTests(unittest.TestCase):
    def test_every_agent_host_update_increments_state_version(self) -> None:
        writes: list[tuple[str, int, str]] = []
        for path in sorted((REPO_ROOT / "backend" / "app").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                    continue
                normalized = re.sub(r"\s+", "", node.value.lower())
                if "updateagent_host_runs" not in normalized:
                    continue
                writes.append((str(path.relative_to(REPO_ROOT)), node.lineno, normalized))

        self.assertGreaterEqual(len(writes), 8, "expected the known Host mutation inventory")
        missing = [f"{path}:{line}" for path, line, sql in writes if "state_version=state_version+1" not in sql]
        self.assertEqual(missing, [], f"Host writes without state_version fence: {missing}")


if __name__ == "__main__":
    unittest.main()
