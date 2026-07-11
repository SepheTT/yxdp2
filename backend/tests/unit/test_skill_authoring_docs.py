from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.github_import_service import IMPORT_POLICY_DEFAULTS, IMPORT_POLICY_OVERRIDABLE
from app.services.tool_runtime.tool_authority import SUPPORTED_TOOL_RUNTIME_HOST_TOOLS


ROOT = Path(__file__).resolve().parents[3]
DOC_DIR = ROOT / "docs" / "skill-authoring"


def _non_comment_lines(content: str, *, skip_hash_comments: bool) -> list[str]:
    return [
        line
        for line in content.splitlines()
        if line.strip() and not (skip_hash_comments and line.lstrip().startswith("#"))
    ]


def _anchor_symbol_resolves(path: Path, symbol: str) -> bool:
    content = path.read_text(encoding="utf-8", errors="ignore")
    lines = _non_comment_lines(content, skip_hash_comments=path.suffix == ".py")

    def _contains_symbol() -> bool:
        return any(symbol in line for line in lines)

    if path.suffix != ".py":
        return _contains_symbol()

    if symbol.endswith("()"):
        name = symbol[:-2]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            return any(re.match(rf"\s*def\s+{re.escape(name)}\s*\(", line) for line in lines)
        return _contains_symbol()

    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", symbol):
        return _contains_symbol()

    definition_patterns = [
        rf"\s*def\s+{re.escape(symbol)}\s*\(",
        rf"\s*class\s+{re.escape(symbol)}\b",
        rf"\s*{re.escape(symbol)}\s*(?::[^=]+)?=",
    ]
    if any(any(re.match(pattern, line) for line in lines) for pattern in definition_patterns):
        return True

    # Some anchors intentionally point to call sites in scripts. Keep those
    # stronger than a whole-file substring by requiring executable-looking code.
    call_or_import_patterns = [
        rf"\b{re.escape(symbol)}\s*\(",
        rf"\bimport\b.*\b{re.escape(symbol)}\b",
        rf"\bfrom\b.*\bimport\b.*\b{re.escape(symbol)}\b",
    ]
    return any(any(re.search(pattern, line) for line in lines) for pattern in call_or_import_patterns)


def _load_capabilities() -> dict:
    text = (DOC_DIR / "CAPABILITIES.md").read_text(encoding="utf-8")
    marker = "<!-- skill-authoring-capabilities-json -->"
    start = text.index(marker)
    match = re.search(r"```json\n(.*?)\n```", text[start:], flags=re.DOTALL)
    if not match:
        raise AssertionError("CAPABILITIES.md is missing its machine-readable JSON block")
    return json.loads(match.group(1))


def _load_ecl_retirement_matrix() -> dict:
    text = (DOC_DIR / "ECL_RETIREMENT_MATRIX.md").read_text(encoding="utf-8")
    marker = "<!-- ecl-retirement-matrix-json -->"
    start = text.index(marker)
    match = re.search(r"```json\n(.*?)\n```", text[start:], flags=re.DOTALL)
    if not match:
        raise AssertionError("ECL_RETIREMENT_MATRIX.md is missing its machine-readable JSON block")
    return json.loads(match.group(1))


