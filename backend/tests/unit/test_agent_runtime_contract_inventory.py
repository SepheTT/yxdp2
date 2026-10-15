from __future__ import annotations

import ast
from pathlib import Path
import re
import unittest

from app.services.agent_runtime_contracts import (
    CONTRACT_ROOT,
    _validators,
    default_agent_system_prompt,
    default_agent_system_prompt_sha256,
)


ROOT = Path(__file__).resolve().parents[3]


class AgentRuntimeContractInventoryTests(unittest.TestCase):
    def test_default_agent_system_prompt_matches_locked_sha256(self) -> None:
        prompt = default_agent_system_prompt()

        self.assertTrue(prompt.strip())
        self.assertIn(
            "does not prove that a readable knowledge-base asset is absent",
            prompt,
        )
        # Attached files open only after the capability decision, so the prompt
        # must not tell the model to inspect them first.
        self.assertIn("call list_skills first with a focused term from the request", prompt)
        self.assertEqual(
            default_agent_system_prompt_sha256(),
            "cd9523c8a4015e9fd4266dbf2f6d3cc7f119428e428995354cbb5e221098bab9",
        )

    def test_schema_directory_python_and_typescript_inventories_are_exact(self) -> None:
        directory = {path.name for path in CONTRACT_ROOT.glob("*.schema.json")}
        python_tree = ast.parse((CONTRACT_ROOT / "verify_python.py").read_text(encoding="utf-8"))
        python_files: set[str] | None = None
        for node in python_tree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "SCHEMA_FILES" for target in node.targets
            ):
                python_files = set(ast.literal_eval(node.value))
                break
        self.assertIsNotNone(python_files)

        typescript = (ROOT / "agent-runtime" / "src" / "contracts.ts").read_text(encoding="utf-8")
        match = re.search(
            r"export const CONTRACT_FILES\s*=\s*\[(.*?)\]\s*as const",
            typescript,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(match)
        typescript_files = set(re.findall(r'"([^"]+\.schema\.json)"', match.group(1)))

        self.assertEqual(directory, python_files)
        self.assertEqual(directory, typescript_files)
        self.assertEqual(directory, set(_validators()))


if __name__ == "__main__":
    unittest.main()
