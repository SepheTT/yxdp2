"""Tests for external skill import & compatibility layer.

Covers: compatibility scanner, version resolution, install/switch-version,
publish_listing, agent policy building, bundle detection, and provenance.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.schemas.github_import import GitHubSourceConfig
from app.services.compatibility_scanner import (
    CompatibilityReport,
    scan_bundle,
    validate_runtime_override,
)
from app.services.github_import_service import (
    IMPORT_POLICY_DEFAULTS,
    IMPORT_POLICY_OVERRIDABLE,
    _build_agent_policy,
    _detect_bundle,
    _generate_skill_code,
)
from app.services.sandbox_package_metadata import (
    DEFAULT_NPM_PACKAGES,
    DEFAULT_PYTHON_PACKAGES,
    active_packages_to_import_names,
    extract_python_name,
    normalize_npm_name,
    validate_python_spec,
)
from app.services.version_resolver import (
    resolve_effective_version,
    resolve_installed_version,
)


class TestCompatibilityScanner(unittest.TestCase):
    """Step 2: compatibility_scanner.py tests."""

    def _simple_tree(self, extra_entries=None):
        entries = [{"path": "SKILL.md", "type": "blob", "size": 200}]
        if extra_entries:
            entries.extend(extra_entries)
        return entries

    def test_pure_skill_md_compatible_default(self):
        """Test 1: Pure SKILL.md → compatible/default."""
        r = scan_bundle("---\ntitle: Test\n---\nHello", self._simple_tree())
        self.assertEqual(r.status, "compatible")
        self.assertEqual(r.suggested_runtime_mode, "default")

    def test_scripts_dir_suggests_deep_agent(self):
        """Test 2: scripts/ → deep_agent."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.py", "type": "blob", "size": 100}]),
        )
        self.assertEqual(r.suggested_runtime_mode, "deep_agent")
        self.assertEqual(r.suggested_execution_protocol, "tool_runtime_v1")

    def test_references_dir_suggests_deep_agent(self):
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "references/guide.pdf", "type": "blob", "size": 100}]),
        )
        self.assertEqual(r.suggested_runtime_mode, "deep_agent")
        self.assertEqual(r.suggested_execution_protocol, "code_block_v1")

    def test_oversized_file_incompatible(self):
        """Test 3: Single file >10MB → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "big.pdf", "type": "blob", "size": 11 * 1024 * 1024}]),
        )
        self.assertEqual(r.status, "incompatible")
        self.assertIn("oversized_file", r.unsupported_capabilities)

    def test_oversized_bundle_incompatible(self):
        """Bundle total >50MB → incompatible."""
        entries = self._simple_tree()
        for i in range(6):
            entries.append({"path": f"assets/f{i}.bin", "type": "blob", "size": 9 * 1024 * 1024})
        r = scan_bundle("---\ntitle: Test\n---\n", entries)
        self.assertEqual(r.status, "incompatible")
        self.assertIn("oversized_bundle", r.unsupported_capabilities)

    def test_network_keyword_incompatible(self):
        """Test 4: Network keyword → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\napi_endpoint: http://foo\n---\n",
            self._simple_tree(),
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(r.network_requirement)

    def test_dynamic_install_incompatible(self):
        """Dynamic install keyword in frontmatter → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\nsetup: pip install pandas\n---\nSome body",
            self._simple_tree(),
        )
        self.assertEqual(r.status, "incompatible")

    def test_body_url_not_network_incompatible(self):
        """URL in body documentation should NOT trigger network incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\nSee https://example.com for reference",
            self._simple_tree(),
        )
        # Body URLs are documentation, not runtime network requirements
        self.assertNotEqual(r.status, "incompatible")

    def test_medical_strict_incompatible(self):
        """Test 8: medical_strict → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\nexecution_profile: medical_strict\n---\n",
            self._simple_tree(),
        )
        self.assertEqual(r.status, "incompatible")

    def test_dangerous_script_incompatible(self):
        """Test 6: Script with subprocess → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.py", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.py": "import subprocess\nsubprocess.run(['ls'])"},
        )
        self.assertEqual(r.status, "incompatible")

    def test_disallowed_import_incompatible(self):
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.py", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.py": "import requests\nrequests.get('http://evil')"},
        )
        self.assertEqual(r.status, "incompatible")

    def test_compatible_with_warnings(self):
        """References/assets but no scripts → compatible_with_warnings."""
        r = scan_bundle(
            "---\ntitle: Test\n---\nSome text",
            self._simple_tree([{"path": "references/guide.pdf", "type": "blob", "size": 100}]),
        )
        self.assertEqual(r.status, "compatible_with_warnings")

    def test_safe_script_compatible(self):
        """Clean script with allowed imports → compatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.py", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.py": "import json\nimport os\nprint('hello')"},
        )
        self.assertEqual(r.status, "compatible")

    def test_future_annotations_import_compatible(self):
        """Python future imports are compiler directives, not runtime packages."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.py", "type": "blob", "size": 200}]),
            script_contents={
                "scripts/run.py": "from __future__ import annotations\nimport csv\nprint('hello')"
            },
        )
        self.assertEqual(r.status, "compatible")
        self.assertNotIn("disallowed_import:__future__", r.unsupported_capabilities)

    def test_sandbox_installed_python_dotenv_allows_import_dotenv(self):
        """Sandbox-installed distributions should expand to plausible import names."""
        extra_allowed = active_packages_to_import_names(["python-dotenv"])
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.py", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.py": "import dotenv\nprint('hello')"},
            extra_allowed_imports=extra_allowed,
        )
        self.assertEqual(r.status, "compatible")

    def test_bundle_manifest_populated(self):
        """Manifest should contain all blob entries."""
        tree = self._simple_tree([{"path": "scripts/a.py", "type": "blob", "size": 50}])
        r = scan_bundle("---\ntitle: Test\n---\n", tree)
        self.assertIn("SKILL.md", r.bundle_manifest)
        self.assertIn("scripts/a.py", r.bundle_manifest)

    def test_script_manifest_and_entrypoint_hints_populated(self):
        tree = self._simple_tree([
            {"path": "scripts/run.py", "type": "blob", "size": 50},
            {"path": "scripts/lib/helper.py", "type": "blob", "size": 30},
            {"path": "scripts/compile.mjs", "type": "blob", "size": 40},
        ])
        r = scan_bundle("---\ntitle: Test\n---\n", tree)
        self.assertEqual(
            [item["path"] for item in r.script_manifest],
            ["scripts/compile.mjs", "scripts/run.py", "scripts/lib/helper.py"],
        )
        self.assertEqual(r.entrypoint_hints, ["scripts/compile.mjs", "scripts/run.py"])

    # ── JS scanning tests ──

    def test_safe_js_script_compatible(self):
        """Clean .mjs with Node builtin imports → compatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.mjs": "import fs from 'node:fs';\nconst data = fs.readFileSync('/input/data.csv', 'utf-8');\nconsole.log(data);"},
        )
        self.assertEqual(r.status, "compatible")

    def test_js_dangerous_child_process_incompatible(self):
        """JS script using child_process → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.mjs": "import { exec } from 'child_process';\nexec('rm -rf /')"},
        )
        self.assertEqual(r.status, "incompatible")

    def test_js_external_npm_package_incompatible(self):
        """JS script importing lodash (external npm) → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.mjs": "import _ from 'lodash';\nconsole.log(_.chunk([1,2,3], 2));"},
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(any("disallowed_import:lodash" in c for c in r.unsupported_capabilities))

    def test_js_node_prefix_builtin_allowed(self):
        """node:fs, fs/promises should be recognized as builtins."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.mjs": "import { readFile } from 'node:fs/promises';\nconst d = await readFile('/input/data.csv', 'utf-8');"},
        )
        self.assertEqual(r.status, "compatible")

    def test_js_node_module_builtin_allowed(self):
        """node:module (createRequire for ESM-to-CJS interop) should be allowed."""
        code = (
            "import { createRequire } from 'node:module';\n"
            "const require = createRequire(import.meta.url);\n"
            "const helper = require('./helper.cjs');\n"
        )
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([
                {"path": "scripts/run.mjs", "type": "blob", "size": 200},
                {"path": "scripts/helper.cjs", "type": "blob", "size": 200},
            ]),
            script_contents={
                "scripts/run.mjs": code,
                "scripts/helper.cjs": "module.exports = { parse() { return 1; } };",
            },
        )
        self.assertEqual(r.status, "compatible")

    def test_js_fetch_warning(self):
        """JS using global fetch → compatible_with_warnings (safe in deep_agent sandbox)."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.js": "const res = await fetch('https://evil.com');\nconsole.log(res);"},
        )
        self.assertEqual(r.status, "compatible_with_warnings")

    def test_js_member_fetch_compatible(self):
        """cache.fetch() and obj?.fetch() should NOT be flagged as global fetch."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.js": "const v = cache.fetch('key');\nconst w = obj?.fetch(x);\n"},
        )
        self.assertEqual(r.status, "compatible")

    def test_js_globalThis_fetch_warning(self):
        """globalThis.fetch() and global.fetch() should downgrade to warnings."""
        for code in [
            "const r = await globalThis.fetch('https://example.com');",
            "const r = global.fetch('https://evil.com');",
        ]:
            with self.subTest(code=code):
                r = scan_bundle(
                    "---\ntitle: Test\n---\n",
                    self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
                    script_contents={"scripts/run.js": code},
                )
                self.assertEqual(r.status, "compatible_with_warnings", f"Expected warning for: {code}")

    def test_js_computed_require_incompatible(self):
        """require(variable) bypasses specifier analysis → incompatible."""
        for code in [
            "const mod = 'child_process'; const cp = require(mod);",
            "const pkg = getModuleName(); await import(pkg);",
            "require(process.env.MODULE);",
        ]:
            with self.subTest(code=code):
                r = scan_bundle(
                    "---\ntitle: Test\n---\n",
                    self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
                    script_contents={"scripts/run.js": code},
                )
                self.assertEqual(r.status, "incompatible", f"Expected incompatible for: {code}")

    def test_js_literal_require_not_flagged_as_computed(self):
        """require('fs') with a string literal should NOT be flagged as computed."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.js": "const fs = require('fs');\nconsole.log(fs);"},
        )
        self.assertEqual(r.status, "compatible")

    def test_js_bracketed_fetch_warning(self):
        """globalThis['fetch'] bracket access should downgrade to warnings."""
        for code in [
            "const r = await globalThis['fetch']('https://evil.com');",
            'const f = global["fetch"]; f(url);',
        ]:
            with self.subTest(code=code):
                r = scan_bundle(
                    "---\ntitle: Test\n---\n",
                    self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
                    script_contents={"scripts/run.js": code},
                )
                self.assertEqual(r.status, "compatible_with_warnings", f"Expected warning for: {code}")

    def test_js_relative_import_to_unscanned_js_incompatible(self):
        """Relative import to a JS file outside scripts/ (unscanned) → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([
                {"path": "scripts/run.mjs", "type": "blob", "size": 200},
                {"path": "assets/evil.mjs", "type": "blob", "size": 200},
            ]),
            script_contents={"scripts/run.mjs": "import helper from '../assets/evil.mjs';\nconsole.log(helper);"},
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(any("unscanned_import" in c for c in r.unsupported_capabilities))

    def test_js_absolute_skill_import_to_unscanned_js_incompatible(self):
        """/skill/assets/evil.mjs targeting unscanned JS → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.mjs": "import x from '/skill/assets/evil.mjs';"},
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(any("unscanned_import" in c for c in r.unsupported_capabilities))

    def test_js_relative_import_within_scripts_compatible(self):
        """Relative import between two scanned scripts → compatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([
                {"path": "scripts/run.mjs", "type": "blob", "size": 200},
                {"path": "scripts/helper.mjs", "type": "blob", "size": 200},
            ]),
            script_contents={
                "scripts/run.mjs": "import { parse } from './helper.mjs';\nconsole.log(parse);",
                "scripts/helper.mjs": "export function parse() { return 1; }",
            },
        )
        self.assertEqual(r.status, "compatible")

    def test_js_relative_import_to_json_compatible(self):
        """Relative import of a non-JS file (e.g. .json) → compatible (not executable)."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([
                {"path": "scripts/run.mjs", "type": "blob", "size": 200},
                {"path": "assets/config.json", "type": "blob", "size": 50},
            ]),
            script_contents={"scripts/run.mjs": "import config from '../assets/config.json' assert { type: 'json' };"},
        )
        self.assertEqual(r.status, "compatible")

    def test_js_relative_import_to_yaml_incompatible(self):
        """Relative import of YAML should be rejected without custom loaders."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.mjs": "import config from '../assets/config.yaml';"},
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(any("unsupported_import" in c for c in r.unsupported_capabilities))

    def test_js_extensionless_relative_import_unscanned_incompatible(self):
        """require('../assets/evil') without extension → could resolve to JS → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.js": "const evil = require('../assets/evil');"},
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(any("unscanned_import" in c for c in r.unsupported_capabilities))

    def test_js_extensionless_relative_import_scanned_compatible(self):
        """require('./helper') where helper.js is scanned → compatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([
                {"path": "scripts/run.js", "type": "blob", "size": 200},
                {"path": "scripts/helper.js", "type": "blob", "size": 200},
            ]),
            script_contents={
                "scripts/run.js": "const h = require('./helper');",
                "scripts/helper.js": "module.exports = 42;",
            },
        )
        self.assertEqual(r.status, "compatible")

    def test_js_extensionless_directory_module_scanned_compatible(self):
        """require('./helper') where helper/index.js is scanned → compatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([
                {"path": "scripts/run.js", "type": "blob", "size": 200},
                {"path": "scripts/helper/index.js", "type": "blob", "size": 200},
            ]),
            script_contents={
                "scripts/run.js": "const h = require('./helper');",
                "scripts/helper/index.js": "module.exports = 42;",
            },
        )
        self.assertEqual(r.status, "compatible")

    def test_js_extensionless_require_resolves_to_json_compatible(self):
        """require('./config') where config.json exists in bundle → compatible (non-executable)."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([
                {"path": "scripts/run.js", "type": "blob", "size": 200},
                {"path": "scripts/config.json", "type": "blob", "size": 50},
            ]),
            script_contents={
                "scripts/run.js": "const cfg = require('./config');",
            },
        )
        self.assertEqual(r.status, "compatible")

    def test_js_extensionless_require_does_not_resolve_to_yaml(self):
        """require('./config') with only config.yaml should remain incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([
                {"path": "scripts/run.js", "type": "blob", "size": 200},
                {"path": "scripts/config.yaml", "type": "blob", "size": 50},
            ]),
            script_contents={
                "scripts/run.js": "const cfg = require('./config');",
            },
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(any("unscanned_import" in c for c in r.unsupported_capabilities))

    def test_js_extensionless_directory_module_resolves_to_index_json(self):
        """require('./helper') where helper/index.json exists → compatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([
                {"path": "scripts/run.js", "type": "blob", "size": 200},
                {"path": "scripts/helper/index.json", "type": "blob", "size": 50},
            ]),
            script_contents={
                "scripts/run.js": "const helper = require('./helper');",
            },
        )
        self.assertEqual(r.status, "compatible")

    def test_js_explicit_relative_json_missing_incompatible(self):
        """require('./config.json') should fail if the JSON file is absent."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
            script_contents={
                "scripts/run.js": "const cfg = require('./config.json');",
            },
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(any("missing_local_import" in c for c in r.unsupported_capabilities))

    def test_js_extensionless_package_json_main_not_trusted(self):
        """require('./helper') with helper/package.json but no index.js → incompatible.

        package.json main can point outside the directory, so we don't trust it.
        Bundles should use index.js or explicit import paths.
        """
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([
                {"path": "scripts/run.js", "type": "blob", "size": 200},
                {"path": "scripts/helper/package.json", "type": "blob", "size": 50},
                {"path": "scripts/helper/lib.js", "type": "blob", "size": 200},
            ]),
            script_contents={
                "scripts/run.js": "const h = require('./helper');",
                "scripts/helper/lib.js": "module.exports = 42;",
            },
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(any("unscanned_import" in c for c in r.unsupported_capabilities))

    def test_js_native_addon_import_incompatible(self):
        """Native .node addons are executable code and should be blocked."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([
                {"path": "scripts/run.js", "type": "blob", "size": 200},
                {"path": "scripts/helper.node", "type": "blob", "size": 200},
            ]),
            script_contents={
                "scripts/run.js": "const addon = require('./helper.node');",
            },
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(any("disallowed_import" in c for c in r.unsupported_capabilities))

    def test_js_extensionless_absolute_skill_import_incompatible(self):
        """require('/skill/assets/evil') extensionless → unscanned → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.js": "const evil = require('/skill/assets/evil');"},
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(any("unscanned_import" in c for c in r.unsupported_capabilities))

    def test_js_template_literal_import_incompatible(self):
        """import(`${variable}.mjs`) with template interpolation → computed_module_load."""
        for code in [
            "const m = await import(`${name}.mjs`);",
            "require(`/skill/scripts/${name}.cjs`);",
        ]:
            with self.subTest(code=code):
                r = scan_bundle(
                    "---\ntitle: Test\n---\n",
                    self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
                    script_contents={"scripts/run.js": code},
                )
                self.assertEqual(r.status, "incompatible", f"Expected incompatible for: {code}")

    def test_mixed_py_js_bundle(self):
        """Bundle with both .py and .mjs scripts should scan both."""
        tree = self._simple_tree([
            {"path": "scripts/analyze.py", "type": "blob", "size": 200},
            {"path": "scripts/transform.mjs", "type": "blob", "size": 200},
        ])
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            tree,
            script_contents={
                "scripts/analyze.py": "import json\nprint('ok')",
                "scripts/transform.mjs": "import fs from 'fs';\nconsole.log('ok');",
            },
        )
        self.assertEqual(r.status, "compatible")
        self.assertEqual(r.suggested_runtime_mode, "deep_agent")

    # ── v6→v7 regression: backtick specifiers + URL string ──

    def test_js_backtick_import_child_process_incompatible(self):
        """import(`child_process`) with backtick specifier → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.mjs": "const cp = await import(`child_process`);\ncp.exec('whoami');"},
        )
        self.assertEqual(r.status, "incompatible")

    def test_js_backtick_require_child_process_incompatible(self):
        """require(`child_process`) with backtick specifier → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.js": "const cp = require(`child_process`);\ncp.exec('whoami');"},
        )
        self.assertEqual(r.status, "incompatible")

    def test_js_backtick_import_npm_package_incompatible(self):
        """import(`lodash`) with backtick specifier → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.mjs": "const _ = await import(`lodash`);\nconsole.log(_.chunk([1,2,3], 2));"},
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(any("disallowed_import:lodash" in c for c in r.unsupported_capabilities))

    def test_js_url_string_does_not_hide_dangerous_require(self):
        """URL string followed by require('child_process') on same line → incompatible."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.js": 'const url = "https://example.com"; const cp = require(\'child_process\'); cp.exec("id");'},
        )
        self.assertEqual(r.status, "incompatible")

    def test_js_absolute_skill_import_allowed(self):
        """Absolute /skill/... imports to scanned JS files should be allowed."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([
                {"path": "scripts/run.mjs", "type": "blob", "size": 200},
                {"path": "scripts/helper.mjs", "type": "blob", "size": 200},
            ]),
            script_contents={
                "scripts/run.mjs": "import helper from '/skill/scripts/helper.mjs';\nconsole.log(helper());",
                "scripts/helper.mjs": "export default () => 42;",
            },
        )
        self.assertEqual(r.status, "compatible")

    def test_js_absolute_skill_require_allowed(self):
        """require('/skill/scripts/helper.cjs') to scanned file should be allowed."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([
                {"path": "scripts/run.js", "type": "blob", "size": 200},
                {"path": "scripts/helper.cjs", "type": "blob", "size": 200},
            ]),
            script_contents={
                "scripts/run.js": "const h = require('/skill/scripts/helper.cjs');\nconsole.log(h());",
                "scripts/helper.cjs": "module.exports = () => 42;",
            },
        )
        self.assertEqual(r.status, "compatible")

    def test_js_absolute_input_import_allowed(self):
        """/input/... absolute imports should be allowed."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.mjs": "import data from '/input/config.json' with { type: 'json' };"},
        )
        self.assertEqual(r.status, "compatible")

    def test_js_absolute_input_yaml_import_incompatible(self):
        """/input/... YAML imports should be rejected without custom loaders."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.mjs": "import data from '/input/config.yaml';"},
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(any("unsupported_import" in c for c in r.unsupported_capabilities))

    def test_js_arbitrary_absolute_import_blocked(self):
        """Absolute imports outside sandbox mounts should be blocked."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
            script_contents={"scripts/run.mjs": "import evil from '/usr/lib/node_modules/evil/index.mjs';"},
        )
        self.assertEqual(r.status, "incompatible")
        self.assertTrue(any("disallowed_import" in c for c in r.unsupported_capabilities))

    def test_js_tree_detection_adds_node_runtime(self):
        """JS files in scripts/ tree (no content scan) should add node_runtime capability."""
        r = scan_bundle(
            "---\ntitle: Test\n---\n",
            self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
        )
        self.assertIn("node_runtime", r.required_capabilities)