class TestSkillAuthoringDocs(unittest.TestCase):
    def test_ledger_is_parseable_and_ids_are_unique(self):
        ledger = json.loads((DOC_DIR / "ledger.yaml").read_text(encoding="utf-8"))

        self.assertEqual(ledger["schema_version"], "skill_authoring_ledger_v1")
        ids = [item["id"] for item in ledger["items"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_capability_catalog_uses_only_declared_status_and_recommendation_values(self):
        catalog = _load_capabilities()
        statuses = set(catalog["status_values"])
        recommendations = set(catalog["recommendation_values"])

        for capability in catalog["capabilities"]:
            self.assertIn(capability["status"], statuses, capability["id"])
            self.assertIn(capability["recommendation"], recommendations, capability["id"])

    def test_capability_code_anchors_resolve_by_symbol_not_line_number(self):
        catalog = _load_capabilities()

        for capability in catalog["capabilities"]:
            for anchor in capability.get("anchors", []):
                self.assertIn("file", anchor, capability["id"])
                self.assertIn("symbol", anchor, capability["id"])
                self.assertNotRegex(anchor["file"], r":\d+$")
                path = ROOT / anchor["file"]
                self.assertTrue(path.exists(), f"{capability['id']} anchor file missing: {path}")
                self.assertTrue(
                    _anchor_symbol_resolves(path, anchor["symbol"]),
                    f"{capability['id']} anchor symbol missing: {anchor['symbol']} in {anchor['file']}",
                )

    def test_documented_host_tools_do_not_exceed_runtime_authority(self):
        catalog = _load_capabilities()
        documented = {
            capability["host_tool"]
            for capability in catalog["capabilities"]
            if "host_tool" in capability
        }

        self.assertTrue(documented)
        self.assertLessEqual(documented, set(SUPPORTED_TOOL_RUNTIME_HOST_TOOLS))

    def test_runtime_files_contract_is_code_anchored_and_not_future_needed(self):
        catalog = _load_capabilities()
        capability = next(
            item for item in catalog["capabilities"]
            if item["id"] == "runtime_files_tool_runtime_v1"
        )

        self.assertEqual(capability["status"], "runtime_supported_undemonstrated")
        self.assertEqual(capability["recommendation"], "conditional")
        symbols = {anchor["symbol"] for anchor in capability["anchors"]}
        self.assertIn("_resolve_runtime_files_with_warnings", symbols)
        self.assertIn("stage_input_files", symbols)
        self.assertIn("_build_tool_runtime_prompt", symbols)

    def test_search_kb_token_path_is_observed_with_stage1_caveats(self):
        catalog = _load_capabilities()
        by_id = {item["id"]: item for item in catalog["capabilities"]}

        self.assertEqual(
            by_id["search_skill_kb"]["status"],
            "observed_working",
        )
        self.assertEqual(
            by_id["search_skill_kb"]["recommendation"],
            "architecture_preferred_needs_example",
        )
        self.assertEqual(
            by_id["evidence_token"]["status"],
            "observed_working",
        )
        self.assertEqual(
            by_id["evidence_token"]["recommendation"],
            "architecture_preferred_needs_example",
        )
        self.assertIn("Stage 1 local smoke", by_id["search_skill_kb"]["caveat"])
        self.assertIn("not a production default", by_id["search_skill_kb"]["caveat"])
        self.assertIn("not a medical-correctness proof", by_id["search_skill_kb"]["caveat"])
        self.assertIn("tokenized result.json evidence only", by_id["evidence_token"]["caveat"])
        self.assertIn("production default status still requires", by_id["evidence_token"]["caveat"])
        self.assertIn("production-backed PPI KB path", by_id["ppi_bundle_local_assets"]["caveat"])

    def test_runtime_files_doc_states_core_boundaries(self):
        text = (DOC_DIR / "RUNTIME_FILES.md").read_text(encoding="utf-8")

        self.assertIn("`/input` is read-only", text)
        self.assertIn("/work", text)
        self.assertIn("/output", text)
        self.assertIn("not platform KB evidence", text)
        self.assertIn("_resolve_runtime_files_with_warnings", text)

    def test_runtime_files_lifecycle_smoke_is_anchored_to_code(self):
        text = (DOC_DIR / "RUNTIME_FILES.md").read_text(encoding="utf-8")
        readme = (DOC_DIR / "README.md").read_text(encoding="utf-8")

        self.assertIn("Programmatic input_files smoke", text)
        self.assertIn("input_files", text)
        self.assertIn("/input", text)
        self.assertIn("runtime_status=ready", text)
        self.assertIn('list_files(path="/input")', text)
        self.assertIn("launch_contract", text)
        self.assertIn("Programmatic input_files smoke", readme)
        self.assertIn("RUNTIME_FILES.md", readme)

        anchors = [
            ("backend/app/services/local_skill_package_service.py", "import_local_skill_package"),
            ("backend/app/services/local_skill_package_service.py", "materialize_local_skill_package"),
            ("backend/app/services/upload_service.py", "save_uploaded_files"),
            ("backend/app/services/general_task_service.py", "run_skill_sync"),
            ("backend/app/services/launch_input_validator.py", "validate_launch_input_files"),
            ("backend/app/api/v1/skills.py", "import_local_package"),
            ("backend/app/api/v1/skills.py", "materialize_skill_package_item"),
            ("backend/app/api/v1/files.py", "upload_files"),
        ]
        for rel_path, symbol in anchors:
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, text)
                self.assertTrue(
                    _anchor_symbol_resolves(ROOT / rel_path, symbol),
                    f"runtime-file lifecycle symbol missing: {symbol} in {rel_path}",
                )

    def test_skill_pkg_reference_maps_runtime_consumed_vs_static_fields(self):
        text = (DOC_DIR / "SKILL_PKG_REFERENCE.md").read_text(encoding="utf-8")
        readme = (DOC_DIR / "README.md").read_text(encoding="utf-8")

        self.assertIn("SKILL_PKG_REFERENCE.md", readme)
        self.assertIn("Package-classification control", text)
        self.assertIn("suggested_runtime_mode", text)
        self.assertIn("suggested_execution_protocol", text)
        self.assertIn("tool_runtime_tools_json", text)
        self.assertIn("SUPPORTED_TOOL_RUNTIME_HOST_TOOLS", text)
        self.assertIn("agent_policy.max_steps", text)
        self.assertIn("agent_policy.timeout_seconds", text)
        self.assertIn("agent_policy.sandbox_image", text)
        self.assertIn("network_enabled", text)
        self.assertIn("Server-owned", text)
        self.assertIn("launch_contract", text)
        self.assertIn("launch_contract_json", text)
        self.assertIn("validate_launch_input_files", text)
        self.assertIn("output_artifact_contract", text)
        self.assertIn("normalize_output_artifact_contract", text)
        self.assertIn("_assert_required_output_artifacts", text)
        self.assertIn("publish_version", text)
        self.assertIn("infer_launch_contract", text)
        self.assertIn("skill.skill_code", text)
        self.assertIn("Static/validator fact", text)
        self.assertIn("validator/evaluator reads a field -> static authoring signal", text)
        self.assertIn("materialize/publish/runtime reads a field -> runtime or lifecycle behavior", text)

        anchors = [
            ("backend/app/services/output_artifact_contract_service.py", "normalize_output_artifact_contract"),
            ("backend/app/services/output_artifact_contract_service.py", "missing_required_artifacts"),
            ("backend/app/services/general_task_service.py", "_assert_required_output_artifacts"),
        ]
        for rel_path, symbol in anchors:
            with self.subTest(symbol=symbol):
                self.assertTrue(
                    _anchor_symbol_resolves(ROOT / rel_path, symbol),
                    f"skill package reference symbol missing: {symbol} in {rel_path}",
                )

    def test_skill_pkg_reference_agent_policy_claims_match_code_authority(self):
        self.assertLessEqual({"max_steps", "timeout_seconds"}, set(IMPORT_POLICY_OVERRIDABLE))
        self.assertIn("sandbox_image", IMPORT_POLICY_DEFAULTS)
        self.assertIn("allowed_paths", IMPORT_POLICY_DEFAULTS)
        self.assertIn("allow_code_execution", IMPORT_POLICY_DEFAULTS)

        author_controlled = set(IMPORT_POLICY_OVERRIDABLE)
        for locked_field in (
            "sandbox_image",
            "allowed_paths",
            "allow_code_execution",
            "network_enabled",
        ):
            self.assertNotIn(locked_field, author_controlled)

    def test_chart_qc_authoring_family_is_not_ppi_deep_agent_pattern(self):
        text = (DOC_DIR / "CHART_QC_AUTHORING.md").read_text(encoding="utf-8")
        catalog = _load_capabilities()
        capability = next(
            item for item in catalog["capabilities"]
            if item["id"] == "chart_qc_authoring_contract"
        )

        self.assertEqual(capability["status"], "runtime_supported_undemonstrated")
        self.assertEqual(capability["recommendation"], "conditional")
        self.assertIn("clinical_method_bundle", text)
        self.assertIn("section_schema", text)
        self.assertIn("facts_contract", text)
        self.assertIn("report_template", text)
        self.assertIn("not the recommended starting point", text)
        self.assertIn("Do not start with `tool_runtime_tools: [\"search_skill_kb\"]`", text)

    def test_ecl_retirement_matrix_keeps_semantic_risks_out_of_harness_claims(self):
        matrix = _load_ecl_retirement_matrix()
        rows = {row["risk_id"]: row for row in matrix["rows"]}

        self.assertEqual(matrix["global_decision"], "keep_ecl_available")
        self.assertEqual(
            rows["forged_quote_or_ref"]["decision"],
            "retire_ecl_quote_ref_checks_only_for_tokenized_result_json_path",
        )
        self.assertEqual(
            rows["required_work_not_done"]["harness_native_coverage"],
            "partial_observe_only",
        )
        self.assertIn("observe-only", rows["required_work_not_done"]["remaining_gap"])
        self.assertEqual(
            rows["evidence_semantically_not_supporting_conclusion"]["decision"],
            "keep_ecl_verifier_or_build_non_ecl_semantic_replacement",
        )
        self.assertEqual(rows["finding_without_evidence"]["harness_native_coverage"], "not_covered")


class TestRepoEntryFactualCorrections(unittest.TestCase):
    """Guard tests for tasks/repo-entry-factual-corrections-plan-2026-07-11.md.

    CLAUDE.md / AGENTS.md are the highest-priority fact entry points for strong
    models. These tests pin two corrections and prevent regression to the old
    absolutized wording that was falsified against runtime code.
    """

    ENTRY_FILES = (ROOT / "CLAUDE.md", ROOT / "AGENTS.md")

    def _entry_contents(self) -> list[tuple[Path, str]]:
        return [(path, path.read_text(encoding="utf-8")) for path in self.ENTRY_FILES]

    def test_old_absolutized_evidence_and_audit_claims_are_gone(self) -> None:
        banned = (
            "Enforced in `apply_guardrails` and `bind_evidence`",
            "required on every workflow run",
        )
        for path, content in self._entry_contents():
            for phrase in banned:
                self.assertNotIn(
                    phrase,
                    content,
                    f"{path.name} still contains falsified absolutized claim: {phrase!r}",
                )

    def test_runtime_specific_evidence_and_audit_wording_present_in_both(self) -> None:
        required = (
            "Evidence enforcement is runtime-specific",
            "Audit metadata is runtime- and lifecycle-specific",
        )
        for path, content in self._entry_contents():
            for phrase in required:
                self.assertIn(
                    phrase,
                    content,
                    f"{path.name} is missing corrected wording: {phrase!r}",
                )

    def test_corrected_wording_identical_across_entry_files(self) -> None:
        def _extract(content: str, marker: str) -> str:
            for line in content.splitlines():
                if marker in line:
                    return line.strip()
            return ""

        markers = (
            "Evidence enforcement is runtime-specific",
            "Audit metadata is runtime- and lifecycle-specific",
        )
        claude = (self.ENTRY_FILES[0]).read_text(encoding="utf-8")
        agents = (self.ENTRY_FILES[1]).read_text(encoding="utf-8")
        for marker in markers:
            self.assertEqual(
                _extract(claude, marker),
                _extract(agents, marker),
                f"corrected line for {marker!r} diverges between CLAUDE.md and AGENTS.md",
            )

    def test_agents_md_unique_ops_and_safety_sections_intact(self) -> None:
        content = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        required = (
            "start-local-stack",
            "Colima",
            "chart_qc_0603",
            "storage/dev-processes",
            "Chart-QC Flow Validation",
        )
        for phrase in required:
            self.assertIn(
                phrase,
                content,
                f"AGENTS.md unique ops/safety content lost: {phrase!r}",
            )


class TestSkillAuthoringEntryProtocol(unittest.TestCase):
    """Guard tests for tasks/skill-authoring-minimal-loop-plan-2026-07-11.md PR-A.

    L1 protocol + L2 thin source index + entry triggers. L2 must stay a
    navigation table (owners/queries/failure semantics), never a status
    mirror; these tests keep its anchors, routes and flags resolvable.
    """

    PROTOCOL = DOC_DIR / "SKILL_CREATION_PROTOCOL.md"
    SOURCES = DOC_DIR / "SKILL_CAPABILITY_SOURCES.md"
    README = DOC_DIR / "README.md"
    CAPS = DOC_DIR / "CAPABILITIES.md"
    ENTRY_FILES = (ROOT / "CLAUDE.md", ROOT / "AGENTS.md")

    def test_entry_files_contain_skill_authoring_trigger_before_commands(self) -> None:
        for path in self.ENTRY_FILES:
            content = path.read_text(encoding="utf-8")
            self.assertEqual(
                content.count("### Skill Authoring"),
                1,
                f"{path.name}: trigger section must appear exactly once",
            )
            self.assertIn("docs/skill-authoring/SKILL_CREATION_PROTOCOL.md", content)
            trigger_at = content.index("### Skill Authoring")
            # Must sit after the Priority docs block and before Commands, i.e. in
            # the header region a model reads before any operating instructions.
            self.assertLess(
                content.index("Priority docs"),
                trigger_at,
                f"{path.name}: trigger must appear after Priority docs",
            )
            self.assertLess(
                trigger_at,
                content.index("## Commands"),
                f"{path.name}: trigger must appear before Commands",
            )

    def test_protocol_contains_discipline_sentences(self) -> None:
        content = self.PROTOCOL.read_text(encoding="utf-8")
        for phrase in (
            "未确认前不得进入实现",
            "报告为缺口",
            "接线方案",
        ):
            self.assertIn(phrase, content, f"protocol missing discipline phrase: {phrase!r}")

    def test_protocol_requires_evidence_for_negative_and_conflict_claims(self) -> None:
        """Guard the principle added after PR-B round-1 KB-3 failures.

        Strong models still made unsupported *negative*/exclusionary platform
        claims (no gate exists / must build new / conflicts with X) despite
        reading code. This sentence must not be deleted or weakened: it must
        keep requiring live evidence for affirmative, negative AND conflict
        claims, and mandate an `unverified` marker when unconfirmed.
        """
        content = self.PROTOCOL.read_text(encoding="utf-8")
        for phrase in (
            "肯定、否定和冲突性断言",
            "现场 owner、调用点或 API 证据",
            "unverified",
            "排他性结论",
        ):
            self.assertIn(
                phrase,
                content,
                f"protocol missing evidence-for-negative-claims guard: {phrase!r}",
            )

    def test_readme_links_protocol_and_sources_before_family_start_here(self) -> None:
        content = self.README.read_text(encoding="utf-8")
        self.assertIn("SKILL_CREATION_PROTOCOL.md", content)
        self.assertIn("SKILL_CAPABILITY_SOURCES.md", content)
        self.assertIn("Start Here (tool_runtime_v1 family)", content)
        self.assertLess(
            content.index("SKILL_CREATION_PROTOCOL.md"),
            content.index("Start Here (tool_runtime_v1 family)"),
            "global protocol links must precede family-specific Start Here",
        )

    def test_capabilities_header_scoped_as_partial_family_checkpoint(self) -> None:
        content = self.CAPS.read_text(encoding="utf-8")
        head = "\n".join(content.splitlines()[:30])
        self.assertIn("checkpoint", head.lower())
        self.assertIn("不是全平台能力事实源", head)

    # --- L2 anchor / route / flag resolution -------------------------------

    def _sources_tokens(self) -> list[str]:
        content = self.SOURCES.read_text(encoding="utf-8")
        return re.findall(r"`([^`]+)`", content)

    def test_sources_owner_paths_and_symbols_resolve(self) -> None:
        known_roots = ("backend/", "docs/", "storage/", "scripts/", "frontend/")
        for token in self._sources_tokens():
            if token.startswith(("GET ", "POST ", "PUT ", "DELETE ")):
                continue
            if token.startswith(".claude/"):
                # local dev workflow files may be absent from version control
                continue
            if ":" in token and token.split(":", 1)[0].endswith(".py"):
                rel, symbol = token.split(":", 1)
                path = ROOT / rel
                self.assertTrue(path.is_file(), f"L2 owner file missing: {rel}")
                self.assertTrue(
                    _anchor_symbol_resolves(path, symbol),
                    f"L2 owner symbol does not resolve: {token}",
                )
            elif token.startswith(known_roots):
                self.assertTrue((ROOT / token).exists(), f"L2 path missing: {token}")

    def test_sources_feature_flags_exist_in_config(self) -> None:
        config = (ROOT / "backend/app/core/config.py").read_text(encoding="utf-8")
        flags = [t for t in self._sources_tokens() if t.startswith("feature_")]
        self.assertTrue(flags, "L2 must document its feature-flag failure semantics")
        for flag in flags:
            self.assertIn(flag, config, f"L2 references unknown feature flag: {flag}")

    def test_sources_api_paths_are_registered_routes(self) -> None:
        api_dir = ROOT / "backend/app/api/v1"
        routes: set[tuple[str, str]] = set()
        for f in api_dir.glob("*.py"):
            src = f.read_text(encoding="utf-8", errors="ignore")
            prefix = ""
            m = re.search(r"APIRouter\(([^)]*)\)", src)
            if m:
                pm = re.search(r'prefix="([^"]*)"', m.group(1))
                if pm:
                    prefix = pm.group(1)
            for dm in re.finditer(r'@router\.(get|post|put|delete|patch)\(\s*"([^"]*)"', src):
                routes.add((dm.group(1).upper(), "/api/v1" + prefix + dm.group(2)))
        content = self.SOURCES.read_text(encoding="utf-8")
        documented = re.findall(r"`(GET|POST|PUT|DELETE)\s+(/api/v1[^`\s]*)`", content)
        self.assertTrue(documented, "L2 must document API query paths")
        for method, path in documented:
            self.assertIn(
                (method, path),
                routes,
                f"L2 documents unregistered API route: {method} {path}",
            )

    def test_sources_doc_declares_navigation_not_mirror(self) -> None:
        content = self.SOURCES.read_text(encoding="utf-8")
        self.assertIn("不是能力事实镜像", content)


if __name__ == "__main__":
    unittest.main()
