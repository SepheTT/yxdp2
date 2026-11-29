"""Conservative static dependency selection. No application imports or services."""
from __future__ import annotations

import ast
import collections
import json
import posixpath
import re
import shlex
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POLICY = Path(__file__).with_name("test_policy.json")
FRONTEND_TEST = re.compile(r"\.(?:test|spec)\.[cm]?[jt]sx?$")
WORKSPACE_UI = "frontend/src/components/skill-studio/authoring-v3/"
WORKSPACE_REGISTRY_INPUTS = {
    "backend/app/services/authoring_workspace_adapters.py",
    WORKSPACE_UI + "workspace-contract-keys.json",
}
WORKSPACE_REGISTRY_TEST = "direct:" + WORKSPACE_UI + "workspace-ui-registry.test.ts"


def git(*args: str, root: Path = ROOT) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True)


def changed_files(base: str, head: str | None, root: Path = ROOT) -> list[str]:
    # Validate revisions independently so a supplied value cannot become a git option.
    base_sha = git("rev-parse", "--verify", base + "^{commit}", root=root).strip()
    head_sha = git("rev-parse", "--verify", (head or "HEAD") + "^{commit}", root=root).strip()
    ancestor = git("merge-base", base_sha, head_sha, root=root).strip()
    paths = set(git("diff", "--name-only", "-z", ancestor, head_sha, root=root).split("\0"))
    if head is None:
        paths.update(git("diff", "--name-only", "-z", "HEAD", root=root).split("\0"))
        paths.update(git("ls-files", "--others", "--exclude-standard", "-z", root=root).split("\0"))
    return sorted(paths - {""})


def backend_modules(root: Path = ROOT) -> list[str]:
    return sorted(str(p.relative_to(root / "backend/tests").with_suffix("")).replace("/", ".")
                  for p in (root / "backend/tests").rglob("test_*.py"))


def _python_name(path: str) -> str:
    path = path.removesuffix(".py").removesuffix("/__init__")
    if path.startswith("backend/"):
        path = path[len("backend/"):]
    return path.replace("/", ".")


def _path_index(paths: set[str]) -> dict[str, list[str]]:
    by_tail: dict[str, list[str]] = collections.defaultdict(list)
    for path in paths:
        by_tail[Path(path).name].append(path)
    return by_tail


def _literal_edges(strings: list[str], by_tail: dict[str, list[str]]) -> set[str]:
    edges = set()
    # Includes source-text assertions, patch("app..."), import_module literals,
    # and Path(...) / "file.py" references that are invisible to import ASTs.
    for value in strings:
        if len(value) > 400 or "\n" in value:
            continue
        normalized = value.replace("\\", "/").lstrip("./")
        candidates = by_tail.get(Path(normalized).name, [])
        exact = [p for p in candidates if p == normalized or p.endswith("/" + normalized)]
        edges.update(exact)
    return edges


def python_graph(root: Path = ROOT) -> tuple[dict[str, set[str]], list[str]]:
    paths = {str(p.relative_to(root)) for folder in ("backend/app", "backend/tests", "scripts", "tasks")
             for p in (root / folder).rglob("*.py")}
    names = {_python_name(p): p for p in paths}
    # Python contract tests and DOM wrappers also read frontend source/tests.
    # Reference targets need not be Python modules to form a dependency edge.
    by_tail = _path_index(paths | frontend_paths(root))
    graph: dict[str, set[str]] = {}
    uncertain = []

    def resolve(name: str) -> str | None:
        name = name.removeprefix("backend.")
        while name:
            if name in names:
                return names[name]
            name = name.rpartition(".")[0]
        return None

    for path in sorted(paths):
        try:
            tree = ast.parse((root / path).read_text(encoding="utf-8-sig"))
        except (SyntaxError, UnicodeError):
            uncertain.append(path)
            continue
        imports = []
        strings = []
        package = _python_name(path).split(".")
        if not path.endswith("/__init__.py"):
            package = package[:-1]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                prefix = (".".join(package[:len(package) - node.level + 1]) + ".") if node.level else ""
                module = prefix + (node.module or "")
                imports.append(module.rstrip("."))
                imports.extend(module.rstrip(".") + "." + alias.name for alias in node.names)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                strings.append(node.value)
                if node.value.startswith(("app.", "tests.", "backend.", "scripts.")) and " " not in node.value:
                    imports.append(node.value.removeprefix("backend."))
        graph[path] = {found for name in imports if (found := resolve(name)) is not None}
        graph[path].update(_literal_edges(strings, by_tail))
        graph[path].discard(path)
    return graph, uncertain