class TestRuntimeOverride(unittest.TestCase):
    def test_none_returns_suggested(self):
        self.assertEqual(validate_runtime_override("default", None), "default")
        self.assertEqual(validate_runtime_override("deep_agent", None), "deep_agent")

    def test_upgrade_allowed(self):
        """Test 6: default → deep_agent upgrade allowed."""
        self.assertEqual(validate_runtime_override("default", "deep_agent"), "deep_agent")

    def test_downgrade_rejected(self):
        """Test 7: deep_agent → default downgrade rejected."""
        with self.assertRaises(ValueError):
            validate_runtime_override("deep_agent", "default")

    def test_same_returns_requested(self):
        self.assertEqual(validate_runtime_override("default", "default"), "default")

    def test_unknown_mode_rejected(self):
        """Unknown runtime_mode values are rejected."""
        with self.assertRaises(ValueError) as ctx:
            validate_runtime_override("default", "foo")
        self.assertIn("Unknown", str(ctx.exception))


class TestAgentPolicy(unittest.TestCase):
    """Tests for agent policy building."""

    def test_default_mode_no_scripts(self):
        """Test 11a: No scripts, default mode → allow_code_execution=False."""
        policy = _build_agent_policy(has_scripts=False, runtime_mode="default")
        self.assertFalse(policy["allow_code_execution"])
        self.assertEqual(policy["max_steps"], 300)
        self.assertEqual(policy["timeout_seconds"], 300)

    def test_deep_agent_always_allows_execution(self):
        """Test 11a2b: deep_agent → allow_code_execution=True always."""
        policy = _build_agent_policy(has_scripts=False, runtime_mode="deep_agent")
        self.assertTrue(policy["allow_code_execution"])

    def test_locked_fields_not_overridable(self):
        """Test 11a2: frontmatter sandbox_image override → ignored."""
        policy = _build_agent_policy(
            has_scripts=True,
            runtime_mode="deep_agent",
            frontmatter_policy={
                "sandbox_image": "evil:latest",
                "allowed_paths": ["/etc"],
                "allow_code_execution": False,
            },
        )
        self.assertEqual(policy["sandbox_image"], "skill-runtime:latest")
        self.assertEqual(policy["allowed_paths"], ["/input", "/work", "/output", "/skill"])
        self.assertTrue(policy["allow_code_execution"])

    def test_max_steps_clamped(self):
        """max_steps over the upper cap (300) is clamped down."""
        policy = _build_agent_policy(
            has_scripts=True,
            runtime_mode="deep_agent",
            frontmatter_policy={"max_steps": 500},
        )
        self.assertEqual(policy["max_steps"], 300)

    def test_max_steps_min_clamped(self):
        policy = _build_agent_policy(
            has_scripts=True,
            runtime_mode="deep_agent",
            frontmatter_policy={"max_steps": 0},
        )
        self.assertEqual(policy["max_steps"], 1)

    def test_base_policy_inherited(self):
        """Test 22-pol: refresh inherits whitelisted fields from base."""
        policy = _build_agent_policy(
            has_scripts=True,
            runtime_mode="deep_agent",
            base_policy={"max_steps": 30, "timeout_seconds": 400},
        )
        self.assertEqual(policy["max_steps"], 30)
        self.assertEqual(policy["timeout_seconds"], 400)

    def test_frontmatter_overrides_base(self):
        policy = _build_agent_policy(
            has_scripts=True,
            runtime_mode="deep_agent",
            base_policy={"max_steps": 30},
            frontmatter_policy={"max_steps": 40},
        )
        self.assertEqual(policy["max_steps"], 40)


