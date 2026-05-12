#!/usr/bin/env python3
"""Lint the Skill Platform capability ledger.

PR42a v0 scope:
- Extract endpoints from the explicitly scoped API files with Python AST.
- Compare them with tasks/skill-platform-capability-ledger-v1.yml.
- Track files that consume production_skill_runs_view at service/API level.

This intentionally starts as a narrow ledger guard. It does not attempt to own
every backend route in the repository.
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError as exc:  # pragma: no cover - local developer setup guard
    raise SystemExit("PyYAML is required for skill_platform_capability_ledger_lint.py") from exc


DEFAULT_LEDGER = Path("tasks/skill-platform-capability-ledger-v1.yml")
SOURCE_PLAN = "tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md"
SCHEMA_VERSION = "skill-platform-capability-ledger/v1"


@dataclass(frozen=True)
class ApiFileScope:
    path: str
    include_path_prefixes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Endpoint:
    file: str
    line: int
    method: str
    path: str
    function: str
    extraction: str = "ast"

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.file, self.method, self.path, self.function)


API_SCOPES: tuple[ApiFileScope, ...] = (
    ApiFileScope("backend/app/api/v1/skills.py"),
    ApiFileScope("backend/app/api/v1/skill_run.py"),
    ApiFileScope("backend/app/api/v1/skill_runs.py"),
    ApiFileScope("backend/app/api/v1/skill_studio.py"),
    ApiFileScope("backend/app/api/v1/chart_studio.py"),
    ApiFileScope("backend/app/api/v1/skill_eval.py"),
    ApiFileScope("backend/app/api/v1/skill_test.py"),
    ApiFileScope("backend/app/api/v1/skill_platform.py"),
    ApiFileScope("backend/app/api/v1/skill_normalizer.py"),
    ApiFileScope("backend/app/api/v1/reviews.py"),
    ApiFileScope("backend/app/api/v1/review_artifacts.py"),
    ApiFileScope("backend/app/api/v1/general_tasks.py"),
    ApiFileScope("backend/app/api/v1/kb.py", include_path_prefixes=("/skills/{skill_id}/kb-",)),
)

EXPLICIT_EXCLUDES = {
    "backend/app/api/v1/writing.py": "writing domain",
    "backend/app/api/v1/sandbox.py": "sandbox infra unless publish readiness consumes it",
    "backend/app/api/v1/chat.py": "endpoint ledger out of V0 scope; production_skill_runs_view consumer remains tracked",
    "backend/app/api/v1/kb.py:/kb/*": "admin KB management paths; skill KB binding endpoints are in scope",
}

VIEW_NAME = "production_skill_runs_view"
VIEW_SCAN_ROOTS = (
    Path("backend/app/services"),
    Path("backend/app/api/v1"),
)

AREA_BY_FILE = {
    "skills.py": "skills",
    "skill_run.py": "skill_run",
    "skill_runs.py": "skill_runs",
    "skill_studio.py": "skill_studio",
    "chart_studio.py": "chart_studio",
    "skill_eval.py": "skill_eval",
    "skill_test.py": "skill_test",
    "skill_platform.py": "skill_platform",
    "skill_normalizer.py": "skill_normalizer",
    "reviews.py": "reviews",
    "review_artifacts.py": "review_artifacts",
    "general_tasks.py": "general_tasks",
    "kb.py": "skill_kb_binding",
}

CAPABILITY_BY_AREA = {
    "skills": "skill_registry",
    "skill_run": "skill_runtime",
    "skill_runs": "skill_run_reports",
    "skill_studio": "skill_authoring",
    "chart_studio": "chart_studio",
    "skill_eval": "skill_evaluation",
    "skill_test": "skill_test",
    "skill_platform": "product_registry",
    "skill_normalizer": "nl_authoring",
    "reviews": "legacy_reviews_bridge",
    "review_artifacts": "review_artifacts",
    "general_tasks": "general_tasks",
    "skill_kb_binding": "skill_kb_binding",
}

VIEW_CONSUMER_ROLES = {
    "backend/app/services/skill_run_router_service.py": "skill-run routing/listing consumer",
    "backend/app/services/session_artifact_service.py": "session/artifact lookup consumer",
    "backend/app/services/audit_service.py": "audit query consumer",
    "backend/app/services/skill_lifecycle_service.py": "lifecycle consumer",
    "backend/app/services/general_task_service.py": "general task consumer",
    "backend/app/services/scheduled_task_service.py": "scheduled task consumer",
    "backend/app/services/run_artifact_service.py": "artifact resolution consumer/context",
    "backend/app/services/skill_normalizer/ops_scan.py": "operational scan consumer",
    "backend/app/api/v1/chat.py": "API-level consumer; endpoint ledger out of V0 scope",
}


def _run_git(args: list[str]) -> str:
    proc = subprocess.run(["git", *args], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


def repo_root() -> Path:
    return Path(_run_git(["rev-parse", "--show-toplevel"]).strip())


def _constant_string(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _constant_string_list(node: ast.AST | None) -> list[str]:
    if isinstance(node, (ast.List, ast.Tuple)):
        values: list[str] = []
        for item in node.elts:
            value = _constant_string(item)
            if value:
                values.append(value)
        return values
    value = _constant_string(node)
    return [value] if value else []


def _router_prefix(tree: ast.Module) -> str:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(target, ast.Name) and target.id == "router" for target in node.targets):
            continue
        call = node.value
        if not isinstance(call, ast.Call):
            continue
        if getattr(call.func, "id", None) != "APIRouter":
            continue
        for keyword in call.keywords:
            if keyword.arg == "prefix":
                return _constant_string(keyword.value) or ""
    return ""


def _decorator_methods(call: ast.Call, attr: str) -> list[str]:
    if attr == "api_route":
        for keyword in call.keywords:
            if keyword.arg == "methods":
                return [method.upper() for method in _constant_string_list(keyword.value)]
        return []
    return [attr.upper()]


def _matches_scope(path: str, scope: ApiFileScope) -> bool:
    if not scope.include_path_prefixes:
        return True
    return any(path.startswith(prefix) for prefix in scope.include_path_prefixes)


def extract_endpoints(root: Path, scopes: tuple[ApiFileScope, ...] = API_SCOPES) -> list[Endpoint]:
    endpoints: list[Endpoint] = []
    for scope in scopes:
        file_path = root / scope.path
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=scope.path)
        prefix = _router_prefix(tree)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call):
                    continue
                if not isinstance(decorator.func, ast.Attribute):
                    continue
                if not (isinstance(decorator.func.value, ast.Name) and decorator.func.value.id == "router"):
                    continue
                attr = decorator.func.attr
                if attr not in {"get", "post", "put", "delete", "patch", "head", "options", "api_route"}:
                    continue
                path = _constant_string(decorator.args[0] if decorator.args else None)
                if path is None:
                    continue
                full_path = f"{prefix}{path}"
                if not _matches_scope(full_path, scope):
                    continue
                for method in _decorator_methods(decorator, attr):
                    endpoints.append(
                        Endpoint(
                            file=scope.path,
                            line=node.lineno,
                            method=method,
                            path=full_path,
                            function=node.name,
                        )
                    )
    return sorted(endpoints, key=lambda item: (item.file, item.path, item.method, item.function))


def _endpoint_id(endpoint: Endpoint) -> str:
    stem = Path(endpoint.file).stem.replace("_", "-")
    method = endpoint.method.lower()
    path_slug = re.sub(r"[^a-zA-Z0-9]+", "-", endpoint.path.strip("/")).strip("-").lower()
    return f"api.{stem}.{method}.{path_slug}.{endpoint.function}".replace("--", "-")


def _area_for_file(file_path: str) -> str:
    return AREA_BY_FILE.get(Path(file_path).name, "skill_platform")


def scan_view_consumers(root: Path) -> list[dict[str, Any]]:
    consumers: dict[str, list[int]] = {}
    for scan_root in VIEW_SCAN_ROOTS:
        for path in sorted((root / scan_root).rglob("*.py")):
            if ".venv" in path.parts or "__pycache__" in path.parts:
                continue
            relative = path.relative_to(root).as_posix()
            text = path.read_text(encoding="utf-8")
            lines = [idx for idx, line in enumerate(text.splitlines(), start=1) if VIEW_NAME in line]
            if lines:
                consumers[relative] = lines
    result: list[dict[str, Any]] = []
    for file_path, lines in sorted(consumers.items()):
        result.append(
            {
                "file": file_path,
                "role": VIEW_CONSUMER_ROLES.get(file_path, "production skill-run view consumer"),
                "anchors": [f"{file_path}:{line}" for line in lines],
            }
        )
    return result


def make_template(root: Path) -> dict[str, Any]:
    endpoint_entries: list[dict[str, Any]] = []
    for endpoint in extract_endpoints(root):
        area = _area_for_file(endpoint.file)
        endpoint_entries.append(
            {
                "id": _endpoint_id(endpoint),
                "file": endpoint.file,
                "line": endpoint.line,
                "method": endpoint.method,
                "path": endpoint.path,
                "function": endpoint.function,
                "area": area,
                "capability": CAPABILITY_BY_AREA.get(area, area),
                "ui_state": "existing",
                "owner": "skill-platform",
                "extraction": endpoint.extraction,
            }
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "source_plan": SOURCE_PLAN,
        "scope": {
            "api_files": [scope.path for scope in API_SCOPES],
            "endpoint_filters": {
                scope.path: {"include_path_prefixes": list(scope.include_path_prefixes)}
                for scope in API_SCOPES
                if scope.include_path_prefixes
            },
            "explicit_excludes": EXPLICIT_EXCLUDES,
        },
        "endpoints": endpoint_entries,
        "view_dependencies": {
            VIEW_NAME: {
                "description": "Files that query production_skill_runs_view directly.",
                "consumers": scan_view_consumers(root),
            }
        },
    }


def load_ledger(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return data


def _endpoint_key_from_entry(entry: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(entry.get("file") or ""),
        str(entry.get("method") or ""),
        str(entry.get("path") or ""),
        str(entry.get("function") or ""),
    )


def lint_ledger(root: Path, ledger_path: Path) -> list[str]:
    errors: list[str] = []
    data = load_ledger(ledger_path)

    if data.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}")
    if data.get("source_plan") != SOURCE_PLAN:
        errors.append(f"source_plan must be {SOURCE_PLAN}")

    scope = data.get("scope") or {}
    api_files = scope.get("api_files") or []
    expected_api_files = [item.path for item in API_SCOPES]
    if api_files != expected_api_files:
        errors.append("scope.api_files must match PR42a API scope exactly")

    expected_filters = {
        scope_item.path: {"include_path_prefixes": list(scope_item.include_path_prefixes)}
        for scope_item in API_SCOPES
        if scope_item.include_path_prefixes
    }
    if (scope.get("endpoint_filters") or {}) != expected_filters:
        errors.append("scope.endpoint_filters must match PR42a path filters")

    endpoints = data.get("endpoints")
    if not isinstance(endpoints, list):
        errors.append("endpoints must be a list")
        endpoints = []

    extracted = extract_endpoints(root)
    expected_keys = {endpoint.key for endpoint in extracted}
    ledger_entries = [entry for entry in endpoints if isinstance(entry, dict)]
    ledger_keys = {_endpoint_key_from_entry(entry) for entry in ledger_entries}

    missing = expected_keys - ledger_keys
    extra = ledger_keys - expected_keys
    if missing:
        sample = ", ".join(f"{method} {path} ({file}:{func})" for file, method, path, func in sorted(missing)[:10])
        errors.append(f"ledger missing extracted endpoints: {sample}")
    if extra:
        sample = ", ".join(f"{method} {path} ({file}:{func})" for file, method, path, func in sorted(extra)[:10])
        errors.append(f"ledger contains endpoints not extracted from scope: {sample}")

    seen_ids: set[str] = set()
    for entry in ledger_entries:
        entry_id = str(entry.get("id") or "")
        if not entry_id:
            errors.append(f"endpoint {entry.get('method')} {entry.get('path')} missing id")
        elif entry_id in seen_ids:
            errors.append(f"duplicate endpoint id: {entry_id}")
        seen_ids.add(entry_id)
        for required in ("file", "method", "path", "function", "area", "capability", "ui_state", "owner", "extraction"):
            if not entry.get(required):
                errors.append(f"endpoint {entry_id or entry.get('path')} missing {required}")
        if entry.get("extraction") not in {"ast", "manual"}:
            errors.append(f"endpoint {entry_id} extraction must be ast or manual")

    expected_consumers = scan_view_consumers(root)
    view_deps = data.get("view_dependencies") or {}
    view_entry = view_deps.get(VIEW_NAME) or {}
    ledger_consumers = view_entry.get("consumers") or []
    if not isinstance(ledger_consumers, list):
        errors.append(f"view_dependencies.{VIEW_NAME}.consumers must be a list")
        ledger_consumers = []
    expected_consumer_files = {item["file"] for item in expected_consumers}
    ledger_consumer_files = {str(item.get("file") or "") for item in ledger_consumers if isinstance(item, dict)}
    missing_consumers = expected_consumer_files - ledger_consumer_files
    extra_consumers = ledger_consumer_files - expected_consumer_files
    if missing_consumers:
        errors.append(f"{VIEW_NAME} consumers missing from ledger: {', '.join(sorted(missing_consumers))}")
    if extra_consumers:
        errors.append(f"{VIEW_NAME} consumers not found in code: {', '.join(sorted(extra_consumers))}")
    for consumer in ledger_consumers:
        if not isinstance(consumer, dict):
            errors.append(f"{VIEW_NAME} consumer entry must be a mapping")
            continue
        if not consumer.get("file") or not consumer.get("role"):
            errors.append(f"{VIEW_NAME} consumer entry missing file/role: {consumer}")
        anchors = consumer.get("anchors")
        if not isinstance(anchors, list) or not anchors:
            errors.append(f"{VIEW_NAME} consumer {consumer.get('file')} must list anchors")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--write-template", action="store_true", help="write the current extracted ledger template")
    parser.add_argument("--print-endpoints", action="store_true", help="print extracted endpoints and exit")
    args = parser.parse_args(argv)

    root = repo_root()
    ledger_path = root / args.ledger

    if args.print_endpoints:
        for endpoint in extract_endpoints(root):
            print(f"{endpoint.method}\t{endpoint.path}\t{endpoint.file}:{endpoint.line}\t{endpoint.function}")
        return 0

    if args.write_template:
        template = make_template(root)
        ledger_path.write_text(
            yaml.safe_dump(template, sort_keys=False, allow_unicode=True, width=120),
            encoding="utf-8",
        )
        print(f"wrote {args.ledger}")
        return 0

    errors = lint_ledger(root, ledger_path)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print("skill_platform_capability_ledger_lint: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