def frontend_paths(root: Path = ROOT) -> set[str]:
    return {str(p.relative_to(root)) for directory in ("frontend/src", "frontend/scripts", "frontend/tests")
             for p in (root / directory).rglob("*") if p.suffix in (".ts", ".tsx", ".js", ".mjs", ".jsx", ".json", ".css")}


def frontend_graph(root: Path = ROOT) -> dict[str, set[str]]:
    paths = frontend_paths(root)
    graph = {}
    by_tail = _path_index(paths)
    for path in sorted(paths):
        source = (root / path).read_text(errors="replace")
        deps = set()
        for spec in re.findall(r'''(?:from\s*|import\s*\(|require\s*\(|import\s*)["']([^"']+)["']''', source):
            if spec.startswith("@/"):
                target = "frontend/src/" + spec[2:]
            elif spec.startswith("."):
                target = posixpath.normpath(str(Path(path).parent / spec))
            else:
                continue
            for suffix in ("", ".ts", ".tsx", ".js", ".mjs", ".jsx", ".json", "/index.ts", "/index.tsx"):
                if target + suffix in paths:
                    deps.add(target + suffix)
        # Route/source paths in product registry JSON are metadata, not code
        # imports. Source-text assertions in tests/scripts really do read the
        # referenced files and must remain dependency edges.
        if FRONTEND_TEST.search(path) or path.startswith("frontend/scripts/"):
            strings = re.findall(r'''["']([^"'\n]{1,300})["']''', source)
            deps.update(_literal_edges(strings, by_tail))
        graph[path] = deps - {path}
    return graph


def affected_paths(graph: dict[str, set[str]], changed: list[str]) -> dict[str, list[str]]:
    reverse: dict[str, set[str]] = collections.defaultdict(set)
    for path, dependencies in graph.items():
        for dependency in dependencies:
            reverse[dependency].add(path)
    chains = {path: [path] for path in changed}
    pending = collections.deque(changed)
    while pending:
        dependency = pending.popleft()
        for parent in sorted(reverse[dependency]):
            if parent not in chains:
                chains[parent] = chains[dependency] + [parent]
                pending.append(parent)
    return chains


def frontend_commands(root: Path = ROOT) -> dict[str, list[list[str]]]:
    scripts = json.loads((root / "frontend/package.json").read_text())["scripts"]

    def expand(name: str, stack: tuple[str, ...] = ()) -> list[list[str]]:
        if name in stack:
            raise ValueError(f"cyclic npm test script: {name}")
        result = []
        for command in scripts[name].split("&&"):
            argv = shlex.split(command.strip())
            if argv[:2] == ["npm", "run"]:
                result.extend(expand(argv[2], (*stack, name)))
            else:
                if any(token in argv for token in (";", "|", ">", "||")):
                    raise ValueError(f"unsupported test script: {name}")
                result.append(argv)
        return result

    # E2E needs a running product and separate browser authorization/data.
    # These commands retain the existing offline full-suite boundary.
    commands = {name: expand(name) for name in sorted(scripts)
                if name.startswith("test:") and not name.startswith("test:e2e")}
    # A test file that no npm script names still belongs to the offline suite,
    # so full runs and full fallbacks execute it directly.
    named = {"frontend/" + arg for values in commands.values() for argv in values for arg in argv}
    for path in sorted(frontend_paths(root)):
        if FRONTEND_TEST.search(path) and "/e2e/" not in path and path not in named:
            commands["direct:" + path] = [["node", "--import", "tsx", path.removeprefix("frontend/")]]
    return commands