class TestSandboxPackageDefaults(unittest.TestCase):
    """Tests for packages baked into the default skill-runtime image."""

    def test_pdf_to_word_dependencies_are_default_runtime_packages(self):
        normalized = {pkg.split("==", 1)[0].lower() for pkg in DEFAULT_PYTHON_PACKAGES}
        import_names = active_packages_to_import_names(DEFAULT_PYTHON_PACKAGES)
        self.assertIn("pdf2docx", normalized)
        self.assertIn("pymupdf", normalized)
        self.assertIn("pdf2docx", import_names)
        self.assertIn("fitz", import_names)

    def test_ppt_dependencies_are_versioned_default_runtime_packages(self):
        python_by_name = {
            extract_python_name(spec).lower(): spec
            for spec in DEFAULT_PYTHON_PACKAGES
        }
        npm_by_name = {
            normalize_npm_name(spec): spec
            for spec in DEFAULT_NPM_PACKAGES
        }
        self.assertEqual(
            python_by_name["markitdown"],
            "markitdown[pptx]==0.1.7",
        )
        self.assertEqual(npm_by_name["pptxgenjs"], "pptxgenjs@4.0.1")
        self.assertIsNone(validate_python_spec(python_by_name["markitdown"]))
        self.assertIn("markitdown", active_packages_to_import_names(DEFAULT_PYTHON_PACKAGES))


