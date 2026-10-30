"""Compatibility scanner for external skill bundles.

Pure-function module — no DB or I/O dependencies.
Scans SKILL.md frontmatter + directory tree + optional script contents
to determine runtime compatibility and security posture.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Dict, List, Optional


# ─── Constants ───────────────────────────────────────────────────────

MAX_SINGLE_FILE_BYTES = 10 * 1024 * 1024   # 10 MB
MAX_BUNDLE_TOTAL_BYTES = 50 * 1024 * 1024   # 50 MB

# Packages considered safe in the sandbox runtime image
ALLOWED_PACKAGES = frozenset({
    "__future__", "os", "sys", "re", "json", "csv", "math", "datetime", "pathlib",
    "collections", "itertools", "functools", "typing", "dataclasses",
    "io", "copy", "string", "textwrap", "logging", "argparse",
    "hashlib", "base64", "uuid", "time", "enum", "abc",
    "yaml", "pyyaml",
    "pandas", "numpy",
    # Standard library modules commonly used in sandbox scripts
    "zipfile", "xml", "html", "subprocess", "shutil", "tempfile",
    "struct", "binascii", "glob", "fnmatch", "stat",
    "urllib", "http", "email", "mimetypes",
    "threading", "multiprocessing", "concurrent",
    "decimal", "fractions", "random", "statistics",
    "pprint", "operator", "contextlib", "warnings",
    # Common third-party packages in sandbox runtime
    "openpyxl", "docx", "pptx", "PIL", "Pillow",
    "duckdb", "defusedxml",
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

BUNDLE_DIRS = frozenset({"scripts", "references", "assets", "rules"})

# JS/MJS/CJS file extensions eligible for content-aware scanning
_JS_EXTS = {".mjs", ".js", ".cjs"}

# Node.js built-in modules considered safe in sandbox.
# Covers bare specifier ("fs"), node: prefix ("node:fs"),
# and subpath ("fs/promises", "path/posix").
ALLOWED_NODE_BUILTINS = frozenset({
    "assert", "buffer", "crypto", "events", "fs", "module", "os",
    "path", "querystring", "stream", "string_decoder",
    "timers", "url", "util", "zlib",
})

# Dangerous Node.js patterns — network, process control, code injection.
# Quote class ['"` ] matches single, double, AND backtick delimiters
# to catch template-literal specifiers like import(`child_process`).
_Q = r"""['"`]"""
DANGEROUS_JS_PATTERNS = re.compile(
    r"""(?:"""
    rf"""require\s*\(\s*{_Q}(?:child_process|net|http|https|http2|tls|dgram|dns|cluster|worker_threads){_Q}"""
    rf"""|import\s+.*?\s+from\s+{_Q}(?:child_process|net|http|https|http2|tls|dgram|dns|cluster|worker_threads){_Q}"""
    rf"""|import\s*\(\s*{_Q}(?:child_process|net|http|https|http2|tls|dgram|dns|cluster|worker_threads){_Q}"""
    r"""|(?<![\w.?])fetch\s*\("""
    r"""|(?:globalThis|global)\.fetch\s*\("""
    r"""|(?:globalThis|global)\s*\[\s*['"`]fetch['"`]\s*\]"""
    r"""|(?<!\w)eval\s*\("""
    r"""|new\s+Function\s*\("""
    r"""|process\.exit"""
    r""")""",
    re.MULTILINE,
)


# ─── Report Dataclass ───────────────────────────────────────────────

@dataclass
class CompatibilityReport:
    status: str = "compatible"  # compatible | compatible_with_warnings | incompatible
    suggested_runtime_mode: str = "default"  # default | deep_agent
    suggested_execution_protocol: str = "code_block_v1"  # code_block_v1 | tool_runtime_v1
    required_capabilities: List[str] = field(default_factory=list)
    unsupported_capabilities: List[str] = field(default_factory=list)
    required_dependencies: List[str] = field(default_factory=list)
    missing_dependencies: List[str] = field(default_factory=list)
    network_requirement: bool = False
    notes: List[str] = field(default_factory=list)
    bundle_manifest: Dict[str, int] = field(default_factory=dict)
    script_manifest: List[dict] = field(default_factory=list)
    entrypoint_hints: List[str] = field(default_factory=list)


# ─── Core Scan ───────────────────────────────────────────────────────

def scan_bundle(
    skill_md_content: str,
    tree_entries: List[dict],
    script_contents: Optional[Dict[str, str]] = None,
    *,
    required_packages: Optional[dict] = None,
    extra_allowed_imports: frozenset = frozenset(),
    active_python_packages: frozenset = frozenset(),
    active_npm_packages: frozenset = frozenset(),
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
        required_packages: From SKILL.md frontmatter ``required-packages``.
                           Dict with ``python`` and ``npm`` lists.
                           Caller provides; scanner does not parse frontmatter for this.
        extra_allowed_imports: Additional Python import names considered safe
                               (e.g. sandbox-installed packages converted to import names).
                               Applied only when runtime_mode would be deep_agent.
        active_python_packages: Normalized names of packages in the active sandbox image.
                                Used for missing-dependency detection against required_packages.
        active_npm_packages: Normalized names of npm packages in the active sandbox image.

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
    has_rules = False
    has_root_executables = False
    _EXEC_EXTS = {".py", ".sh", ".js", ".mjs", ".cjs"}
    _SKIP_ROOT = {"SKILL.md", "README.md", "LICENSE", ".gitignore"}

    for entry in tree_entries:
        path = entry.get("path", "")
        parts = path.split("/")
        top_dir = parts[0] if len(parts) > 1 else ""
        filename = parts[-1]
        if top_dir == "scripts":
            has_scripts = True
        elif top_dir == "references":
            has_references = True
        elif top_dir == "assets":
            has_assets = True
        elif top_dir == "rules":
            has_rules = True
        elif not top_dir and filename not in _SKIP_ROOT and not filename.startswith("."):
            ext = "." + filename.rsplit(".", 1)[-1] if "." in filename else ""
            if ext.lower() in _EXEC_EXTS:
                has_root_executables = True

    report.script_manifest = _build_script_manifest(tree_entries)
    report.entrypoint_hints = _build_entrypoint_hints(report.script_manifest)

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
    has_js_scripts = False
    scanned_paths = frozenset(script_contents.keys()) if script_contents else frozenset()
    all_bundle_paths = frozenset(
        e.get("path", "") for e in tree_entries if e.get("type") == "blob"
    )

    if script_contents:
        for script_path, content in script_contents.items():
            report.required_capabilities.append(f"script:{script_path}")
            suffix = PurePosixPath(script_path).suffix
            if suffix in _JS_EXTS:
                has_js_scripts = True
                issues = _scan_js_script(
                    script_path, content,
                    scanned_paths=scanned_paths,
                    all_bundle_paths=all_bundle_paths,
                )
            else:
                issues = _scan_script(script_path, content, extra_allowed=extra_allowed_imports)
            if issues:
                is_deep_agent = has_scripts or has_execution_requirement
                # In deep_agent mode we only downgrade a very small allowlist
                # of sandbox-safe issues (for example fetch/process.exit in JS).
                # All other static-scan findings remain blocking.
                blocking = [
                    i for i in issues
                    if not (is_deep_agent and _is_deep_agent_safe_issue(i))
                ]
                warnings = [i for i in issues if i not in blocking]
                if blocking:
                    report.status = "incompatible"
                    report.unsupported_capabilities.extend(blocking)
                    for issue in blocking:
                        report.notes.append(f"Script '{script_path}': {issue}")
                if warnings:
                    if report.status == "compatible":
                        report.status = "compatible_with_warnings"
                    report.notes.append(
                        f"Script '{script_path}': uses {', '.join(warnings)} "
                        f"(allowed in deep_agent sandbox)"
                    )

    # Detect JS files in tree that weren't downloaded for content scan
    if not has_js_scripts:
        for entry in tree_entries:
            if entry.get("type") == "blob":
                path = entry.get("path", "")
                if path.startswith("scripts/") and PurePosixPath(path).suffix in _JS_EXTS:
                    has_js_scripts = True
                    break

    if has_js_scripts:
        report.required_capabilities.append("node_runtime")

    # ── Runtime mode suggestion ──────────────────────────────────────
    if has_scripts or has_root_executables or has_execution_requirement:
        report.suggested_runtime_mode = "deep_agent"
        report.required_capabilities.append("code_execution")
    elif has_references or has_assets:
        report.suggested_runtime_mode = "deep_agent"
        report.required_capabilities.append("bundle_mount")
    elif has_rules:
        report.suggested_runtime_mode = "deep_agent"
    else:
        report.suggested_runtime_mode = "default"

    is_bundle = has_scripts or has_references or has_assets or has_rules or has_root_executables
    if report.suggested_runtime_mode == "deep_agent" and is_bundle:
        if report.script_manifest or has_rules:
            report.suggested_execution_protocol = "tool_runtime_v1"
        elif _frontmatter_has_tool_call_tools(frontmatter_text):
            report.suggested_execution_protocol = "tool_runtime_v1"
        elif _body_has_workflow_patterns(skill_md_content):
            report.suggested_execution_protocol = "tool_runtime_v1"
        else:
            report.suggested_execution_protocol = "code_block_v1"
    else:
        report.suggested_execution_protocol = "code_block_v1"

    # ── Warnings for non-blocking issues ─────────────────────────────
    if report.status == "compatible" and (has_references or has_assets) and not has_scripts:
        # Bundle resources exist but no scripts — might just be reference material
        if not has_execution_requirement:
            report.status = "compatible_with_warnings"
            report.notes.append(
                "Bundle contains references/assets but no scripts. "
                "These files will be mounted read-only in deep_agent mode."
            )

    # ── Missing dependencies (frontmatter required-packages) ──────
    if required_packages:
        _norm = lambda n: re.sub(r"[-_.]+", "_", n).lower()
        # Strip version specs before comparing: "Pillow>=10" → "pillow"
        _strip_py_ver = lambda s: re.split(r"[><=!~\s]", s, maxsplit=1)[0]
        # Strip npm version: "docx@9.x" → "docx", "@scope/pkg@1.2" → "@scope/pkg"
        def _strip_npm_ver(s: str) -> str:
            if s.startswith("@"):
                parts = s.split("@")  # ['', 'scope/pkg', '1.2'] or ['', 'scope/pkg']
                return f"@{parts[1]}"
            return s.split("@")[0]
        for pkg in required_packages.get("python", []):
            report.required_dependencies.append(f"python:{pkg}")
            if _norm(_strip_py_ver(pkg)) not in active_python_packages:
                report.missing_dependencies.append(f"python:{pkg}")
        for pkg in required_packages.get("npm", []):
            report.required_dependencies.append(f"npm:{pkg}")
            if _strip_npm_ver(pkg).lower() not in active_npm_packages:
                report.missing_dependencies.append(f"npm:{pkg}")
        if report.missing_dependencies:
            if report.status == "compatible":
                report.status = "compatible_with_warnings"
            missing_str = ", ".join(report.missing_dependencies)
            report.notes.append(
                f"缺失沙箱包: {missing_str}。"
                f"请在管理后台「沙箱环境」页面添加后重建镜像。"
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


_TOOL_CALL_TOOL_NAMES = frozenset({"write_file", "execute_command"})


def _frontmatter_has_tool_call_tools(frontmatter_text: str) -> bool:
    """Check if frontmatter declares tool-call tools (write_file, execute_command).

    Supports two formats:
    - YAML list: allowed-tools: ["write_file", "read_file"]
    - Space/comma-separated string: allowed-tools: "write_file read_file edit_file"

    Returns False on missing field, empty value, or malformed YAML.
    """
    if not frontmatter_text.strip():
        return False
    try:
        import yaml
        parsed = yaml.safe_load(frontmatter_text)
    except Exception:
        return False
    if not isinstance(parsed, dict):
        return False
    raw = parsed.get("allowed-tools") or parsed.get("allowed_tools")
    if not raw:
        return False
    tools: set[str] = set()
    if isinstance(raw, list):
        for item in raw:
            tools.add(str(item).strip().lower())
    elif isinstance(raw, str):
        # Split by comma, space, or both
        import re
        tools = {t.strip().lower() for t in re.split(r"[,\s]+", raw) if t.strip()}
    return bool(tools & _TOOL_CALL_TOOL_NAMES)


_WORKFLOW_STEP_RE = re.compile(
    r"(?:^|\n)#+\s*(?:step|步骤|phase|阶段|第[一二三四五六七八九十\d]+步)\s*",
    re.IGNORECASE,
)
_OUTPUT_PATH_RE = re.compile(r"/output/\S+", re.IGNORECASE)
_EXEC_COMMAND_RE = re.compile(
    r"(?:^|\n)\s*(?:```(?:bash|sh|python|javascript|js)\b|(?:curl|python3?|node|bash|npm)\s+)",
    re.IGNORECASE,
)
_WORKFLOW_ARROW_RE = re.compile(
    r"(?:→|->)\s*\S+.*(?:→|->)",  # At least 2 arrows: "分析 → 初译 → 审校"
)


def _body_has_workflow_patterns(skill_md_content: str) -> bool:
    """Check if SKILL.md body describes a multi-step workflow with file output or command execution.

    Signals (need at least 2 to trigger):
    - Numbered step headers (## Step 1, ### 步骤 2, etc.)
    - /output/ path references
    - Command execution patterns (```bash, curl, python3, node)

    Returns True only when 2+ signals are present, to reduce false positives.
    """
    # Strip frontmatter to only scan body
    body = skill_md_content
    if body.startswith("---"):
        end = body.find("---", 3)
        if end != -1:
            body = body[end + 3:]

    has_steps = bool(_WORKFLOW_STEP_RE.search(body)) or bool(_WORKFLOW_ARROW_RE.search(body))
    has_output = bool(_OUTPUT_PATH_RE.search(body))
    has_exec = bool(_EXEC_COMMAND_RE.search(body))

    # Must have file output or command execution — workflow steps alone are not enough
    # (e.g. translate-polisher has step headers but outputs pure text, not files)
    if not has_output and not has_exec:
        return False
    signals = int(has_steps) + int(has_output) + int(has_exec)
    return signals >= 2


def _build_script_manifest(tree_entries: List[dict]) -> List[dict]:
    """Build a compact manifest of executable scripts in /scripts."""
    runtime_by_suffix = {
        ".py": "python",
        ".sh": "shell",
        ".js": "node",
        ".mjs": "node",
        ".cjs": "node",
    }
    items: List[dict] = []
    _skip_root = {"SKILL.md", "README.md", "LICENSE", ".gitignore"}
    for entry in tree_entries:
        if entry.get("type") != "blob":
            continue
        path = str(entry.get("path", ""))
        suffix = PurePosixPath(path).suffix.lower()
        runtime = runtime_by_suffix.get(suffix)
        if not runtime:
            continue
        if path.startswith("scripts/"):
            rel = path[len("scripts/"):]
            items.append({"path": path, "runtime": runtime, "top_level": "/" not in rel})
        elif "/" not in path and path not in _skip_root and not path.startswith("."):
            # Root-level executable file
            items.append({"path": path, "runtime": runtime, "top_level": True})
    items.sort(key=lambda item: (not bool(item.get("top_level")), str(item.get("path", ""))))
    return items


def _build_entrypoint_hints(script_manifest: List[dict]) -> List[str]:
    """Return likely runnable script paths, preferring top-level scripts."""
    top_level = [str(item.get("path")) for item in script_manifest if item.get("top_level")]
    if top_level:
        return top_level
    return [str(item.get("path")) for item in script_manifest[:8]]


def _is_deep_agent_safe_issue(issue: str) -> bool:
    """Allow network fetch and normal process exit in deep_agent JS sandbox."""
    if not issue.startswith("dangerous_call:"):
        return False

    snippet = re.sub(r"\s+", "", issue[len("dangerous_call:"):])
    return (
        snippet.startswith("fetch(")
        or snippet.startswith("process.exit")
        or snippet.startswith("globalThis.fetch(")
        or snippet.startswith("global.fetch(")
        or (snippet.startswith("globalThis[") and "fetch" in snippet)
        or (snippet.startswith("global[") and "fetch" in snippet)
    )


def _scan_script(
    path: str,
    content: str,
    *,
    extra_allowed: frozenset = frozenset(),
) -> List[str]:
    """Statically scan a script file for dangerous patterns.

    Args:
        extra_allowed: Additional import names considered safe (e.g. sandbox
                       packages when runtime_mode is deep_agent). Merged with
                       ALLOWED_PACKAGES for import checking only.

    Returns list of issue descriptions (empty = clean).
    """
    effective_allowed = ALLOWED_PACKAGES | extra_allowed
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
                if top_level and top_level not in effective_allowed:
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


# ─── JS/MJS Scanner ────────────────────────────────────────────────


def _scan_js_script(
    path: str, content: str, *,
    scanned_paths: Optional[frozenset] = None,
    all_bundle_paths: Optional[frozenset] = None,
) -> List[str]:
    """Scan a JS/MJS script for dangerous patterns and non-builtin imports.

    No comment/string stripping is performed — scanning raw content avoids
    false negatives (e.g. URL "https://x" mistaken for line comment would
    swallow a subsequent require('child_process') on the same line).
    Trade-off: possible false positives on code in comments/strings, but
    security scanners should prefer false positives over false negatives.

    scanned_paths: set of bundle-relative paths that have been content-scanned.
    all_bundle_paths: set of all file paths in the bundle tree.
    Relative/absolute JS imports targeting files outside scanned set are flagged,
    unless the target resolves to a known non-JS file in the bundle.
    """
    issues: List[str] = []

    # Normalize multiline imports/exports to single lines for reliable matching
    normalized = re.sub(r'\s*\n\s*', ' ', content)

    # 1. Dangerous API patterns
    #    fetch() and process.exit are safe in deep_agent sandbox (has network + normal exit).
    #    They are tracked separately so the caller can downgrade to warning instead of blocking.
    for match in DANGEROUS_JS_PATTERNS.finditer(normalized):
        snippet = match.group().strip()[:60]
        issue = f"dangerous_call:{snippet}"
        if issue not in issues:
            issues.append(issue)

    # 2. Reject computed/variable module loads — they bypass specifier analysis
    #    e.g. require(mod), import(pkg), require(getModuleName())
    computed_loads = _detect_computed_loads(normalized)
    for issue in computed_loads:
        if issue not in issues:
            issues.append(issue)

    # 3. Parse import/require specifiers, reject non-builtin
    for specifier in _extract_js_specifiers(normalized):
        bare = specifier
        if bare.startswith("node:"):
            bare = bare[5:]
        top_level = bare.split("/")[0]

        # Native addons execute compiled code and are not supported in the sandbox.
        if PurePosixPath(specifier).suffix == ".node":
            issue = f"disallowed_import:{specifier}"
            if issue not in issues:
                issues.append(issue)
            continue

        # Relative imports — resolve and verify target was scanned
        if top_level.startswith("."):
            if scanned_paths is not None:
                resolved = _resolve_relative_import(path, specifier)
                issue = _validate_bundle_local_import(
                    resolved, specifier, scanned_paths, all_bundle_paths,
                )
                if issue and issue not in issues:
                    issues.append(issue)
            continue

        # Absolute imports to sandbox mount roots — verify /skill imports against bundle tree
        if specifier.startswith("/skill/") or specifier.startswith("/input/") or specifier.startswith("/work/"):
            if specifier.startswith("/skill/") and scanned_paths is not None:
                bundle_rel = specifier[len("/skill/"):]
                issue = _validate_bundle_local_import(
                    bundle_rel, specifier, scanned_paths, all_bundle_paths,
                )
                if issue and issue not in issues:
                    issues.append(issue)
            elif PurePosixPath(specifier).suffix not in ("", ".json", *_JS_EXTS):
                issue = f"unsupported_import:{specifier}"
                if issue not in issues:
                    issues.append(issue)
            continue

        if top_level not in ALLOWED_NODE_BUILTINS:
            issue = f"disallowed_import:{specifier}"
            if issue not in issues:
                issues.append(issue)

    return issues


def _validate_bundle_local_import(
    resolved_path: str,
    original_specifier: str,
    scanned_paths: frozenset,
    all_bundle_paths: Optional[frozenset] = None,
) -> Optional[str]:
    """Validate a bundle-local JS import/require target.

    Rules:
    - JS sources (.js/.mjs/.cjs) must have been content-scanned.
    - JSON files are allowed if they exist in the bundle tree.
    - Native addons (.node) are never allowed.
    - Other explicit non-JS extensions are rejected because plain Node in the
      sandbox cannot load them without custom loaders.
    - Extensionless requires follow Node's CommonJS fallback order for the safe
      subset we support: JS files, directory index JS, JSON files, directory
      index JSON. package.json "main"/"exports" is intentionally not trusted.
    """
    suffix = PurePosixPath(resolved_path).suffix

    if suffix in _JS_EXTS:
        if resolved_path in scanned_paths:
            return None
        return f"unscanned_import:{original_specifier}"

    if suffix == ".json":
        if all_bundle_paths and resolved_path in all_bundle_paths:
            return None
        return f"missing_local_import:{original_specifier}"

    if suffix == ".node":
        return f"disallowed_import:{original_specifier}"

    if suffix:
        return f"unsupported_import:{original_specifier}"

    # Extensionless — check if any JS variant is scanned (file or directory index)
    for ext in _JS_EXTS:
        if f"{resolved_path}{ext}" in scanned_paths:
            return None
        # CJS directory module: require('./helper') → ./helper/index.js
        if f"{resolved_path}/index{ext}" in scanned_paths:
            return None

    # NOTE: CJS also resolves via package.json "main", but we can't safely verify
    # where "main" points without reading the file. Bundles using package.json main
    # should restructure to use index.js or explicit import paths.

    if all_bundle_paths:
        if f"{resolved_path}.json" in all_bundle_paths:
            return None
        if f"{resolved_path}/index.json" in all_bundle_paths:
            return None

    return f"unscanned_import:{original_specifier}"


def _resolve_relative_import(importer_path: str, specifier: str) -> str:
    """Resolve a relative import specifier against the importer's directory.

    Returns the normalized bundle-relative path.
    e.g. importer="scripts/run.mjs", specifier="../assets/evil.mjs" → "assets/evil.mjs"
    """
    from posixpath import normpath, join, dirname
    resolved = normpath(join(dirname(importer_path), specifier))
    # Strip leading "./" if present
    if resolved.startswith("./"):
        resolved = resolved[2:]
    return resolved


_QUOTED_STRING = re.compile(r"""^(['"`]).*\1$""")


def _detect_computed_loads(content: str) -> List[str]:
    """Detect require() and import() calls with non-literal (computed) arguments.

    If the argument is not a string literal, the specifier cannot be statically
    analyzed, so we conservatively flag it as unsafe.
    """
    issues: List[str] = []
    # Match require(...) and import(...) — capture the argument
    for m in re.finditer(r"""(?:require|import)\s*\(\s*([^)]{1,200}?)\s*\)""", content):
        arg = m.group(1).strip()
        # Skip if it's a quoted string literal (already handled by specifier extraction)
        # But backtick strings with ${...} are template literals (computed), not static.
        if _QUOTED_STRING.match(arg):
            if arg.startswith("`") and "${" in arg:
                pass  # template literal with interpolation → treat as computed
            else:
                continue
        # This is a computed/variable load — flag it
        snippet = m.group(0)[:60]
        issue = f"computed_module_load:{snippet}"
        if issue not in issues:
            issues.append(issue)
    return issues


def _extract_js_specifiers(content: str) -> List[str]:
    """Extract module specifiers from JS import/require/export statements.

    Expects pre-normalized content (multiline collapsed to single line).
    Matches specifiers in single quotes, double quotes, AND backticks.
    """
    specifiers: List[str] = []
    _q = r"""(['"`])([^'"`]+)\1"""
    # Static import/export ... from <specifier>
    for m in re.finditer(rf"""(?:import|export)\s+.*?\s+from\s+{_q}""", content):
        specifiers.append(m.group(2))
    # Side-effect import: import <specifier>
    for m in re.finditer(rf"""import\s+{_q}""", content):
        specifiers.append(m.group(2))
    # Dynamic import: import(<specifier>)
    for m in re.finditer(rf"""import\s*\(\s*{_q}\s*\)""", content):
        specifiers.append(m.group(2))
    # require(<specifier>)
    for m in re.finditer(rf"""require\s*\(\s*{_q}\s*\)""", content):
        specifiers.append(m.group(2))
    return list(dict.fromkeys(specifiers))  # deduplicate, preserve order
