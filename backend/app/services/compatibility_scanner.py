"""Compatibility scanner for external skill bundles.

Pure-function module — no DB or I/O dependencies.
Scans SKILL.md frontmatter + directory tree + optional script contents
to determine runtime compatibility and security posture.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional


# ─── Constants ───────────────────────────────────────────────────────

MAX_SINGLE_FILE_BYTES = 10 * 1024 * 1024   # 10 MB
MAX_BUNDLE_TOTAL_BYTES = 50 * 1024 * 1024   # 50 MB

# Packages considered safe in the sandbox runtime image
ALLOWED_PACKAGES = frozenset({
    "os", "sys", "re", "json", "csv", "math", "datetime", "pathlib",
    "collections", "itertools", "functools", "typing", "dataclasses",
    "io", "copy", "string", "textwrap", "logging", "argparse",
    "hashlib", "base64", "uuid", "time", "enum", "abc",
    "yaml", "pyyaml",
    "pandas", "numpy",
})

# Dangerous calls that indicate host escape / network access
DANGEROUS_CALL_PATTERNS = re.compile(
    r"\b(?:subprocess|os\.system|os\.popen|os\.exec\w*"
    r"|socket\b|urllib|requests\b|httpx\b|aiohttp\b"
    r"|pip\b|pip3\b|apt\b|yum\b|apk\b"
    r"|shutil\.rmtree)"
)

# Frontmatter keys that signal runtime network requirement.
# Only match explicit capability declarations, not metadata URLs like
# homepage: https://... or docs_url: which don't imply runtime access.
NETWORK_KEYWORDS = frozenset({
    "network_access", "internet_access", "api_endpoint", "external_api",
    "requires_network", "webhook",
})

# Frontmatter keys that signal dynamic dependency installation
DYNAMIC_INSTALL_KEYWORDS = frozenset({
    "pip install", "apt install", "npm install",
    "requirements.txt", "install_dependencies",
})

BUNDLE_DIRS = frozenset({"scripts", "references", "assets"})


# ─── Report Dataclass ───────────────────────────────────────────────

@dataclass
class CompatibilityReport:
    status: str = "compatible"  # compatible | compatible_with_warnings | incompatible
    suggested_runtime_mode: str = "default"  # default | deep_agent
    required_capabilities: List[str] = field(default_factory=list)
    unsupported_capabilities: List[str] = field(default_factory=list)
    required_dependencies: List[str] = field(default_factory=list)
    missing_dependencies: List[str] = field(default_factory=list)
    network_requirement: bool = False
    notes: List[str] = field(default_factory=list)
    bundle_manifest: Dict[str, int] = field(default_factory=dict)


# ─── Core Scan ───────────────────────────────────────────────────────

def scan_bundle(
    skill_md_content: str,
    tree_entries: List[dict],
    script_contents: Optional[Dict[str, str]] = None,
) -> CompatibilityReport:
    """Scan a skill bundle for compatibility.

    Args:
        skill_md_content: Raw text of SKILL.md (including frontmatter).
        tree_entries: List of dicts with keys ``path`` (str), ``type`` (str),
                      and ``size`` (int, bytes). Paths are relative to the
                      skill directory root.
        script_contents: Optional mapping of script relative paths to their
                         source code. When provided, enables content-aware
                         scanning (import checking, dangerous call detection).
                         When empty/None, only tree-level heuristics are used.

    Returns:
        CompatibilityReport with status, suggested runtime mode, and notes.
    """
    if script_contents is None:
        script_contents = {}

    report = CompatibilityReport()

    # ── Build manifest & size checks ─────────────────────────────────
    total_size = 0
    for entry in tree_entries:
        if entry.get("type") == "blob":
            size = entry.get("size", 0)
            path = entry.get("path", "")
            report.bundle_manifest[path] = size
            total_size += size

            if size > MAX_SINGLE_FILE_BYTES:
                report.status = "incompatible"
                report.unsupported_capabilities.append("oversized_file")
                report.notes.append(
                    f"File '{path}' exceeds 10 MB limit ({size / 1024 / 1024:.1f} MB)"
                )

    if total_size > MAX_BUNDLE_TOTAL_BYTES:
        report.status = "incompatible"
        report.unsupported_capabilities.append("oversized_bundle")
        report.notes.append(
            f"Bundle total size exceeds 50 MB limit ({total_size / 1024 / 1024:.1f} MB)"
        )

    # ── Detect bundle directories ────────────────────────────────────
    has_scripts = False
    has_references = False
    has_assets = False

    for entry in tree_entries:
        path = entry.get("path", "")
        parts = path.split("/")
        top_dir = parts[0] if len(parts) > 1 else ""
        if top_dir == "scripts":
            has_scripts = True
        elif top_dir == "references":
            has_references = True
        elif top_dir == "assets":
            has_assets = True

    # ── Frontmatter analysis ─────────────────────────────────────────
    # Network and install keywords are only checked in frontmatter (not body),
    # because documentation text often contains URLs/references that don't
    # indicate runtime network access.
    frontmatter_text = _extract_frontmatter(skill_md_content)
    lower_fm = frontmatter_text.lower()
    lower_body = skill_md_content.lower()  # used for execution markers only

    # Network requirement (frontmatter only)
    for kw in NETWORK_KEYWORDS:
        if kw in lower_fm:
            report.network_requirement = True
            report.status = "incompatible"
            report.unsupported_capabilities.append("network_access")
            report.notes.append(f"Network/API access detected in frontmatter (keyword: '{kw}')")
            break

    # Dynamic dependency installation (frontmatter only)
    for kw in DYNAMIC_INSTALL_KEYWORDS:
        if kw in lower_fm:
            report.status = "incompatible"
            report.unsupported_capabilities.append("dynamic_install")
            report.notes.append(
                f"Dynamic dependency installation detected in frontmatter (keyword: '{kw}')"
            )
            break

    # execution_profile = medical_strict
    if "medical_strict" in lower_fm:
        report.status = "incompatible"
        report.unsupported_capabilities.append("medical_strict")
        report.notes.append(
            "execution_profile=medical_strict is not supported for external bundles"
        )

    # Explicit execution requirement in body
    execution_markers = ["```bash", "```shell", "```sh", "run:", "execute:"]
    has_execution_requirement = any(m in lower_body for m in execution_markers)

    # ── Scripts static scan (content-aware) ──────────────────────────
    if script_contents:
        for script_path, content in script_contents.items():
            report.required_capabilities.append(f"script:{script_path}")
            issues = _scan_script(script_path, content)
            if issues:
                report.status = "incompatible"
                report.unsupported_capabilities.extend(issues)
                for issue in issues:
                    report.notes.append(
                        f"Script '{script_path}': {issue}"
                    )

    # ── Runtime mode suggestion ──────────────────────────────────────
    if has_scripts or has_execution_requirement:
        report.suggested_runtime_mode = "deep_agent"
        report.required_capabilities.append("code_execution")
    elif has_references or has_assets:
        report.suggested_runtime_mode = "deep_agent"
        report.required_capabilities.append("bundle_mount")
    else:
        report.suggested_runtime_mode = "default"

    # ── Warnings for non-blocking issues ─────────────────────────────
    if report.status == "compatible" and (has_references or has_assets) and not has_scripts:
        # Bundle resources exist but no scripts — might just be reference material
        if not has_execution_requirement:
            report.status = "compatible_with_warnings"
            report.notes.append(
                "Bundle contains references/assets but no scripts. "
                "These files will be mounted read-only in deep_agent mode."
            )

    return report


def validate_runtime_override(
    suggested: str,
    requested: Optional[str],
) -> str:
    """Validate a user-requested runtime mode override.

    Rules:
    - None → use suggested
    - default → deep_agent: allowed (upgrade)
    - deep_agent → default: rejected (downgrade)

    Returns:
        The effective runtime mode.

    Raises:
        ValueError: if attempting to downgrade from deep_agent to default.
    """
    _VALID_MODES = {"default", "deep_agent"}

    if requested is None:
        return suggested

    if requested not in _VALID_MODES:
        raise ValueError(
            f"Unknown runtime_mode '{requested}'. Must be one of: {', '.join(sorted(_VALID_MODES))}"
        )

    if requested == suggested:
        return requested

    # Upgrade: default → deep_agent is always allowed
    if suggested == "default" and requested == "deep_agent":
        return "deep_agent"

    # Downgrade: deep_agent → default is forbidden
    if suggested == "deep_agent" and requested == "default":
        raise ValueError(
            "Cannot downgrade runtime_mode from 'deep_agent' to 'default'. "
            "This skill requires deep_agent capabilities (scripts, references, or assets)."
        )

    return requested


# ─── Internal Helpers ────────────────────────────────────────────────

def _extract_frontmatter(md_content: str) -> str:
    """Extract YAML frontmatter from markdown content."""
    if not md_content.startswith("---"):
        return ""
    end = md_content.find("---", 3)
    if end == -1:
        return ""
    return md_content[3:end]


def _scan_script(path: str, content: str) -> List[str]:
    """Statically scan a script file for dangerous patterns.

    Returns list of issue descriptions (empty = clean).
    """
    issues: List[str] = []

    # Check for dangerous calls
    for match in DANGEROUS_CALL_PATTERNS.finditer(content):
        issues.append(f"dangerous_call:{match.group()}")

    # Check import statements for non-whitelisted packages
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("import ") or stripped.startswith("from "):
            pkgs = _extract_import_packages(stripped)
            for pkg in pkgs:
                top_level = pkg.split(".")[0]
                if top_level and top_level not in ALLOWED_PACKAGES:
                    issues.append(f"disallowed_import:{top_level}")

    return issues


def _extract_import_packages(line: str) -> List[str]:
    """Extract top-level package names from an import statement."""
    line = line.strip()
    if line.startswith("from "):
        # from foo.bar import baz
        match = re.match(r"from\s+([\w.]+)", line)
        return [match.group(1)] if match else []
    elif line.startswith("import "):
        # import foo, bar.baz
        rest = line[7:].strip()
        # Remove "as" aliases
        parts = rest.split(",")
        result = []
        for part in parts:
            pkg = part.strip().split(" as ")[0].strip().split(" ")[0]
            if pkg:
                result.append(pkg)
        return result
    return []