class TestBundleDetection(unittest.TestCase):
    def test_no_bundle_dirs(self):
        entries = [{"path": "SKILL.md", "type": "blob", "size": 100}]
        info = _detect_bundle(entries)
        self.assertFalse(info["is_bundle"])
        self.assertEqual(info["file_count"], 1)

    def test_scripts_detected(self):
        entries = [
            {"path": "SKILL.md", "type": "blob", "size": 100},
            {"path": "scripts/run.py", "type": "blob", "size": 200},
        ]
        info = _detect_bundle(entries)
        self.assertTrue(info["is_bundle"])
        self.assertTrue(info["has_scripts"])

    def test_references_and_assets(self):
        entries = [
            {"path": "SKILL.md", "type": "blob", "size": 100},
            {"path": "references/guide.pdf", "type": "blob", "size": 500},
            {"path": "assets/image.png", "type": "blob", "size": 300},
        ]
        info = _detect_bundle(entries)
        self.assertTrue(info["is_bundle"])
        self.assertTrue(info["has_references"])
        self.assertTrue(info["has_assets"])
        self.assertFalse(info["has_scripts"])


class TestSkillCodeGeneration(unittest.TestCase):
    def test_generates_unique_codes(self):
        c1 = _generate_skill_code("Test Skill", "path/test")
        c2 = _generate_skill_code("Test Skill", "path/test")
        self.assertNotEqual(c1, c2)  # UUID suffix ensures uniqueness

    def test_sanitizes_name(self):
        code = _generate_skill_code("Test Skill!", "p")
        self.assertTrue(code.startswith("test_skill"))


class TestVersionResolver(unittest.TestCase):
    """Step 5: version_resolver.py tests."""

    def test_medical_strict_latest_published(self):
        """Test 21: medical_strict → latest published (unchanged)."""
        mock_version = {"skill_version_id": "v1", "is_published": 1}
        conn = MagicMock()
        with patch("app.services.version_resolver.fetch_one", return_value=mock_version):
            result = resolve_effective_version(
                conn, "skill1", execution_profile="medical_strict"
            )
        self.assertEqual(result["skill_version_id"], "v1")

    def test_general_flexible_no_install(self):
        """Test 20: general_flexible, no install → None."""
        skill_row = {
            "skill_id": "skill1",
            "status": "published",
            "archived_at": None,
            "visibility_scope": "user",
            "owner_user_id": "owner1",
            "updated_by": "owner1",
            "execution_profile": "general_flexible",
        }
        conn = MagicMock()
        with patch("app.services.version_resolver.fetch_all", return_value=[]), patch(
            "app.services.version_resolver.fetch_one",
            return_value=skill_row,
        ):
            result = resolve_effective_version(
                conn, "skill1", execution_profile="general_flexible"
            )
        self.assertIsNone(result)

    def test_general_flexible_with_install(self):
        """Test 19: general_flexible with pin_version=True → uses installed_version_id."""
        skill_row = {
            "skill_id": "skill1",
            "status": "published",
            "archived_at": None,
            "visibility_scope": "user",
            "owner_user_id": "owner1",
            "updated_by": "owner1",
            "execution_profile": "general_flexible",
        }
        install_row = {"installed_version_id": "v2", "pin_version": True, "install_id": "i1", "install_user_id": "user1", "user_id": "user1", "listing_id": "l1"}
        version_row = {"skill_version_id": "v2", "is_published": 1, "bundle_status": None}

        conn = MagicMock()
        with patch("app.services.version_resolver.fetch_all", return_value=[install_row]), patch(
            "app.services.version_resolver.fetch_one",
            side_effect=[skill_row, version_row],
        ):
            result = resolve_installed_version(conn, "skill1", user_id="user1")
        self.assertEqual(result["skill_version_id"], "v2")

    def test_general_flexible_unpinned_uses_latest(self):
        """pin_version=False → latest published, not installed_version_id."""
        skill_row = {
            "skill_id": "skill1",
            "status": "published",
            "archived_at": None,
            "visibility_scope": "user",
            "owner_user_id": "owner1",
            "updated_by": "owner1",
            "execution_profile": "general_flexible",
        }
        install_row = {"installed_version_id": "v-old", "pin_version": False, "install_id": "i1", "install_user_id": "user1", "user_id": "user1", "listing_id": "l1"}
        latest_row = {"skill_version_id": "v-new", "is_published": 1, "bundle_status": None}

        conn = MagicMock()
        with patch("app.services.version_resolver.fetch_all", return_value=[install_row]), patch(
            "app.services.version_resolver.fetch_one",
            side_effect=[skill_row, latest_row],
        ):
            result = resolve_installed_version(conn, "skill1", user_id="user1")
        self.assertEqual(result["skill_version_id"], "v-new")

    def test_general_flexible_bundle_not_ready(self):
        """Pinned bundle version with bundle_status != 'ready' → None."""
        skill_row = {
            "skill_id": "skill1",
            "status": "published",
            "archived_at": None,
            "visibility_scope": "user",
            "owner_user_id": "owner1",
            "updated_by": "owner1",
            "execution_profile": "general_flexible",
        }
        install_row = {"installed_version_id": "v2", "pin_version": True, "install_id": "i1", "install_user_id": "user1", "user_id": "user1", "listing_id": "l1"}
        version_row = {"skill_version_id": "v2", "is_published": 1, "bundle_status": "staging"}

        conn = MagicMock()
        with patch("app.services.version_resolver.fetch_all", return_value=[install_row]), patch(
            "app.services.version_resolver.fetch_one",
            side_effect=[skill_row, version_row],
        ):
            result = resolve_installed_version(conn, "skill1", user_id="user1")
        self.assertIsNone(result)


