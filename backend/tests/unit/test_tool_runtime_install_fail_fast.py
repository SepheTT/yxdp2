from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


class TestToolRuntimeInstallFailFast(unittest.TestCase):
    def test_blocks_install_when_network_disabled(self):
        from app.services.deep_agent_tool_runtime_service import _install_command_fail_fast

        error = _install_command_fail_fast(
            "python -m pip install pptxgenjs",
            {"network_enabled": False},
        )
        self.assertIsNotNone(error)

    def test_blocks_pip3_variant(self):
        from app.services.deep_agent_tool_runtime_service import _install_command_fail_fast

        error = _install_command_fail_fast(
            "pip3 install pandas",
            {},
        )
        self.assertIsNotNone(error)

    def test_blocks_common_node_install_variants(self):
        from app.services.deep_agent_tool_runtime_service import _install_command_fail_fast

        for command in [
            "npm i lodash",
            "npm ci",
            "yarn install",
            "pnpm install",
        ]:
            with self.subTest(command=command):
                self.assertIsNotNone(_install_command_fail_fast(command, {"network_enabled": False}))

    def test_allows_install_when_network_enabled(self):
        from app.services.deep_agent_tool_runtime_service import _install_command_fail_fast

        error = _install_command_fail_fast(
            "npm install pptxgenjs",
            {"network_enabled": True},
        )
        self.assertIsNone(error)

    def test_does_not_confuse_and_operator_with_background(self):
        from app.services.deep_agent_tool_runtime_service import _install_command_fail_fast

        error = _install_command_fail_fast(
            "echo ok && python3 script.py",
            {"network_enabled": False},
        )
        self.assertIsNone(error)

    def test_dispatch_uses_production_agent_policy_not_version_meta(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool
        from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext

        manager = MagicMock()
        ctx = SandboxDispatchContext(
            session=None,
            warnings=[],
            trace_steps=[],
            emit=lambda *args, **kwargs: None,
            strategy={},
            version_meta={},
            agent_policy={"network_enabled": False},
            sandbox_manager=manager,
        )

        result = _dispatch_sandbox_tool(
            "execute_command",
            {"command": "npm i lodash"},
            dispatch_ctx=ctx,
        )

        self.assertEqual(result.payload["ok"], False)
        self.assertEqual(result.payload["blocked"], True)
        self.assertIn("tool_runtime_install_command_fail_fast", ctx.warnings)
        manager.ensure.assert_not_called()


if __name__ == "__main__":
    unittest.main()