def build_plan(changed: list[str], root: Path = ROOT) -> dict:
    policy = json.loads((root / "scripts/dev/test_policy.json").read_text())
    modules = backend_modules(root)
    reasons: dict[str, list[str]] = {name: ["always: smoke"] for name in policy["smoke_modules"]}
    full_reasons = [p for p in changed if any(p.startswith(prefix) for prefix in policy["shared_prefixes"])
                    or Path(p).name in policy["shared_names"]
                    or (Path(p).name.startswith("__init__.") and p.startswith("backend/"))]
    py_changes = [p for p in changed if p.endswith(".py") and p.startswith(("backend/", "scripts/", "tasks/"))]
    frontend_changed = [p for p in changed if p.startswith("frontend/")]
    front_graph = frontend_graph(root) if frontend_changed and not full_reasons else {}
    if (py_changes or frontend_changed) and not full_reasons:
        graph, uncertain = python_graph(root)
        graph.update(front_graph)
        chains = affected_paths(graph, py_changes + frontend_changed)
        for module in modules:
            path = "backend/tests/" + module.replace(".", "/") + ".py"
            if path in chains:
                reasons[module] = chains[path]
        if uncertain:
            full_reasons.extend("unparseable: " + p for p in uncertain)
        for changed_path in py_changes:
            covered = any(chain[0] == changed_path for module, chain in reasons.items())
            if not covered and not changed_path.startswith(("backend/tests/", "tasks/")):
                full_reasons.append("no static test coverage: " + changed_path)
    non_python_backend = [p for p in changed if p.startswith(("backend/", "agent-runtime/", "third_party/", "infra/")) and not p.endswith(".py")]
    full_reasons.extend("shared/non-Python runtime asset: " + p for p in non_python_backend)
    for path in changed:
        if path.startswith("backend/tests/") and not (root / path).exists():
            full_reasons.append("deleted test module: " + path)
        elif (not path.startswith(("frontend/", "backend/", "docs/"))
              and Path(path).suffix in {".sh", ".py", ".js", ".mjs", ".ts", ".yaml", ".yml", ".toml"}
              and path not in py_changes):
            full_reasons.append("unmapped executable/configuration: " + path)
        elif Path(path).suffix in {".yaml", ".yml", ".toml"}:
            full_reasons.append("configuration: " + path)
        elif "manifest" in Path(path).name.lower() and not path.startswith(("docs/", "tasks/")):
            full_reasons.append("manifest: " + path)
    if full_reasons:
        reasons = {module: ["full fallback", *full_reasons] for module in modules}
    scripts = frontend_commands(root)
    registry_inputs = sorted(WORKSPACE_REGISTRY_INPUTS.intersection(changed))
    if registry_inputs and WORKSPACE_REGISTRY_TEST not in scripts:
        raise ValueError(f"missing workspace registry test: {WORKSPACE_REGISTRY_TEST}")
    selected_frontend = []
    frontend_reasons = {}
    if frontend_changed or full_reasons:
        if full_reasons:
            selected_frontend = list(scripts)
            frontend_reasons = {name: ["full fallback", *full_reasons] for name in scripts}
        else:
            chains = affected_paths(front_graph, frontend_changed)
            impacted = {p for p in chains if FRONTEND_TEST.search(p) and "/e2e/" not in p}
            candidates = {name: {"frontend/" + arg for argv in commands for arg in argv
                                  if "frontend/" + arg in impacted} for name, commands in scripts.items()}
            pending = set(impacted)
            while pending:
                available = [name for name, covered in candidates.items() if covered & pending]
                if not available:
                    # Unregistered tests run directly as an explicit command.
                    for path in sorted(pending):
                        key = "direct:" + path
                        scripts[key] = [["node", "--import", "tsx", path.removeprefix("frontend/")]]
                        selected_frontend.append(key)
                        frontend_reasons[key] = chains[path]
                    break
                name = min(available, key=lambda n: (len(scripts[n]) / len(candidates[n] & pending), n))
                selected_frontend.append(name)
                frontend_reasons[name] = [" -> ".join(chains[p]) for p in sorted(candidates[name] & pending)]
                pending -= candidates[name]
            if not impacted:
                selected_frontend = list(scripts)
                frontend_reasons = {name: ["no static frontend test coverage", *frontend_changed] for name in scripts}
    if registry_inputs and WORKSPACE_REGISTRY_TEST not in selected_frontend:
        selected_frontend.append(WORKSPACE_REGISTRY_TEST)
        frontend_reasons[WORKSPACE_REGISTRY_TEST] = registry_inputs
    commands = []
    seen = set()
    for name in selected_frontend:
        for argv in scripts[name]:
            key = tuple(argv)
            if key not in seen:
                seen.add(key)
                commands.append({"argv": argv, "script": name})
    return dict(changed=changed, full=bool(full_reasons), full_reasons=full_reasons,
                modules=sorted(reasons), reasons=reasons,
                frontend_scripts=selected_frontend, frontend_reasons=frontend_reasons,
                frontend_commands=commands, typecheck=bool(frontend_changed or full_reasons),
                agent_runtime=bool(full_reasons or any(p.startswith(("agent-runtime/", "third_party/")) for p in changed)))