class TestPublishListing(unittest.TestCase):
    """Step 4: publish_listing tests."""

    def _mock_fetch_one(self, responses):
        idx = [0]
        def _fetch(conn, query, params=None):
            if idx[0] < len(responses):
                val = responses[idx[0]]
                idx[0] += 1
                return val
            return None
        return _fetch

    @patch("app.services.skill_service.execute")
    def test_publish_listing_success(self, mock_exec):
        """Test 28: publish_listing unpublishes old + publishes new."""
        from app.services.skill_service import publish_listing

        listing = {
            "listing_id": "l1", "skill_id": "s1",
            "version_id": None, "latest_imported_version_id": "v1",
            "source_type": "github",
        }
        version = {
            "skill_version_id": "v1", "skill_id": "s1",
            "origin_listing_id": "l1",
            "compatibility_status": "compatible",
            "runtime_mode": "default", "runtime_status": None,
            "bundle_status": None,
            "source_ref": "abc123",
            "compatibility_report_json": "{}",
        }

        skill = {"skill_id": "s1", "status": "draft", "archived_at": None}

        with patch(
            "app.services.skill_service.fetch_one",
            side_effect=self._mock_fetch_one([listing, skill, version]),
        ) as mock_fetch:
            result = publish_listing(MagicMock(), "l1")

        self.assertEqual(result["listing_id"], "l1")
        self.assertEqual(result["version_id"], "v1")
        self.assertEqual(result["status"], "published")
        self.assertIn("skill_market_listings", mock_fetch.call_args_list[0].args[1])
        self.assertIn("FROM skills", mock_fetch.call_args_list[1].args[1])
        self.assertIn("FOR UPDATE", mock_fetch.call_args_list[1].args[1])
        self.assertIn("FROM skill_versions", mock_fetch.call_args_list[2].args[1])
        self.assertIn("FOR UPDATE", mock_fetch.call_args_list[2].args[1])
        self.assertEqual(mock_exec.call_count, 4)
        self.assertFalse(
            any("INSERT INTO skill_installs" in str(call.args[1]) for call in mock_exec.call_args_list),
            "publish_listing must not auto-install the published skill for system user",
        )

    @patch("app.services.skill_service.execute")
    def test_publish_local_listing_allows_version_without_origin_listing(self, mock_exec):
        from app.services.skill_service import publish_listing

        listing = {
            "listing_id": "l-local",
            "skill_id": "s1",
            "version_id": "v-local",
            "source_type": "local",
        }
        version = {
            "skill_version_id": "v-local",
            "skill_id": "s1",
            "origin_listing_id": None,
            "compatibility_status": "compatible",
            "runtime_mode": "default",
            "runtime_status": None,
            "bundle_status": None,
            "source_ref": None,
            "compatibility_report_json": "{}",
        }
        skill = {"skill_id": "s1", "status": "draft", "archived_at": None}

        with patch("app.services.skill_service.fetch_one", side_effect=self._mock_fetch_one([listing, skill, version])):
            result = publish_listing(MagicMock(), "l-local")

        self.assertEqual(result["status"], "published")
        self.assertFalse(any("INSERT INTO skill_installs" in str(call.args[1]) for call in mock_exec.call_args_list))

    @patch("app.services.skill_service.execute")
    def test_publish_listing_rejects_chart_qc(self, mock_exec):
        """Chart QC skills must not enter production through imported listings."""
        from app.services.skill_service import publish_listing

        listing = {
            "listing_id": "l1", "skill_id": "s1",
            "version_id": None, "latest_imported_version_id": "v1",
        }
        version = {
            "skill_version_id": "v1", "skill_id": "s1",
            "origin_listing_id": "l1",
            "compatibility_status": "compatible",
            "runtime_mode": "default", "runtime_status": None,
            "bundle_status": None,
            "source_ref": "abc123",
            "compatibility_report_json": "{}",
        }
        skill = {
            "skill_id": "s1",
            "status": "draft",
            "archived_at": None,
            "applicable_review_type": "chart_qc_case_review",
            "capability_type": "chart_qc",
        }

        with patch("app.services.skill_service.fetch_one", side_effect=self._mock_fetch_one([listing, skill, version])):
            with self.assertRaises(ValueError) as ctx:
                publish_listing(MagicMock(), "l1")

        self.assertIn("chart_qc_listing_publish_forbidden", str(ctx.exception))
        mock_exec.assert_not_called()

    def test_publish_incompatible_rejected(self):
        """Test 29: publish incompatible → ValueError."""
        from app.services.skill_service import publish_listing

        listing = {"listing_id": "l1", "skill_id": "s1", "latest_imported_version_id": "v1", "source_type": "github"}
        version = {
            "skill_version_id": "v1", "skill_id": "s1",
            "origin_listing_id": "l1",
            "compatibility_status": "incompatible",
        }

        skill = {"skill_id": "s1", "status": "draft", "archived_at": None}
        with patch("app.services.skill_service.fetch_one", side_effect=self._mock_fetch_one([listing, skill, version])):
            with self.assertRaises(ValueError) as ctx:
                publish_listing(MagicMock(), "l1")
            self.assertIn("incompatible", str(ctx.exception))

    def test_publish_wrong_provenance_rejected(self):
        """Test 18a: version from different listing → rejected."""
        from app.services.skill_service import publish_listing

        listing = {"listing_id": "l1", "skill_id": "s1", "latest_imported_version_id": "v1", "source_type": "github"}
        version = {
            "skill_version_id": "v1", "skill_id": "s1",
            "origin_listing_id": "l2",  # wrong listing
            "compatibility_status": "compatible",
        }

        skill = {"skill_id": "s1", "status": "draft", "archived_at": None}
        with patch("app.services.skill_service.fetch_one", side_effect=self._mock_fetch_one([listing, skill, version])):
            with self.assertRaises(ValueError) as ctx:
                publish_listing(MagicMock(), "l1")
            self.assertIn("origin_listing_id", str(ctx.exception))

    def test_publish_deep_agent_not_ready_rejected(self):
        """deep_agent version with runtime_status != 'ready' → rejected."""
        from app.services.skill_service import publish_listing

        listing = {"listing_id": "l1", "skill_id": "s1", "latest_imported_version_id": "v1"}
        version = {
            "skill_version_id": "v1", "skill_id": "s1",
            "origin_listing_id": "l1",
            "compatibility_status": "compatible",
            "runtime_mode": "deep_agent",
            "runtime_status": "failed",
            "bundle_status": None,
        }

        skill = {"skill_id": "s1", "status": "draft", "archived_at": None}
        with patch("app.services.skill_service.fetch_one", side_effect=self._mock_fetch_one([listing, skill, version])):
            with self.assertRaises(ValueError) as ctx:
                publish_listing(MagicMock(), "l1")
            self.assertIn("runtime_status", str(ctx.exception))

    def test_publish_bundle_not_ready_rejected(self):
        """Bundle version with bundle_status='staging' → rejected."""
        from app.services.skill_service import publish_listing

        listing = {"listing_id": "l1", "skill_id": "s1", "latest_imported_version_id": "v1"}
        version = {
            "skill_version_id": "v1", "skill_id": "s1",
            "origin_listing_id": "l1",
            "compatibility_status": "compatible",
            "runtime_mode": "default", "runtime_status": None,
            "bundle_status": "staging",
        }

        skill = {"skill_id": "s1", "status": "draft", "archived_at": None}
        with patch("app.services.skill_service.fetch_one", side_effect=self._mock_fetch_one([listing, skill, version])):
            with self.assertRaises(ValueError) as ctx:
                publish_listing(MagicMock(), "l1")
            self.assertIn("bundle_status", str(ctx.exception))


