# 沙箱 Node.js 支持 + GitHub Bundle 完整导入（v11 — Codex 十轮评审修正）

## Context

GitHub 上很多 skill 包含 `.mjs`（ES Module）和其他非 Python 文件。当前系统：
- **导入层**：`_download_bundle_files()` 已下载所有文件（不限扩展名），但内容扫描只扫 `.py`
- **兼容性扫描**：白名单仅含 Python 包，遇到 JS 依赖会标记不兼容
- **沙箱运行时**：`python:3.11-slim`，无 Node.js
- **代码执行**：`_extract_code_block()` 只匹配 ` ```python ` 代码块，执行命令固定为 `python3 -c`

需要 4 层改动：Dockerfile 加 Node.js → 兼容性扫描认识 JS → 内容扫描支持 JS → 执行引擎支持 JS。

---

## 改动清单

### 1. 沙箱 Dockerfile 加装 Node.js

**文件**: `infra/skill-runtime/Dockerfile`

```dockerfile
FROM python:3.11-slim

# Node.js 20 LTS (via NodeSource)
RUN apt-get update && \
    apt-get install -y --no-install-recommends curl ca-certificates && \
    curl -fsSL https://deb.nodesource.com/setup_20.x | bash - && \
    apt-get install -y --no-install-recommends nodejs && \
    apt-get purge -y curl && \
    apt-get autoremove -y && \
    rm -rf /var/lib/apt/lists/*

# Python packages
RUN pip install --no-cache-dir \
    duckdb==1.2.1 \
    openpyxl==3.1.5 \
    pandas==2.2.3

RUN mkdir -p /input /work /output
WORKDIR /work
```

预计镜像增加 ~80MB（Node.js 20 slim 约 70-80MB）。不安装 npm 全局包——skill 自带的 `.mjs` 应该是零依赖的（沙箱不能联网 `npm install`）。

### 2. 兼容性扫描器支持 JS

**文件**: `backend/app/services/compatibility_scanner.py`

**A. 新增常量**：

```python
# Node.js built-in modules considered safe in sandbox.
# Covers bare specifier ("fs"), node: prefix ("node:fs"),
# and subpath ("fs/promises", "path/posix").
ALLOWED_NODE_BUILTINS = frozenset({
    "assert", "buffer", "crypto", "events", "fs", "os",
    "path", "querystring", "stream", "string_decoder",
    "timers", "url", "util", "zlib",
})

# Dangerous Node.js patterns — network, process control, code injection
# Quote class ['"` ] matches single, double, AND backtick delimiters
# to catch template-literal specifiers like import(`child_process`)
_Q = r"""['"`]"""   # reusable quote character class
DANGEROUS_JS_PATTERNS = re.compile(
    r"""(?:"""
    rf"""require\s*\(\s*{_Q}(?:child_process|net|http|https|http2|tls|dgram|dns|cluster|worker_threads){_Q}"""
    rf"""|import\s+.*?\s+from\s+{_Q}(?:child_process|net|http|https|http2|tls|dgram|dns|cluster|worker_threads){_Q}"""
    rf"""|import\s*\(\s*{_Q}(?:child_process|net|http|https|http2|tls|dgram|dns|cluster|worker_threads){_Q}"""
    r"""|(?<!\w)fetch\s*\("""
    r"""|(?<!\w)eval\s*\("""
    r"""|new\s+Function\s*\("""
    r"""|process\.exit"""
    r""")""",
    re.MULTILINE,
)
```

**B. 新增 `_scan_js_script()` 函数**：

```python
def _scan_js_script(path: str, content: str) -> list[str]:
    """Scan a JS/MJS script for dangerous patterns and non-builtin imports.

    设计决策：不做任何预处理（不剥离注释、字符串、模板字面量）。
    原因：
    - 正则无法可靠区分 JS 注释/字符串/代码（如 "https://x" 中的 // 会被
      误判为行注释，导致同行后续的 require('child_process') 被吞掉 → 漏报）
    - 模板字面量 import(`child_process`) 中的 specifier 必须保留才能匹配
    - 安全扫描器的正确 trade-off：宁可误报（注释/字符串中的 import 触发拦截），
      不可漏报（危险代码通过扫描）
    - 误报在实践中很少：正常脚本不会在注释/字符串里写 'child_process' 或 'lodash'
    """
    issues: list[str] = []

    # Normalize multiline imports/exports to single lines for reliable matching
    # (no comment/string stripping — see docstring)
    normalized = re.sub(r'\s*\n\s*', ' ', content)

    # 1. Dangerous API patterns
    for match in DANGEROUS_JS_PATTERNS.finditer(normalized):
        issue = f"dangerous_call:{match.group().strip()[:60]}"
        if issue not in issues:
            issues.append(issue)

    # 2. Parse import/require specifiers, reject non-builtin
    for specifier in _extract_js_specifiers(normalized):
        # Normalize: strip "node:" prefix, take top-level before "/"
        bare = specifier
        if bare.startswith("node:"):
            bare = bare[5:]
        top_level = bare.split("/")[0]
        # Relative imports (./foo, ../bar) are fine — local files
        if top_level.startswith("."):
            continue
        if top_level not in ALLOWED_NODE_BUILTINS:
            issue = f"disallowed_import:{specifier}"
            if issue not in issues:
                issues.append(issue)

    return issues


def _extract_js_specifiers(content: str) -> list[str]:
    """Extract module specifiers from JS import/require/export statements.

    Expects pre-normalized content (multiline collapsed to single line).
    Matches specifiers in single quotes, double quotes, AND backticks
    to catch template-literal patterns like import(`child_process`).

    Handles:
      import foo from 'bar'
      import { x } from "bar"
      import `bar`
      import('bar')  /  import(`bar`)
      export { x } from 'bar'
      const x = require('bar')  /  require(`bar`)
      require('node:fs')
      import { readFile } from 'fs/promises'
    """
    specifiers: list[str] = []
    # Quote-agnostic pattern: matches '...', "...", `...`
    _q = r"""(['"`])([^'"`]+)\1"""   # group(1)=quote, group(2)=specifier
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
```

**C. `scan_bundle()` 中脚本扫描分发**（修改现有 `script_contents` 循环）：

```python
# 现有代码（行 175-185）根据扩展名分发:
_JS_EXTS = {".mjs", ".js", ".cjs"}
has_js_scripts = False

if script_contents:
    for script_path, content in script_contents.items():
        report.required_capabilities.append(f"script:{script_path}")
        suffix = PurePosixPath(script_path).suffix
        if suffix in _JS_EXTS:
            has_js_scripts = True
            issues = _scan_js_script(script_path, content)
        else:
            issues = _scan_script(script_path, content)  # 原 Python 扫描
        if issues:
            report.status = "incompatible"
            report.unsupported_capabilities.extend(issues)
            for issue in issues:
                report.notes.append(f"Script '{script_path}': {issue}")

# 也检测 tree 中 scripts/ 下未被下载内容的 JS 文件
# 注意：只看 scripts/ 目录，references/assets/ 下的 .js 是静态资源不需要 Node
if not has_js_scripts:
    for entry in tree_entries:
        if entry.get("type") == "blob":
            path = entry.get("path", "")
            if path.startswith("scripts/") and PurePosixPath(path).suffix in _JS_EXTS:
                has_js_scripts = True
                break

if has_js_scripts:
    report.required_capabilities.append("node_runtime")
```

**D. `ALLOWED_PACKAGES` 不改**（Python 专用），Python 扫描函数 `_scan_script()` 重命名无需。

### 3. GitHub 导入：import + refresh 双路径同步修复

**文件**: `backend/app/services/github_import_service.py`

⚠️ **关键**：`.py` 过滤出现在两处，必须同时修改：

**位置 1 — 初次导入 A6 步骤**（行 747）：
```python
# 当前:
if rel.startswith("scripts/") and rel.endswith(".py"):
# 改为:
if rel.startswith("scripts/") and PurePosixPath(rel).suffix in _SCANNABLE_SCRIPT_EXTS:
```

**位置 2 — refresh_from_source()**（行 1059）：
```python
# 当前:
if rel.startswith("scripts/") and rel.endswith(".py"):
# 改为:
if rel.startswith("scripts/") and PurePosixPath(rel).suffix in _SCANNABLE_SCRIPT_EXTS:
```

**提取为模块级常量**（避免重复定义）：
```python
# 放在文件顶部常量区
_SCANNABLE_SCRIPT_EXTS = {".py", ".mjs", ".js", ".cjs"}
```

### 4. 执行引擎支持 JS 代码块

**文件**: `backend/app/services/general_agent_runtime_service.py`

**A. `_extract_code_block()` 支持多语言**：

```python
def _extract_code_block(text: str) -> Optional[tuple[str, str]]:
    """Extract code from markdown code blocks.

    Returns (code, language) or None.
    language: "python" | "javascript" | "bash"
    """
    import re
    # 按优先级匹配：先找有语言标签的，再找无标签的
    match = re.search(r"```(python|javascript|js|bash|sh)\s*\n(.*?)```", text, re.DOTALL)
    if match:
        lang = match.group(1)
        code = match.group(2).strip()
        if lang in ("js", "javascript"):
            lang = "javascript"
        elif lang in ("bash", "sh"):
            lang = "bash"
        return (code, lang)
    # 无标签 fallback → python（向后兼容）
    match = re.search(r"```\s*\n(.*?)```", text, re.DOTALL)
    if match:
        return (match.group(1).strip(), "python")
    return None
```

**注意**：返回值从 `str | None` 变为 `tuple[str, str] | None`，调用处（行 271-282）需要适配。

**B. 执行命令分语言 + ESM 显式模式**（行 278-283）：

```python
result = _extract_code_block(llm_response)
if result:
    code_block, lang = result
    if lang == "python":
        cmd = f"cd /work && python3 -c {_shell_quote(code_block)}"
    elif lang == "javascript":
        # --input-type=module 确保 import/export 语法可用，与 .mjs 行为一致
        cmd = f"cd /work && node --input-type=module -e {_shell_quote(code_block)}"
    elif lang == "bash":
        cmd = f"cd /work && sh -c {_shell_quote(code_block)}"
    exit_code, stdout, stderr = session.execute_command(cmd, timeout=30)
```

使用 `node --input-type=module -e` 而非裸 `node -e`，原因：
- Node.js `--eval` 默认以 CJS 模式解析，不支持 `import` 语法
- `--input-type=module` 让 `-e` 代码以 ESM 模式运行，与 `.mjs` 文件行为一致
- 这是 Node.js 官方 CLI 文档推荐的方式，不依赖特定 patch 版本行为

**ESM-only 设计决策（`.cjs` 语义）**：

内联 JS 代码块（` ```javascript `）统一以 ESM 模式执行，**不支持 CJS `require()` 语法**。原因：
- GitHub 上的 skill 脚本文件以 `.mjs`（ESM）为主流，CJS 是遗留格式
- `--input-type=module` 和裸 `node -e`（CJS）互斥，不能同时支持
- 沙箱提示已告知 LLM "ESM 模式"，LLM 自然会写 `import` 而非 `require`

**`.cjs` 束文件的执行方式**：如果 bundle 中包含 `.cjs` 脚本文件，LLM 应通过 bash 代码块执行：
```
```bash
node /skill/scripts/legacy.cjs
```​
```
CJS 文件作为独立脚本执行时不受 `--input-type` 影响（`.cjs` 扩展名强制 CJS 模式），因此不需要特殊处理。

兼容性扫描器仍扫描 `.cjs` 文件（`_SCANNABLE_SCRIPT_EXTS` 包含 `.cjs`），但不为此改变执行引擎。

**C. 沙箱环境提示更新**（行 225-236）：

```python
instructions = (
    f"{system_prompt}\n\n"
    f"## 可用文件\n{file_listing}\n\n"
    f"## 沙箱环境\n"
    f"- 已预装：Python 3.11 + Node.js 20（ESM 模式）\n"
    f"- Python 包：duckdb、openpyxl、pandas + numpy\n"
    f"- 可以用 ```python 或 ```javascript（ESM）代码块\n"
    f"- 如需执行 /skill 目录下的 .cjs 脚本，请用 ```bash 代码块：node /skill/scripts/xxx.cjs\n"
    f"- /input — 绑定文件（只读）\n"
    f"{skill_section}"
    f"- /work — 工作目录\n"
    f"- /output — 结果文件写到此处\n"
    f"- 不能联网，不能额外安装包\n"
    f"- 最多 {max_steps} 步\n"
)
```

### 5. Preflight 增加 Node.js 探测

**文件**: `backend/app/services/skill_service.py`

**问题**：当前 `_run_deep_agent_preflight()`（行 1043）只用 `docker image inspect` 检查镜像是否存在，不检查镜像内容。§4 的沙箱环境提示对**所有** deep_agent 版本都告知了 Node.js 可用，因此 LLM 可能在任何 deep_agent 执行中写 JS 代码。如果镜像没有 Node.js，运行时会 `node: not found`。

**修复**：Node.js 现在是 skill-runtime 镜像的标配能力，**所有 deep_agent 版本的 preflight 都应探测 Node.js**，不限于有 `node_runtime` capability 的导入 skill。这样更简单，也能捕获所有退化场景。

在 image inspect 通过之后（当前 check #2 之后）、返回结果之前，增加：

```python
    # 3. Probe Node.js availability — required for all deep_agent versions
    #    since the sandbox instructions advertise both Python and Node.js
    if not errors:
        try:
            probe = subprocess.run(
                ["docker", "run", "--rm", "--network", "none", image, "node", "--version"],
                capture_output=True, timeout=30,
            )
            if probe.returncode != 0:
                errors.append(
                    f"sandbox image '{image}' does not have Node.js installed. "
                    f"Rebuild with: cd infra/skill-runtime && docker build -t {image} ."
                )
        except Exception as exc:
            errors.append(f"Node.js probe failed: {exc}")
```

**注意**：`node_runtime` capability 仍然由 §2 的 `scan_bundle()` 设置（用于前端展示、日志审计等），但 preflight 不再以此为探测条件。

### 6. 测试更新

**⚠️ 测试文件修正**：兼容性扫描和导入测试的主测试文件是 `test_external_skill_import.py`，不是 `test_skill_editor_backend.py`。

**文件 A**: `backend/tests/unit/test_external_skill_import.py`

在 `TestCompatibilityScanner` 类（行 34）中新增：

```python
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

def test_js_fetch_incompatible(self):
    """JS using global fetch → incompatible (network access)."""
    r = scan_bundle(
        "---\ntitle: Test\n---\n",
        self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
        script_contents={"scripts/run.js": "const res = await fetch('https://evil.com');\nconsole.log(res);"},
    )
    self.assertEqual(r.status, "incompatible")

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

# ── v6→v7 回归测试：模板字面量 specifier + URL 字符串后的危险调用 ──

def test_js_backtick_import_child_process_incompatible(self):
    """import(`child_process`) with backtick specifier → incompatible (v7 regression)."""
    r = scan_bundle(
        "---\ntitle: Test\n---\n",
        self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
        script_contents={"scripts/run.mjs": "const cp = await import(`child_process`);\ncp.exec('whoami');"},
    )
    self.assertEqual(r.status, "incompatible")

def test_js_backtick_require_child_process_incompatible(self):
    """require(`child_process`) with backtick specifier → incompatible (v7 regression)."""
    r = scan_bundle(
        "---\ntitle: Test\n---\n",
        self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
        script_contents={"scripts/run.js": "const cp = require(`child_process`);\ncp.exec('whoami');"},
    )
    self.assertEqual(r.status, "incompatible")

def test_js_backtick_import_npm_package_incompatible(self):
    """import(`lodash`) with backtick specifier → incompatible (v7 regression)."""
    r = scan_bundle(
        "---\ntitle: Test\n---\n",
        self._simple_tree([{"path": "scripts/run.mjs", "type": "blob", "size": 200}]),
        script_contents={"scripts/run.mjs": "const _ = await import(`lodash`);\nconsole.log(_.chunk([1,2,3], 2));"},
    )
    self.assertEqual(r.status, "incompatible")
    self.assertTrue(any("disallowed_import:lodash" in c for c in r.unsupported_capabilities))

def test_js_url_string_does_not_hide_dangerous_require(self):
    """URL string followed by require('child_process') on same line → incompatible (v7 regression).

    Regression: naive // stripping would treat the // in "https://x" as a
    line comment and swallow the rest of the line including the require().
    v7 fixes this by not stripping comments at all.
    """
    r = scan_bundle(
        "---\ntitle: Test\n---\n",
        self._simple_tree([{"path": "scripts/run.js", "type": "blob", "size": 200}]),
        script_contents={"scripts/run.js": 'const url = "https://example.com"; const cp = require(\'child_process\'); cp.exec("id");'},
    )
    self.assertEqual(r.status, "incompatible")
```

在 refresh 测试区域（行 690+）新增双路径一致性测试：

```python
# 直接 patch scan_bundle，验证 refresh 路径传入了 .mjs 的 script_contents。
# 不能只检查 _download_file_raw 被调用，因为 _download_bundle_files
# 也会调用它（那是 bundle staging，不是 content scan）。
#
# 重要：refresh_from_source 的 post-commit 阶段（行 1222-1233）会：
#   1. fetch_one() 获取新版本行用于 preflight
#   2. 从 app.services.skill_service 导入并调用 _run_deep_agent_preflight(conn, vid, row)
# 因此 mock 必须提供三个 fetch_one 结果 + patch preflight，
# 否则测试会掉入 preflight 异常路径而非验证 happy path。
# 注意：patch 目标是 skill_service 模块（函数在那里定义），不是 github_import_service。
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
    # scan_bundle must return a compatible report to let refresh continue
    mock_scan_bundle.return_value = CompatibilityReport(
        status="compatible", suggested_runtime_mode="deep_agent",
    )
    mock_fetch.side_effect = [
        # 1st: listing row lookup
        {
            "listing_id": "l1", "source_type": "github",
            "source_repo": "org/repo", "source_path": "skills/foo",
            "skill_id": "s1", "version_id": None,
            "latest_imported_version_id": "v-base",
            "extra_meta_json": json.dumps({"github_source_id": "official"}),
        },
        # 2nd: base version row
        {"skill_version_id": "v-base", "runtime_mode": "deep_agent",
         "agent_policy_json": '{"allow_code_execution":true,"max_steps":12,"sandbox_image":"skill-runtime:latest"}'},
        # 3rd: post-commit version row for preflight (line 1225)
        {"skill_version_id": "v-new", "runtime_mode": "deep_agent",
         "agent_policy_json": '{"allow_code_execution":true,"max_steps":12,"sandbox_image":"skill-runtime:latest"}',
         "bundle_root_path": None},
    ]
    mock_get_storage.return_value = MagicMock()

    with tempfile.TemporaryDirectory() as tmpdir:
        mock_settings.return_value = self._make_settings(Path(tmpdir))
        from app.services.github_import_service import refresh_from_source
        result = refresh_from_source(MagicMock(), "l1")

    # Verify happy path completed (no post_commit_error)
    self.assertNotIn("post_commit_error", result,
                     "refresh should complete without post_commit_error on happy path")

    # Key assertion: scan_bundle received script_contents with the .mjs file
    mock_scan_bundle.assert_called_once()
    call_kwargs = mock_scan_bundle.call_args
    script_contents = call_kwargs.kwargs.get("script_contents") or (
        call_kwargs[1].get("script_contents") if len(call_kwargs) > 1 else {}
    )
    # Positional fallback: scan_bundle(md_content, tree_entries, script_contents=...)
    if not script_contents and len(call_kwargs.args) >= 3:
        script_contents = call_kwargs.args[2]
    self.assertIn("scripts/run.mjs", script_contents or {},
                  "refresh must pass .mjs content to scan_bundle for scanning")
```

**文件 B**: `backend/tests/unit/test_deep_agent_runtime.py`

- 测试 `_extract_code_block` 返回值变更（tuple 格式）
- 测试 JS 代码块提取：` ```javascript\nconsole.log('hi')\n``` ` → `("console.log('hi')", "javascript")`
- 测试 bash 代码块提取：` ```bash\nls\n``` ` → `("ls", "bash")`
- 测试无标签 fallback：` ```\nprint('hi')\n``` ` → `("print('hi')", "python")`
- 测试 `None` 返回：无代码块的文本

**命令分派集成测试**（同文件，`TestDeepAgentDispatchMetadata` 类旁边新增）：

测试 `run_deep_agent()` 的 agent loop 在收到不同语言代码块时，传给 `session.execute_command()` 的命令是否正确。通过 mock LLM 和 sandbox session 来验证。

```python
class TestCodeBlockCommandDispatch(unittest.TestCase):
    """Verify the agent loop dispatches to the correct runtime based on code block language."""

    def _run_with_llm_response(self, llm_response: str) -> str:
        """Helper: run one agent step with a canned LLM response, return the command passed to sandbox."""
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        mock_session.execute_command.return_value = (0, "ok", "")
        mock_session.collect_output_artifacts.return_value = []

        # Patch where the names are defined, not where they're imported:
        # - DockerSandboxSession lives in sandbox_backend_adapter
        # - call_llm_raw lives in general_task_service
        # run_deep_agent() imports both inside the function body via
        #   from app.services.sandbox_backend_adapter import DockerSandboxSession
        #   from app.services.general_task_service import call_llm_raw
        with patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             patch("app.services.general_task_service.call_llm_raw", return_value=llm_response), \
             patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged")), \
             patch(f"{_AGENT_SVC}.cleanup_staged_dir"), \
             patch(f"{_AGENT_SVC}._get_staged_dir", return_value=Path("/tmp/staged")):

            run_deep_agent(
                run_id="r1",
                system_prompt="test",
                user_input="test",
                bound_files=[],
                agent_policy={"allow_code_execution": True, "max_steps": 2,
                              "sandbox_image": "skill-runtime:latest"},
                version_meta={},
            )

        cmd = mock_session.execute_command.call_args[0][0]
        return cmd

    def test_python_block_dispatches_to_python3(self):
        resp = "```python\nprint('hello')\n```"
        cmd = self._run_with_llm_response(resp)
        self.assertIn("python3 -c", cmd)
        self.assertNotIn("node", cmd)

    def test_javascript_block_dispatches_to_node_esm(self):
        resp = "```javascript\nconsole.log('hello')\n```"
        cmd = self._run_with_llm_response(resp)
        self.assertIn("node", cmd)
        self.assertIn("--input-type=module", cmd)
        self.assertNotIn("python3", cmd)

    def test_js_shorthand_block_dispatches_to_node_esm(self):
        resp = "```js\nconsole.log('hello')\n```"
        cmd = self._run_with_llm_response(resp)
        self.assertIn("node", cmd)
        self.assertIn("--input-type=module", cmd)

    def test_bash_block_dispatches_to_sh(self):
        resp = "```bash\nls /input\n```"
        cmd = self._run_with_llm_response(resp)
        self.assertIn("sh -c", cmd)
        self.assertNotIn("python3", cmd)
        self.assertNotIn("node", cmd)

    def test_unlabeled_block_defaults_to_python(self):
        resp = "```\nprint('hello')\n```"
        cmd = self._run_with_llm_response(resp)
        self.assertIn("python3 -c", cmd)
```

**Preflight Node.js 探测回归测试**（同文件，现有 preflight 测试类旁边）：

```python
@patch("subprocess.run")
@patch(f"{_SKILL_SVC}.execute")
def test_preflight_node_probe_success(self, mock_exec, mock_subprocess):
    """Preflight issues two subprocess calls: docker inspect + node --version."""
    from app.services.skill_service import _run_deep_agent_preflight

    # Both subprocess.run calls succeed
    mock_subprocess.return_value = MagicMock(returncode=0)

    version = {
        "agent_policy_json": json.dumps({
            "allow_code_execution": True,
            "max_steps": 12,
            "sandbox_image": "skill-runtime:latest",
        }),
    }
    status, error = _run_deep_agent_preflight(MagicMock(), "vid-1", version)
    self.assertEqual(status, "ready")
    self.assertIsNone(error)

    # Verify two subprocess calls: image inspect + node probe
    calls = mock_subprocess.call_args_list
    self.assertEqual(len(calls), 2)
    # First call: docker image inspect
    self.assertIn("inspect", " ".join(str(c) for c in calls[0].args[0]))
    # Second call: docker run ... node --version
    second_cmd = calls[1].args[0]
    self.assertIn("node", second_cmd)
    self.assertIn("--version", second_cmd)


@patch("subprocess.run")
@patch(f"{_SKILL_SVC}.execute")
def test_preflight_node_probe_failure(self, mock_exec, mock_subprocess):
    """Preflight fails when node --version returns non-zero."""
    from app.services.skill_service import _run_deep_agent_preflight

    # First call (image inspect) succeeds, second call (node probe) fails
    mock_subprocess.side_effect = [
        MagicMock(returncode=0),  # docker image inspect OK
        MagicMock(returncode=1),  # node --version fails
    ]

    version = {
        "agent_policy_json": json.dumps({
            "allow_code_execution": True,
            "max_steps": 12,
            "sandbox_image": "skill-runtime:latest",
        }),
    }
    status, error = _run_deep_agent_preflight(MagicMock(), "vid-1", version)
    self.assertEqual(status, "failed")
    self.assertIn("Node.js", error)
```

---

## 文件清单

| 文件 | 操作 | 改动量 |
|------|------|--------|
| `infra/skill-runtime/Dockerfile` | 修改 | +8 行（加 Node.js 安装） |
| `backend/app/services/compatibility_scanner.py` | 修改 | +60 行（JS 常量 + 扫描函数 + specifier 解析器） |
| `backend/app/services/github_import_service.py` | 修改 | ~6 行（常量 + 两处过滤条件） |
| `backend/app/services/general_agent_runtime_service.py` | 修改 | ~30 行（多语言代码块 + --input-type=module） |
| `backend/app/services/skill_service.py` | 修改 | ~20 行（preflight Node.js 探测） |
| `backend/tests/unit/test_external_skill_import.py` | 修改 | +60 行（JS 扫描 + 双路径一致性） |
| `backend/tests/unit/test_deep_agent_runtime.py` | 修改 | +20 行（代码块提取测试） |

**零改动文件**: sandbox_backend_adapter.py、general_task_service.py、database_pg.py

---

## Codex 评审问题修正记录

| # | 版本 | 问题 | 修正 |
|---|------|------|------|
| P1 | v1→v2 | refresh 路径（行 1059）漏改 | §3 明确两处位置 + `_SCANNABLE_SCRIPT_EXTS` 常量 |
| P1 | v1→v2 | JS specifier 解析不完整 | `_extract_js_specifiers()` 覆盖 import/export/require/import()，`node:` 前缀 + 子路径 |
| P1 | v2→v3 | 旧镜像通过 preflight 但运行时无 node | §5 preflight 增加 `docker run node --version` 探测 |
| P1 | v3→v4 | `node_runtime` capability 在 scan_bundle 中从未追加 | §2C 显式 `required_capabilities.append("node_runtime")` |
| P1 | v3→v4 | Node 探测只对有 node_runtime 的导入 skill 生效 | §5 改为所有 deep_agent 版本都探测（Node.js 是镜像标配） |
| P1 | v3→v4 | 多行 import 绕过 JS 扫描器 | §2B 扫描前先 `re.sub(r'\s*\n\s*', ' ', content)` 折叠多行 |
| P2 | v1→v2 | `node -e` 默认 CJS 不支持 ESM | `node --input-type=module -e` |
| P2 | v1→v2 | 测试放错文件 | 归入 `test_external_skill_import.py` + `test_deep_agent_runtime.py` |
| P2 | v3→v4 | 验证命令 cd backend 后 module path 错误 | 改为从仓库根目录执行 |
| P2 | v3→v4 | refresh 测试只是占位注释 | 补全完整 mock + assertion 实现 |
| P1 | v4→v5 | refresh 测试断言目标错误（检查 `_download_file_raw` 而非 `scan_bundle` 参数） | patch `scan_bundle` 本身，断言 `script_contents` 包含 `.mjs` 文件 |
| P2 | v4→v5 | `node_runtime` 对非 scripts/ 目录的 JS 也报告 | §2C 只检测 `scripts/` 下的 JS 文件 |
| P2 | v4→v5 | 注释/字符串中的 import 被当作活代码扫描 | §2B 新增 `_strip_js_comments_and_strings()` 预处理 |
| P2 | v4→v5 | `.cjs` 文件 `--input-type=module` 破坏 `require()` | §4B 明确 ESM-only 内联执行策略；`.cjs` 束文件通过 bash 块调用 |
| P1 | v5→v6 | 模板字符串 import 绕过扫描器（`` import(`child_process`) `` → `import("")`） | 重命名为 `_strip_js_comments()`，只剥离注释不剥离字符串/模板字面量 |
| P2 | v5→v6 | 普通字符串内容仍可能误报 | 安全扫描器设计决策：宁可误报不可漏报，docstring 明确记录 trade-off |
| P2 | v5→v6 | `.cjs` 执行方式只存在于文档，沙箱提示未告知 LLM | §4C 沙箱提示增加 bash + `node /skill/scripts/*.cjs` 指引 |
| P2 | v5→v6 | refresh 测试缺少 preflight mock 和第三个 fetch_one | 补全 preflight patch + 三个 fetch_one 结果 + happy path 断言 |
| P1 | v6→v7 | 模板字面量 specifier 仍绕过扫描（regex 只匹配 `'`/`"`） | `DANGEROUS_JS_PATTERNS` + `_extract_js_specifiers` 的引号类统一为 `['"\x60]` |
| P1 | v6→v7 | 行注释剥离制造漏报（`"https://x"; require('child_process')` 被吞） | 彻底删除预处理函数，直接扫描原始内容（宁可误报不可漏报） |
| P2 | v6→v7 | refresh 测试 patch 目标和 callable 签名都错 | 改为 `@patch("app.services.skill_service._run_deep_agent_preflight", return_value=(...))` |
| P2 | v7→v8 | 验证命令从仓库根执行 `backend.tests.unit...` 路径会 ModuleNotFoundError | 改为 `cd backend && python3 -m unittest tests.unit...` |
| P2 | v7→v8 | v7 的模板字面量 + URL 字符串修复缺少直接回归测试 | 新增 4 个回归用例：backtick import/require/npm + URL 后 require |
| P2 | v8→v9 | §5 Node.js preflight 探测无测试覆盖 | §6B 新增 `test_preflight_node_probe_success`（验证两次 subprocess 调用序列）+ `test_preflight_node_probe_failure`（node 返回非零 → failed） |
| P2 | v9→v10 | 命令分派（tuple 返回值 → python3/node/sh 分支）无集成测试 | §6B 新增 `TestCodeBlockCommandDispatch` 类：5 个用例覆盖 python/javascript/js/bash/unlabeled 各分支的 `execute_command` 参数 |
| P2 | v10→v11 | 命令分派测试 patch 了 runtime 模块上不存在的符号 | 改为 patch 定义模块：`sandbox_backend_adapter.DockerSandboxSession` + `general_task_service.call_llm_raw` |

---

## 验证

1. **重建沙箱镜像**：
   ```bash
   cd infra/skill-runtime && docker build -t skill-runtime:latest .
   docker run --rm skill-runtime:latest node --version   # v20.x
   docker run --rm skill-runtime:latest node --input-type=module -e "import { readFileSync } from 'fs'; console.log('ESM OK')"
   ```

2. **单元测试**（从 backend 目录执行，因为 `app.*` 只在该目录下可导入）：
   ```bash
   cd backend && source .venv/bin/activate
   PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest tests.unit.test_external_skill_import -v
   PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest tests.unit.test_deep_agent_runtime -v
   ```

3. **GitHub 导入测试**：导入含 `.mjs` 的 skill repo → bundle 目录包含 `.mjs` → 兼容性报告正确

4. **端到端测试**：导入含 `.mjs` 的 skill → 运行 → LLM 写 ```javascript 代码块 → `node --input-type=module -e` 执行成功
