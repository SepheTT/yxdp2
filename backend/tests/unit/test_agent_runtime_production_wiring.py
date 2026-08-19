from __future__ import annotations

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[3]


class AgentRuntimeProductionWiringTests(unittest.TestCase):
    def test_prod_compose_bypasses_node_shell_entrypoint(self) -> None:
        compose = (ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
        start = compose.index("  agent-runtime:\n")
        end = compose.index("\n  worker:\n", start)
        service = compose[start:end]

        self.assertIn('entrypoint: ["node"]', service)
        self.assertIn('command: ["dist/server.js"]', service)


if __name__ == "__main__":
    unittest.main()