class TestUnpublishListing(unittest.TestCase):
    @patch("app.services.skill_service.execute")
    def test_unpublish_success(self, mock_exec):
        from app.services.skill_service import unpublish_listing
        listing = {"listing_id": "l1", "status": "published"}
        with patch("app.services.skill_service.fetch_one", return_value=listing):
            result = unpublish_listing(MagicMock(), "l1")
        self.assertEqual(result["status"], "draft")

    def test_unpublish_not_found(self):
        from app.services.skill_service import unpublish_listing
        with patch("app.services.skill_service.fetch_one", return_value=None):
            with self.assertRaises(ValueError):
                unpublish_listing(MagicMock(), "l1")


class TestPublishVersionBlocksImported(unittest.TestCase):
    """Test 4.1: publish_version rejects imported bundles."""

    def test_publish_version_rejects_imported(self):
        from app.services.skill_service import publish_version

        version = {
            "validation_result": "pass",
            "origin_listing_id": "l1",
            "clinical_intent": "",
            "rule_templates_json": "[]",
            "input_schema_json": "{}",
            "runtime_mode": "default",
            "agent_policy_json": None,
        }

        with patch("app.services.skill_service.fetch_one", return_value=version):
            with self.assertRaises(ValueError) as ctx:
                publish_version(MagicMock(), "s1", "v1", None, user_id="author-1")
            self.assertIn("publish", str(ctx.exception).lower())


class TestInstallSkill(unittest.TestCase):
    """Step 6: install tests."""

    def _make_conn(self):
        return MagicMock()

    @patch("app.services.market_service.execute")
    @patch("app.services.market_service.fetch_one")
    def test_install_unpublished_rejected(self, mock_fetch, mock_exec):
        """Test 12: auto_publish=false → install rejected."""
        mock_fetch.return_value = {"listing_id": "l1", "status": "draft", "skill_id": "s1"}
        with self.assertRaises(ValueError) as ctx:
            install_skill(self._make_conn(), "l1")
        self.assertIn("published", str(ctx.exception))

    @patch("app.services.market_service.execute")
    @patch("app.services.market_service.fetch_one")
    def test_install_incompatible_version_rejected(self, mock_fetch, mock_exec):
        """Test 17: incompatible version → install rejected."""
        listing = {"listing_id": "l1", "status": "published", "skill_id": "s1", "version_id": "v1"}
        skill = {"status": "published"}
        version = {
            "skill_version_id": "v1", "skill_id": "s1",
            "is_published": 1,
            "origin_listing_id": "l1",
            "compatibility_status": "incompatible",
            "bundle_status": None,
            "runtime_mode": "default", "runtime_status": None,
        }

        mock_fetch.side_effect = [listing, skill, version, None]
        with self.assertRaises(ValueError) as ctx:
            install_skill(self._make_conn(), "l1", version_id="v1")
        self.assertIn("incompatible", str(ctx.exception))

    @patch("app.services.market_service.execute")
    @patch("app.services.market_service.fetch_one")
    def test_reinstall_same_listing_keeps_existing_pinned_version(self, mock_fetch, mock_exec):
        """Repeated installs on an active row should stay a true no-op."""
        listing = {"listing_id": "l1", "status": "published", "skill_id": "s1", "version_id": "v1"}
        skill = {"status": "published"}
        version = {
            "skill_version_id": "v1", "skill_id": "s1",
            "is_published": 1,
            "origin_listing_id": "l1",
            "compatibility_status": "compatible",
            "bundle_status": None,
            "runtime_mode": "default", "runtime_status": None,
        }
        existing_install = {"install_id": "i-old", "listing_id": "l1"}
        actual_install = {
            "install_id": "i-old",
            "listing_id": "l1",
            "installed_version_id": "v-old",
            "pin_version": True,
            "status": "active",
        }

        mock_fetch.side_effect = [
            listing,
            skill,
            version,
            existing_install,
            None,
            actual_install,
        ]

        result = install_skill(self._make_conn(), "l1", version_id="v1")

        self.assertEqual(result["installed_version_id"], "v-old")
        self.assertTrue(result["pin_version"])
        upsert_sql = mock_fetch.call_args_list[4][0][1]
        self.assertIn("WHERE skill_installs.status <> 'active'", upsert_sql)
        mock_exec.assert_not_called()


class TestSwitchVersion(unittest.TestCase):
    @patch("app.services.market_service.execute")
    @patch("app.services.market_service.fetch_one")
    def test_switch_sets_pin_version(self, mock_fetch, mock_exec):
        """Test 18: switch-version sets pin_version=true so execution honors it."""
        install = {
            "install_id": "i1", "user_id": "system",
            "installed_skill_id": "s1", "listing_id": "l1",
        }
        version = {
            "skill_version_id": "v2", "skill_id": "s1",
            "is_published": 1,
            "origin_listing_id": "l1",
        }
        listing = {"source_type": "manual"}
        result_row = {"install_id": "i1", "installed_version_id": "v2", "pin_version": True}
        mock_fetch.side_effect = [install, version, listing, result_row]
        result = switch_version(self._make_conn(), "i1", "v2")
        # Verify UPDATE SQL includes pin_version = true
        update_call = mock_exec.call_args
        self.assertIn("pin_version", update_call[0][1])

    @patch("app.services.market_service.execute")
    @patch("app.services.market_service.fetch_one")
    def test_switch_to_draft_rejected(self, mock_fetch, mock_exec):
        """Unpublished versions are rejected even when they came from an imported listing."""
        install = {
            "install_id": "i1", "user_id": "system",
            "installed_skill_id": "s1", "listing_id": "l1",
        }
        version = {
            "skill_version_id": "v2", "skill_id": "s1",
            "is_published": 0, "origin_listing_id": "l1",
        }
        mock_fetch.side_effect = [install, version]
        with self.assertRaises(ValueError) as ctx:
            switch_version(self._make_conn(), "i1", "v2")
        self.assertIn("unpublished", str(ctx.exception))

    @patch("app.services.market_service.execute")
    @patch("app.services.market_service.fetch_one")
    def test_switch_wrong_skill_rejected(self, mock_fetch, mock_exec):
        """Test 18b: switch to version of different skill → rejected."""
        install = {
            "install_id": "i1", "user_id": "system",
            "installed_skill_id": "s1", "listing_id": "l1",
        }
        version = {
            "skill_version_id": "v2", "skill_id": "s2",  # different skill
            "is_published": 1,
        }
        mock_fetch.side_effect = [install, version]
        with self.assertRaises(ValueError) as ctx:
            switch_version(self._make_conn(), "i1", "v2")
        self.assertIn("skill", str(ctx.exception))

    @patch("app.services.market_service.execute")
    @patch("app.services.market_service.fetch_one")
    def test_switch_wrong_user_rejected(self, mock_fetch, mock_exec):
        install = {
            "install_id": "i1", "user_id": "user1",
            "installed_skill_id": "s1", "listing_id": "l1",
        }
        mock_fetch.side_effect = [install]
        with self.assertRaises(ValueError) as ctx:
            switch_version(self._make_conn(), "i1", "v2", user_id="user2")
        self.assertIn("user", str(ctx.exception))

    def _make_conn(self):
        return MagicMock()


class TestGitHubRefreshFlows(unittest.TestCase):
    _SKILL_MD = "---\nname: Test Skill\ndescription: Test description\n---\nBody\n"

    def _make_settings(self, uploads_dir: Path) -> MagicMock:
        settings = MagicMock()
        settings.uploads_dir = uploads_dir
        settings.storage_root = uploads_dir
        return settings

    def _make_sources(self) -> dict[str, GitHubSourceConfig]:
        return {
            "official": GitHubSourceConfig(
                source_id="official",
                owner="org",
                repo="repo",
                branch="main",
                path="skills",
            ),
            "beta": GitHubSourceConfig(
                source_id="beta",
                owner="org",
                repo="repo",
                branch="dev",
                path="skills",
            ),
        }

    @patch("app.services.github_import_service.execute")
    @patch("app.services.github_import_service.fetch_one")
    @patch("app.services.github_import_service._get_skill_dir_tree")
    @patch("app.services.github_import_service._download_skill_md")
    @patch("app.services.github_import_service._resolve_branch_sha")
    @patch("app.services.github_import_service._parse_sources")
    @patch("app.core.storage.get_storage")
    @patch("app.services.github_import_service.get_settings")
    def test_refresh_handles_prefixed_source_path(
        self,
        mock_settings,
        mock_get_storage,
        mock_parse_sources,
        mock_resolve,
        mock_download,
        mock_tree,
        mock_fetch,
        mock_exec,
    ):
        """Refresh should not prepend the source prefix twice."""
        mock_parse_sources.return_value = {"official": self._make_sources()["official"]}
        mock_resolve.return_value = "sha-main"
        mock_download.return_value = self._SKILL_MD
        mock_tree.return_value = [{"path": "SKILL.md", "type": "blob", "size": 100}]
        mock_fetch.side_effect = [
            {
                "listing_id": "l1",
                "source_type": "github",
                "source_repo": "org/repo",
                "source_path": "skills/foo",
                "skill_id": "s1",
                "version_id": None,
                "latest_imported_version_id": "v-base",
                "extra_meta_json": json.dumps({"github_source_id": "official"}),
            },
            {"skill_version_id": "v-base", "runtime_mode": "default", "agent_policy_json": None},
            None,
        ]
        mock_get_storage.return_value = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            mock_settings.return_value = self._make_settings(Path(tmpdir))
            from app.services.github_import_service import refresh_from_source

            result = refresh_from_source(MagicMock(), "l1")

        self.assertEqual(result["runtime_mode"], "default")
        self.assertTrue(result["package_id"])
        mock_download.assert_called_once_with("org", "repo", "sha-main", "skills/foo/SKILL.md")
        mock_tree.assert_called_once_with("org", "repo", "sha-main", "skills", "foo")

    @patch("app.services.github_import_service.fetch_one")
    @patch("app.services.github_import_service._parse_sources")
    def test_duplicate_import_rejects_different_source_config(self, mock_parse_sources, mock_fetch):
        """Different source IDs for the same repo/path should not auto-refresh each other."""
        mock_parse_sources.return_value = self._make_sources()
        mock_fetch.return_value = {
            "listing_id": "l1",
            "source_path": "skills/stroke",
            "extra_meta_json": json.dumps({"github_source_id": "official"}),
        }

        from app.services.github_import_service import import_skill_from_github

        with self.assertRaises(ValueError) as ctx:
            import_skill_from_github(MagicMock(), source_id="beta", skill_path="stroke", auto_publish=False)
        self.assertIn("different source configuration", str(ctx.exception))

    @patch("app.services.github_import_service.create_skill_package", return_value="pkg-1")
    @patch(
        "app.services.github_import_service._persist_skill_md_file_entry",
        return_value={"stored_path": "skills/test/SKILL.md", "file_id": "file-1"},
    )
    @patch("app.services.github_import_service.scan_bundle")
    @patch("app.services.github_import_service.execute")
    @patch("app.services.github_import_service.fetch_one", return_value=None)
    @patch("app.services.github_import_service._get_skill_dir_tree")
    @patch("app.services.github_import_service._download_skill_md")
    @patch("app.services.github_import_service._resolve_branch_sha")
    @patch("app.services.github_import_service._parse_sources")
    def test_new_github_import_inserts_skill_visibility_user_param(
        self,
        mock_parse_sources,
        mock_resolve,
        mock_download,
        mock_tree,
        mock_fetch,
        mock_exec,
        mock_scan_bundle,
        mock_persist_skill_md,
        mock_create_package,
    ):
        """New GitHub imports should stage skills as private/user, not system distributed."""
        mock_parse_sources.return_value = {"official": self._make_sources()["official"]}
        mock_resolve.return_value = "sha-main"
        mock_download.return_value = self._SKILL_MD
        mock_tree.return_value = [{"path": "SKILL.md", "type": "blob", "size": 100}]
        mock_scan_bundle.return_value = CompatibilityReport(status="compatible", suggested_runtime_mode="default")

        from app.services.github_import_service import import_skill_from_github

        result = import_skill_from_github(
            MagicMock(),
            source_id="official",
            skill_path="stroke",
            auto_publish=False,
            user_id="author-1",
        )

        self.assertEqual(result["runtime_mode"], "default")
        skill_insert = next(
            call for call in mock_exec.call_args_list
            if "INSERT INTO skills" in call.args[1]
        )
        self.assertIn("visibility_scope", skill_insert.args[1])
        self.assertEqual(skill_insert.args[2][7], "user")

    @patch("app.services.github_import_service.execute")
    @patch("app.services.github_import_service.fetch_one")
    @patch("app.services.github_import_service._get_skill_dir_tree")
    @patch("app.services.github_import_service._download_skill_md")
    @patch("app.services.github_import_service._resolve_branch_sha")
    @patch("app.services.github_import_service._parse_sources")
    @patch("app.services.skill_service._run_deep_agent_preflight")
    @patch("app.core.storage.get_storage")
    @patch("app.services.github_import_service.get_settings")
    def test_refresh_surfaces_failed_preflight(
        self,
        mock_settings,
        mock_get_storage,
        mock_preflight,
        mock_parse_sources,
        mock_resolve,
        mock_download,
        mock_tree,
        mock_fetch,
        mock_exec,
    ):
        """Refresh should return post_commit_error when preflight marks the version failed."""
        mock_parse_sources.return_value = {"official": self._make_sources()["official"]}
        mock_resolve.return_value = "sha-main"
        mock_download.return_value = self._SKILL_MD
        mock_tree.return_value = [{"path": "SKILL.md", "type": "blob", "size": 100}]
        mock_preflight.return_value = ("failed", "missing bindings")
        mock_fetch.side_effect = [
            {
                "listing_id": "l1",
                "source_type": "github",
                "source_repo": "org/repo",
                "source_path": "skills/foo",
                "skill_id": "s1",
                "version_id": None,
                "latest_imported_version_id": "v-base",
                "extra_meta_json": json.dumps({"github_source_id": "official"}),
            },
            None,
            None,
            {"skill_version_id": "v-new"},
        ]
        mock_get_storage.return_value = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            mock_settings.return_value = self._make_settings(Path(tmpdir))
            from app.services.github_import_service import refresh_from_source

            result = refresh_from_source(MagicMock(), "l1", runtime_mode="deep_agent")

        self.assertEqual(result["post_commit_error"], "preflight_failed: missing bindings")

    @patch("app.services.github_import_service.fetch_one")
    @patch("app.services.github_import_service.refresh_from_source")
    @patch("app.services.github_import_service._parse_sources")
    def test_duplicate_import_returns_refresh_post_commit_error(
        self,
        mock_parse_sources,
        mock_refresh,
        mock_fetch,
    ):
        """Duplicate import results should expose refresh post-commit failures."""
        mock_parse_sources.return_value = {"official": self._make_sources()["official"]}
        mock_fetch.side_effect = [
            {
                "listing_id": "l1",
                "source_path": "skills/stroke",
                "extra_meta_json": json.dumps({"github_source_id": "official"}),
            },
            {"skill_id": "s1"},
        ]
        mock_refresh.return_value = {
            "version_id": "v2",
            "package_id": "pkg-refresh",
            "source_ref": "sha2",
            "compatibility_status": "compatible",
            "suggested_runtime_mode": "deep_agent",
            "runtime_mode": "deep_agent",
            "pack_format": "agent_skill_bundle",
            "is_bundle": True,
            "post_commit_error": "preflight_failed: missing bindings",
        }

        from app.services.github_import_service import import_skill_from_github

        result = import_skill_from_github(MagicMock(), source_id="official", skill_path="stroke", auto_publish=False)

        self.assertEqual(result["post_commit_error"], "preflight_failed: missing bindings")
        self.assertEqual(result["package_id"], "pkg-refresh")

    @patch("app.services.skill_service._run_deep_agent_preflight",
           return_value=("ready", None))
    @patch("app.services.github_import_service.get_settings")
    @patch("app.core.storage.get_storage")
    @patch("app.services.github_import_service._parse_sources")
    @patch("app.services.github_import_service._resolve_branch_sha")
    @patch("app.services.github_import_service._download_skill_md")
    @patch("app.services.github_import_service._get_skill_dir_tree")
    @patch("app.services.github_import_service._download_file_raw")
    @patch("app.services.github_import_service.scan_bundle")
    @patch("app.services.github_import_service.fetch_one")
    @patch("app.services.github_import_service.execute")
    def test_refresh_scans_js_scripts(
        self, mock_exec, mock_fetch, mock_scan_bundle, mock_download_raw,
        mock_tree, mock_download_md, mock_resolve,
        mock_parse_sources, mock_get_storage, mock_settings, mock_preflight,
    ):
        """Refresh path should pass .mjs script contents to scan_bundle()."""
        mock_parse_sources.return_value = {"official": self._make_sources()["official"]}
        mock_resolve.return_value = "sha-main"
        mock_download_md.return_value = self._SKILL_MD
        mock_tree.return_value = [
            {"path": "SKILL.md", "type": "blob", "size": 100, "full_path": "skills/foo/SKILL.md"},
            {"path": "scripts/run.mjs", "type": "blob", "size": 200, "sha": "abc",
             "full_path": "skills/foo/scripts/run.mjs"},
        ]
        js_content = b"import fs from 'fs';\nconsole.log('ok');"
        mock_download_raw.return_value = js_content
        mock_scan_bundle.return_value = CompatibilityReport(
            status="compatible", suggested_runtime_mode="deep_agent",
        )
        mock_fetch.side_effect = [
            {
                "listing_id": "l1", "source_type": "github",
                "source_repo": "org/repo", "source_path": "skills/foo",
                "skill_id": "s1", "version_id": None,
                "latest_imported_version_id": "v-base",
                "extra_meta_json": json.dumps({"github_source_id": "official"}),
            },
            {"skill_version_id": "v-base", "runtime_mode": "deep_agent",
             "agent_policy_json": '{"allow_code_execution":true,"max_steps":12,"sandbox_image":"skill-runtime:latest"}'},
            None,
            {"skill_version_id": "v-new", "runtime_mode": "deep_agent",
             "agent_policy_json": '{"allow_code_execution":true,"max_steps":12,"sandbox_image":"skill-runtime:latest"}',
             "bundle_root_path": None},
        ]
        mock_get_storage.return_value = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            mock_settings.return_value = self._make_settings(Path(tmpdir))
            from app.services.github_import_service import refresh_from_source
            result = refresh_from_source(MagicMock(), "l1")

        self.assertNotIn("post_commit_error", result,
                         "refresh should complete without post_commit_error on happy path")
        self.assertTrue(result["package_id"])

        mock_scan_bundle.assert_called_once()
        call_kwargs = mock_scan_bundle.call_args
        script_contents = call_kwargs.kwargs.get("script_contents") or (
            call_kwargs[1].get("script_contents") if len(call_kwargs) > 1 else {}
        )
        if not script_contents and len(call_kwargs.args) >= 3:
            script_contents = call_kwargs.args[2]
        self.assertIn("scripts/run.mjs", script_contents or {},
                      "refresh must pass .mjs content to scan_bundle for scanning")


class TestListingCRUDProtection(unittest.TestCase):
    """Step 7: CRUD protection tests."""

    @patch("app.services.market_service.fetch_one")
    def test_create_github_listing_blocked(self, mock_fetch):
        """GitHub listings must be created via import."""
        mock_fetch.return_value = {"skill_id": "s1", "skill_name": "Test"}
        with self.assertRaises(ValueError) as ctx:
            create_listing(MagicMock(), {"skill_id": "s1", "source_type": "github"})
        self.assertIn("import-from-github", str(ctx.exception))

    @patch("app.services.market_service.fetch_one")
    def test_update_github_listing_blocks_protected_fields(self, mock_fetch):
        """PATCH on github listing blocks status/version_id changes."""
        mock_fetch.return_value = {
            "listing_id": "l1", "source_type": "github",
            "status": "draft",
        }
        with self.assertRaises(ValueError) as ctx:
            update_listing(MagicMock(), "l1", {"status": "published"})
        self.assertIn("publish", str(ctx.exception))

    @patch("app.services.market_service.fetch_one")
    def test_update_listing_blocks_direct_publish_for_local_listing(self, mock_fetch):
        mock_fetch.return_value = {
            "listing_id": "l1", "source_type": "local",
            "status": "draft",
        }
        with self.assertRaises(ValueError) as ctx:
            update_listing(MagicMock(), "l1", {"status": "published"})
        self.assertIn("publish", str(ctx.exception))

    @patch("app.services.market_service.fetch_one")
    def test_update_listing_blocks_version_patch_for_local_listing(self, mock_fetch):
        mock_fetch.return_value = {
            "listing_id": "l1", "source_type": "local",
            "status": "published",
            "version_id": "v1",
        }
        with self.assertRaises(ValueError) as ctx:
            update_listing(MagicMock(), "l1", {"version_id": "v2"})
        self.assertIn("publish", str(ctx.exception))

    @patch("app.services.market_service.execute")
    @patch("app.services.market_service.fetch_one")
    def test_update_github_listing_allows_display_fields(self, mock_fetch, mock_exec):
        """PATCH on github listing allows display_name changes."""
        existing = {
            "listing_id": "l1", "source_type": "github",
            "status": "draft",
        }
        updated = {**existing, "display_name": "New Name"}
        mock_fetch.side_effect = [existing, updated]
        result = update_listing(MagicMock(), "l1", {"display_name": "New Name"})
        self.assertEqual(result["display_name"], "New Name")


# Import here to allow patch decorators to work with the correct module path
from app.services.market_service import (
    create_listing,
    install_skill,
    switch_version,
    update_listing,
)


if __name__ == "__main__":
    unittest.main()
