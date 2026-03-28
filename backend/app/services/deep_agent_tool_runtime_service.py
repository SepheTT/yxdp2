"""Tool-runtime execution path for imported deep_agent bundle skills.

This runner is intentionally isolated from the legacy code-block deep agent
path so new protocol failures cannot regress existing skills.
"""
from __future__ import annotations

import json
import logging
import re
import shlex
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Optional
from zipfile import BadZipFile, ZipFile

from app.core.config import get_settings
from app.core.database import utc_now_iso
from app.services.general_agent_runtime_service import (
    DeepAgentError,
    _persist_artifacts,
    cleanup_staged_dir,
    stage_input_files,
)

logger = logging.getLogger(__name__)

_WRITE_FILE_MAX_CHARS = 256 * 1024
_READ_FILE_MAX_CHARS = 12_000
_MAX_LIST_ENTRIES = 200
_MAX_PROTOCOL_ERRORS = 2
_TOOL_RUNTIME_DEFAULT_MAX_TOKENS = 4000
_CONSTRAINED_HTML_MAX_TOKENS = 3000
_MAX_CONSTRAINED_STALL_ROUNDS = 3
_CONSTRAINED_HTML_MIN_WRITES = 2
_MAX_CONSTRAINED_PREWRITE_ROUNDS = 3
_EXECUTE_COMMAND_MAX_SECONDS = 30


def _shell_quote(value: str) -> str:
    return shlex.quote(value)


def _normalize_runtime_path(path: str, *, allowed_roots: tuple[str, ...]) -> str:
    raw = str(path or "").strip()
    if not raw.startswith("/"):
        raise ValueError("path must be absolute")
    pure = PurePosixPath(raw)
    if ".." in pure.parts:
        raise ValueError(f"path traversal is not allowed: {raw}")
    normalized = str(pure)
    if normalized != "/" and normalized.endswith("/"):
        normalized = normalized.rstrip("/")
    if not any(normalized == root or normalized.startswith(root + "/") for root in allowed_roots):
        raise ValueError(f"path not allowed: {raw}")
    return normalized


def _normalize_cwd(path: str) -> str:
    raw = str(path or "/work").strip() or "/work"
    return _normalize_runtime_path(raw, allowed_roots=("/work", "/skill/scripts"))


def _contains_code_block(text: str) -> bool:
    return "```" in (text or "")


def _runtime_file_display_name(file_meta: dict[str, Any]) -> str:
    return str(
        file_meta.get("_staged_name")
        or file_meta.get("original_name")
        or Path(str(file_meta.get("stored_path") or "")).name
        or "uploaded-file"
    )


def _count_pptx_slides(path: Path) -> int | None:
    try:
        with ZipFile(path) as archive:
            count = sum(
                1
                for name in archive.namelist()
                if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)
            )
        return count or None
    except (OSError, BadZipFile):
        return None


def _pick_constrained_theme(user_input: str) -> str:
    text = str(user_input or "").lower()
    if any(token in text for token in ("dark", "schol", "research", "paper", "academic")):
        return "scholarly dark"
    if any(token in text for token in ("editorial", "bright", "light", "magazine", "warm")):
        return "editorial light"
    return "clean tech"


def _extract_expected_output_path(user_input: str) -> str | None:
    match = re.search(r"/output/[^\s'\"`]+\.html\b", str(user_input or ""), flags=re.IGNORECASE)
    if match:
        return match.group(0)
    return None


def _infer_tool_runtime_strategy(
    *,
    user_input: str,
    runtime_files: list[dict] | None,
    version_meta: dict | None,
) -> dict[str, Any]:
    strategy: dict[str, Any] = {
        "constrained_html_mode": False,
        "expected_output_path": _extract_expected_output_path(user_input),
    }
    if not runtime_files or not version_meta:
        return strategy

    bundle_root = Path(str(version_meta.get("bundle_root_path") or "")).resolve()
    extract_script = bundle_root / "scripts" / "extract-pptx.py"
    if not extract_script.is_file():
        return strategy

    text = str(user_input or "").lower()
    requests_html = any(token in text for token in (".html", " html", "html ", "slide deck", "presentation"))
    if not requests_html:
        return strategy

    ppt_file: dict[str, Any] | None = None
    for file_meta in runtime_files:
        name = _runtime_file_display_name(file_meta)
        suffix = Path(name).suffix.lower()
        if suffix in {".pptx", ".ppt"}:
            ppt_file = file_meta
            break
    if ppt_file is None:
        return strategy

    path = Path(str(ppt_file.get("stored_path") or "")).resolve()
    size_bytes: int | None = None
    slide_count: int | None = None
    try:
        size_bytes = path.stat().st_size
    except OSError:
        size_bytes = None
    if path.suffix.lower() == ".pptx" and path.is_file():
        slide_count = _count_pptx_slides(path)

    is_large_deck = False
    if slide_count is not None:
        is_large_deck = slide_count >= 10
    elif size_bytes is not None:
        is_large_deck = size_bytes >= 50_000
    if not is_large_deck:
        return strategy

    if slide_count is not None and slide_count >= 18:
        target_slide_plan = "6-8"
    elif slide_count is not None and slide_count >= 12:
        target_slide_plan = "6-7"
    else:
        target_slide_plan = "5-6"

    strategy.update(
        {
            "constrained_html_mode": True,
            "source_name": _runtime_file_display_name(ppt_file),
            "source_slide_count": slide_count,
            "source_size_bytes": size_bytes,
            "theme": _pick_constrained_theme(user_input),
            "target_slide_plan": target_slide_plan,
            "style_file_budget": 2,
            "minimum_output_writes": _CONSTRAINED_HTML_MIN_WRITES,
        }
    )
    return strategy


def _build_constrained_html_section(strategy: dict[str, Any] | None) -> str:
    if not strategy or not strategy.get("constrained_html_mode"):
        return ""

    source_name = str(strategy.get("source_name") or "源 deck")
    slide_count = strategy.get("source_slide_count")
    source_desc = f"`{source_name}`"
    if isinstance(slide_count, int) and slide_count > 0:
        source_desc += f"（约 {slide_count} 页）"
    expected_output = str(strategy.get("expected_output_path") or "/output/result.html")
    target_slide_plan = str(strategy.get("target_slide_plan") or "6-8")
    theme = str(strategy.get("theme") or "clean tech")
    style_budget = int(strategy.get("style_file_budget") or 2)
    min_writes = int(strategy.get("minimum_output_writes") or _CONSTRAINED_HTML_MIN_WRITES)

    return (
        "\n## HTML 受限模式\n"
        f"- 已检测到大体量 PPT/PPTX -> HTML 任务：{source_desc}。\n"
        f"- 默认把源 deck 压缩为 {target_slide_plan} 个目标 slides；除非用户明确要求，不要保留全部原页数。\n"
        f"- 默认视觉方向：`{theme}`。优先使用简单稳定的布局，不要在风格选择上空转很多轮。\n"
        "- 执行顺序固定：1) 执行提取脚本 2) 分段读取 extracted JSON 3) write_file 创建 HTML skeleton "
        "4) write_file(append=true) 分 2-3 批追加 slide sections 5) 追加 closing markup / navigation script "
        "6) 必要时再做一次轻量验证。\n"
        f"- 在完成第 3 步之前，最多只读 {style_budget} 个样式/模板参考文件；不要为了挑风格反复读取大量文档。\n"
        f"- 预期输出路径：`{expected_output}`。在至少写入 {min_writes} 次这个 HTML 文件之前，不要输出最终总结。\n"
        "- 优先使用简单结构：标题、概览/时间线、2-3 个核心内容 slide、结尾。\n"
        "- 如果一时拿不准下一步，就继续做最小必要的 tool call，不要连续多个无工具回合。\n"
    )


def _build_constrained_tool_nudge(
    strategy: dict[str, Any],
    *,
    extraction_done: bool,
    html_output_write_count: int,
) -> str:
    expected_output = str(strategy.get("expected_output_path") or "/output/result.html")
    source_name = str(strategy.get("source_name") or "source deck")
    min_writes = int(strategy.get("minimum_output_writes") or _CONSTRAINED_HTML_MIN_WRITES)

    if not extraction_done:
        return (
            "[系统] HTML 受限模式未完成。下一步必须先执行提取脚本，例如 "
            f"`python3 /skill/scripts/extract-pptx.py /input/{source_name} /work/extracted`。"
            "不要输出总结，也不要输出代码块。"
        )
    if html_output_write_count <= 0:
        return (
            f"[系统] HTML 受限模式未完成。下一步必须先对 `{expected_output}` 执行一次 `write_file` 创建 skeleton，"
            "不要继续长时间构思。"
        )
    if html_output_write_count < min_writes:
        return (
            f"[系统] HTML 受限模式未完成。你已经写了 skeleton，下一步必须继续 "
            f"`write_file(append=true)` 为 `{expected_output}` 追加 slide sections 或 closing markup。"
        )
    return (
        f"[系统] HTML 受限模式仍在执行。继续完成必要的 tool call；确认 `{expected_output}` 写完后再输出最终总结。"
    )


def _build_constrained_html_skeleton(strategy: dict[str, Any]) -> str:
    expected_output = str(strategy.get("expected_output_path") or "/output/result.html")
    source_name = str(strategy.get("source_name") or "source deck")
    title = Path(expected_output).stem.replace("-", " ").replace("_", " ").strip() or "HTML Deck"
    theme = str(strategy.get("theme") or "clean tech").lower()
    if theme == "scholarly dark":
        body_bg = "#0b1020"
        panel_bg = "rgba(15, 23, 42, 0.82)"
        border = "rgba(148, 163, 184, 0.26)"
        text = "#e5eefb"
        muted = "#9fb2d3"
        accent = "#7dd3fc"
    elif theme == "editorial light":
        body_bg = "#f7f1e7"
        panel_bg = "rgba(255, 252, 247, 0.92)"
        border = "rgba(120, 98, 71, 0.18)"
        text = "#2d2218"
        muted = "#6a5844"
        accent = "#c26b2f"
    else:
        body_bg = "#08111f"
        panel_bg = "rgba(10, 25, 47, 0.84)"
        border = "rgba(96, 165, 250, 0.24)"
        text = "#e8f1ff"
        muted = "#97a9c7"
        accent = "#38bdf8"

    return (
        "<!DOCTYPE html>\n"
        "<html lang=\"zh-CN\">\n"
        "<head>\n"
        "  <meta charset=\"UTF-8\" />\n"
        "  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\" />\n"
        f"  <title>{title}</title>\n"
        "  <style>\n"
        "    :root {\n"
        f"      --bg: {body_bg};\n"
        f"      --panel: {panel_bg};\n"
        f"      --border: {border};\n"
        f"      --text: {text};\n"
        f"      --muted: {muted};\n"
        f"      --accent: {accent};\n"
        "    }\n"
        "    * { box-sizing: border-box; }\n"
        "    body {\n"
        "      margin: 0;\n"
        "      font-family: \"Helvetica Neue\", \"PingFang SC\", \"Microsoft YaHei\", sans-serif;\n"
        "      background: radial-gradient(circle at top, rgba(56, 189, 248, 0.12), transparent 28%), var(--bg);\n"
        "      color: var(--text);\n"
        "    }\n"
        "    main {\n"
        "      width: min(1180px, calc(100vw - 48px));\n"
        "      margin: 0 auto;\n"
        "      padding: 40px 0 56px;\n"
        "    }\n"
        "    .slide {\n"
        "      min-height: 88vh;\n"
        "      margin: 0 0 24px;\n"
        "      padding: 44px;\n"
        "      border: 1px solid var(--border);\n"
        "      border-radius: 28px;\n"
        "      background: var(--panel);\n"
        "      backdrop-filter: blur(10px);\n"
        "      display: grid;\n"
        "      gap: 20px;\n"
        "      align-content: start;\n"
        "    }\n"
        "    .eyebrow {\n"
        "      font-size: 12px;\n"
        "      letter-spacing: 0.24em;\n"
        "      text-transform: uppercase;\n"
        "      color: var(--accent);\n"
        "    }\n"
        "    h1, h2, h3, p, li { margin: 0; }\n"
        "    h1 { font-size: clamp(40px, 5vw, 72px); line-height: 0.96; }\n"
        "    h2 { font-size: clamp(28px, 3vw, 44px); }\n"
        "    p, li { font-size: 18px; line-height: 1.7; color: var(--muted); }\n"
        "    ul { margin: 0; padding-left: 1.2em; display: grid; gap: 10px; }\n"
        "    .meta { display: flex; gap: 16px; flex-wrap: wrap; color: var(--muted); font-size: 14px; }\n"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        "  <main>\n"
        "    <section class=\"slide hero\">\n"
        "      <div class=\"eyebrow\">Tool Runtime HTML Deck</div>\n"
        f"      <h1>{title}</h1>\n"
        "      <p>Summarized slide deck generated from the uploaded presentation.</p>\n"
        "      <div class=\"meta\">\n"
        f"        <span>Source: {source_name}</span>\n"
        f"        <span>Theme: {theme}</span>\n"
        "      </div>\n"
        "    </section>\n"
    )


def _should_auto_bootstrap_constrained_html(
    *,
    strategy: dict[str, Any],
    extraction_done: bool,
    html_output_write_count: int,
    auto_bootstrap_written: bool,
    prewrite_rounds_since_extraction: int,
) -> bool:
    if not strategy.get("constrained_html_mode"):
        return False
    if not extraction_done or html_output_write_count > 0 or auto_bootstrap_written:
        return False
    return prewrite_rounds_since_extraction >= _MAX_CONSTRAINED_PREWRITE_ROUNDS


def _should_block_skill_read_after_bootstrap(
    *,
    strategy: dict[str, Any],
    auto_bootstrap_written: bool,
    html_output_write_count: int,
    path: str,
) -> bool:
    if not strategy.get("constrained_html_mode"):
        return False
    if not auto_bootstrap_written:
        return False
    if html_output_write_count >= int(strategy.get("minimum_output_writes") or _CONSTRAINED_HTML_MIN_WRITES):
        return False
    return path.startswith("/skill/")


def _build_bundle_file_hints(version_meta: dict | None) -> str:
    if not version_meta:
        return ""
    bundle_root = str(version_meta.get("bundle_root_path") or "").strip()
    if not bundle_root:
        return ""
    root = Path(bundle_root)
    if not root.is_dir():
        return ""

    hints: list[str] = []
    try:
        for child in sorted(root.iterdir()):
            if child.is_file():
                hints.append(f"- /skill/{child.name}")
            elif child.is_dir() and child.name in {"scripts", "references", "assets"}:
                for sub in sorted(child.iterdir()):
                    if sub.is_file():
                        hints.append(f"- /skill/{child.name}/{sub.name}")
                    if len(hints) >= 20:
                        break
            if len(hints) >= 20:
                break
    except OSError:
        return ""

    if not hints:
        return ""
    lines = "\n".join(hints[:20])
    return f"\n## 关键 Bundle 文件\n{lines}\n"


def _build_relative_path_hints(version_meta: dict | None) -> str:
    if not version_meta:
        return ""
    bundle_root = str(version_meta.get("bundle_root_path") or "").strip()
    if not bundle_root:
        return ""
    root = Path(bundle_root)
    if not root.is_dir():
        return ""

    examples: list[str] = []
    try:
        for child in sorted(root.iterdir()):
            if not child.is_file():
                continue
            if child.name in {"SKILL.md", "README.md", "LICENSE"}:
                continue
            examples.append(f"- `{child.name}` 表示 `/skill/{child.name}`")
            if len(examples) >= 8:
                break
    except OSError:
        return ""

    if not examples:
        return ""
    lines = "\n".join(examples)
    return f"\n## 相对路径解析示例\n{lines}\n"


def _build_tool_runtime_prompt(
    *,
    base_prompt: str,
    bound_files: list[dict],
    runtime_files: list[dict] | None,
    version_meta: dict,
    agent_policy: dict,
    strategy: dict[str, Any] | None = None,
) -> str:
    settings = get_settings()
    capabilities = (version_meta.get("required_capabilities") or []) if version_meta else []
    has_node = "node_runtime" in capabilities

    file_lines = [
        f"- /input/{bf.get('_staged_name') or bf.get('original_name', Path(bf['stored_path']).name)}"
        for bf in bound_files
    ]
    if runtime_files:
        file_lines.extend(
            f"- /input/{rf.get('_staged_name') or rf.get('original_name', Path(rf['stored_path']).name)}  [用户上传]"
            for rf in runtime_files
        )
    file_listing = "\n".join(file_lines) or "- /input 目录当前为空"
    entrypoint_hints = version_meta.get("entrypoint_hints") or []
    entrypoint_section = ""
    if entrypoint_hints:
        hint_lines = "\n".join(f"- {item}" for item in entrypoint_hints[:8])
        entrypoint_section = f"\n## 建议入口脚本\n{hint_lines}\n"
    bundle_file_section = _build_bundle_file_hints(version_meta)
    relative_path_section = _build_relative_path_hints(version_meta)

    skill_dir = version_meta.get("bundle_root_path") if version_meta else None
    skill_section = "- 技能资源在 /skill 目录下（只读），包含脚本、参考文件和资源\n" if skill_dir else ""

    runtime_line = "- 已预装：Python 3.11\n"
    if has_node:
        runtime_line = "- 已预装：Python 3.11 + Node.js 20\n"

    from app.services.sandbox_build_service import get_active_packages_for_prompt

    pkgs = get_active_packages_for_prompt()
    py_pkgs = pkgs.get("python", [])
    npm_pkgs = pkgs.get("npm", [])
    py_pkg_line = f"- Python 包：{'、'.join(py_pkgs[:20])}{'等' if len(py_pkgs) > 20 else ''}\n" if py_pkgs else ""
    npm_pkg_line = f"- Node.js 全局包：{'、'.join(npm_pkgs)}\n" if has_node and npm_pkgs else ""

    tool_rules = (
        "\n## 执行协议\n"
        "- 当前运行协议是 tool_runtime_v1，只允许使用 function/tool calls。\n"
        "- 严禁输出 ```python、```bash、```javascript 或任何 fenced code block 作为执行方式。\n"
        "- 你拥有且仅拥有 4 个工具：read_file、write_file、list_files、execute_command。\n"
        "- 优先复用 /skill/scripts、/skill/references、/skill/assets 中已有资源，不要重写已有脚本逻辑。\n"
        "- 当 SKILL.md 提到相对文件名时，默认按 `/skill/<文件名>` 解析；只有明确出现子目录时，才去读 `/skill/<子目录>/<文件>`。\n"
        "- 如果关键 Bundle 文件列表里已经列出某个顶层文件，就直接读取那个确切路径；不要先尝试 `/skill/references/<文件名>`、`/skill/assets/<文件名>` 之类的变体。\n"
        "- 如果不确定文件到底在 `/skill` 根目录还是某个子目录，先调用 list_files，不要猜路径。\n"
        "- 运行 /skill/scripts 下的脚本时，优先显式使用解释器：python3 /skill/scripts/foo.py、node /skill/scripts/foo.mjs、bash /skill/scripts/foo。\n"
        "- 不要依赖 chmod 修改 /skill 下文件权限；/skill 是只读挂载。\n"
        "- 只允许写 /work 或 /output；绝不能写 /skill 或 /input。\n"
        "- **最终产物文件**（.pptx、.docx、.xlsx、.html、.pdf 等用户需要下载的文件）**必须写到 /output/ 目录**。/work/ 仅用于中间临时文件。如果 SKILL.md 指定的输出路径在 /work 下，你仍然必须在最后把产物复制或直接写到 /output/。\n"
        "- 读取大文件时，使用 read_file(path, offset, max_chars) 分段读取，不要反复读取同一段。\n"
        "- 写大文件时，先用 write_file 创建文件，再用 write_file(append=true) 逐段追加；单次写入尽量控制在几十 KB。\n"
        f"- execute_command 的 timeout_seconds 最大只支持 {_EXECUTE_COMMAND_MAX_SECONDS} 秒；更长任务要拆成多步，不要假设 60 秒或更久会生效。\n"
        "- 对于 HTML、Markdown、JSON 等较长产物，不要尝试在单个 assistant 回合里生成完整文件；先写骨架，再分轮追加内容。\n"
        "- 生成大文件时，每一轮最多做一个 write_file，并优先按逻辑块追加，例如 head/style、slide sections、tail/script。\n"
        "- 优先复用模板、脚本和已有文件，不要为简单文件操作再生成额外代码。\n"
        "- 如果工具返回错误，先修正参数、路径或执行顺序，不要退回代码块模式。\n"
        "- 所有必要工具步骤完成后，再输出最终自然语言答复。\n"
    )

    env_rules = (
        f"{base_prompt}\n\n"
        "## 可用文件\n"
        f"{file_listing}\n\n"
        f"{entrypoint_section}"
        f"{bundle_file_section}"
        f"{relative_path_section}"
        "## 沙箱环境\n"
        f"{runtime_line}"
        f"{py_pkg_line}"
        f"{npm_pkg_line}"
        "- /input — 绑定文件（只读）\n"
        f"{skill_section}"
        "- /work — 工作目录（可写）\n"
        "- /output — 结果目录（可写）\n"
        f"{'- 已启用联网，可进行 HTTP 请求' if agent_policy.get('network_enabled') else '- 不能联网，不能额外安装包'}\n"
        f"- 最多 {agent_policy.get('max_steps', 12)} 个工具步骤\n"
    )
    constrained_section = _build_constrained_html_section(strategy)
    return env_rules + tool_rules + constrained_section


def _build_tool_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a text file from /skill, /input, /work, or /output.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "offset": {
                            "type": "integer",
                            "default": 0,
                            "description": "Optional character offset for chunked reading.",
                        },
                        "max_chars": {
                            "type": "integer",
                            "default": _READ_FILE_MAX_CHARS,
                            "description": "Maximum characters to read in this chunk.",
                        },
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "Write a UTF-8 text file to /work or /output. For large outputs, create the file first and then append more chunks with append=true.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                        "overwrite": {"type": "boolean", "default": True},
                        "append": {
                            "type": "boolean",
                            "default": False,
                            "description": "Append content instead of replacing the file.",
                        },
                    },
                    "required": ["path", "content"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_files",
                "description": "List files in a directory under /skill, /input, /work, or /output.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "recursive": {"type": "boolean", "default": False},
                        "max_entries": {"type": "integer", "default": 200},
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "execute_command",
                "description": f"Execute a shell command inside the sandbox using /work or /skill/scripts as cwd. timeout_seconds is capped at {_EXECUTE_COMMAND_MAX_SECONDS}.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string"},
                        "cwd": {"type": "string", "default": "/work"},
                        "timeout_seconds": {"type": "integer", "default": _EXECUTE_COMMAND_MAX_SECONDS},
                    },
                    "required": ["command"],
                },
            },
        },
    ]


def run_tool_runtime_agent(
    *,
    run_id: str,
    system_prompt: str,
    user_input: str,
    bound_files: list[dict],
    agent_policy: dict,
    version_meta: dict,
    llm_config: Optional[dict] = None,
    runtime_files: list[dict] | None = None,
    progress_callback: Optional[Callable[[dict[str, Any]], None]] = None,
) -> dict:
    """Run imported bundle skills with structured tool-calling in the sandbox."""
    settings = get_settings()
    image = agent_policy.get("sandbox_image") or settings.sandbox_image
    timeout = settings.sandbox_timeout_seconds
    max_steps = int(agent_policy.get("max_steps", 12) or 12)

    input_dir = stage_input_files(run_id, bound_files, runtime_files=runtime_files)
    run_staged_dir = Path(settings.sandbox_staged_dir) / run_id
    output_dir = run_staged_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    sandbox_session_id = str(uuid.uuid4())
    warnings: list[str] = []
    trace_steps: list[dict[str, Any]] = []
    artifacts: list[dict] = []
    total_start = time.monotonic()
    strategy = _infer_tool_runtime_strategy(
        user_input=user_input,
        runtime_files=runtime_files,
        version_meta=version_meta,
    )

    llm_kwargs: dict[str, Any] = {"max_tokens": _TOOL_RUNTIME_DEFAULT_MAX_TOKENS}
    if llm_config:
        llm_kwargs = {
            "model": llm_config.get("model", "") or "",
            "temperature": llm_config.get("temperature"),
            "max_tokens": llm_config.get("max_tokens") or _TOOL_RUNTIME_DEFAULT_MAX_TOKENS,
        }
    if strategy.get("constrained_html_mode"):
        llm_kwargs["max_tokens"] = min(int(llm_kwargs.get("max_tokens") or _TOOL_RUNTIME_DEFAULT_MAX_TOKENS), _CONSTRAINED_HTML_MAX_TOKENS)

    def emit(event_type: str, status: str, label: str, *, detail: str = "", payload: dict | None = None) -> None:
        if progress_callback is None:
            return
        try:
            progress_callback(
                {
                    "event_type": event_type,
                    "status": status,
                    "label": label,
                    "detail": detail,
                    "payload": payload or {},
                }
            )
        except Exception:
            logger.exception("tool runtime progress callback failed for run %s", run_id)

    try:
        from app.services.general_task_service import _call_llm_with_tools
        from app.services.sandbox_backend_adapter import create_sandbox_session

        with create_sandbox_session(
            image=image,
            input_dir=str(input_dir),
            skill_dir=version_meta.get("bundle_root_path"),
            timeout=agent_policy.get("timeout_override") or timeout,
            network_disabled=not agent_policy.get("network_enabled", True),
        ) as session:
            prompt = _build_tool_runtime_prompt(
                base_prompt=system_prompt,
                bound_files=bound_files,
                runtime_files=runtime_files,
                version_meta=version_meta,
                agent_policy=agent_policy,
                strategy=strategy,
            )
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": prompt},
                {"role": "user", "content": user_input},
            ]
            tool_schemas = _build_tool_schemas()
            tool_calls_executed = 0
            protocol_errors = 0
            output_text = ""
            constrained_stall_rounds = 0
            extraction_done = False
            html_output_write_count = 0
            auto_bootstrap_written = False
            prewrite_rounds_since_extraction = 0

            for round_idx in range(max_steps + 6):
                emit("llm_round_started", "running", f"第 {round_idx + 1} 轮", payload={"round": round_idx + 1})
                response = _call_llm_with_tools(messages, tool_schemas, **llm_kwargs)
                tool_calls = response.get("tool_calls") or []
                content = str(response.get("content") or "").strip()

                if not tool_calls:
                    if _contains_code_block(content):
                        protocol_errors += 1
                        warnings.append("tool_runtime_protocol_error: code_block_detected")
                        trace_steps.append(
                            {
                                "step": round_idx + 1,
                                "tool": "protocol_error",
                                "error": "code_block_detected",
                                "timestamp": utc_now_iso(),
                            }
                        )
                        messages.append({"role": "assistant", "content": content})
                        messages.append(
                            {
                                "role": "user",
                                "content": (
                                    _build_constrained_tool_nudge(
                                        strategy,
                                        extraction_done=extraction_done,
                                        html_output_write_count=html_output_write_count,
                                    )
                                    if strategy.get("constrained_html_mode")
                                    else "[系统] 当前运行协议只允许 tool calls，不允许代码块。请改用 read_file、write_file、list_files、execute_command。"
                                ),
                            }
                            )
                        if protocol_errors > _MAX_PROTOCOL_ERRORS:
                            raise DeepAgentError(
                                "tool runtime protocol violation: repeated code block output",
                                partial_trace={
                                    "steps": trace_steps,
                                    "total_duration_ms": int((time.monotonic() - total_start) * 1000),
                                },
                            )
                        continue
                    protocol_errors = 0

                    if (
                        strategy.get("constrained_html_mode")
                        and extraction_done
                        and html_output_write_count == 0
                        and not auto_bootstrap_written
                    ):
                        expected_output = str(strategy.get("expected_output_path") or "/output/result.html")
                        skeleton = _build_constrained_html_skeleton(strategy)
                        emit(
                            "tool_call_started",
                            "running",
                            "write_file(auto)",
                            payload={"tool": "write_file", "path": expected_output, "mode": "bootstrap"},
                        )
                        step_start = time.monotonic()
                        ok, err = session.write_text_file(expected_output, skeleton, append=False)
                        duration_ms = int((time.monotonic() - step_start) * 1000)
                        auto_payload = {
                            "ok": ok,
                            "path": expected_output,
                            "auto_bootstrap": True,
                            "duration_ms": duration_ms,
                        }
                        if not ok:
                            auto_payload["error"] = err
                        trace_steps.append(
                            {
                                "step": tool_calls_executed + 1,
                                "tool": "write_file(auto)",
                                "args": {"path": expected_output, "auto_bootstrap": "true"},
                                "result_preview": json.dumps(auto_payload, ensure_ascii=False)[:800],
                                "duration_ms": duration_ms,
                                "timestamp": utc_now_iso(),
                            }
                        )
                        emit(
                            "tool_call_finished" if ok else "tool_call_failed",
                            "done" if ok else "error",
                            "write_file(auto)",
                            detail=(err or "")[:200],
                            payload={"tool": "write_file", "path": expected_output, "auto_bootstrap": True},
                        )
                        messages.append({"role": "assistant", "content": content or None})
                        if ok:
                            auto_bootstrap_written = True
                            html_output_write_count = 1
                            warnings.append("tool_runtime_constrained_html_autobootstrap")
                            messages.append(
                                {
                                    "role": "user",
                                    "content": (
                                        f"[系统] 已为你创建 `{expected_output}` 的基础 skeleton。"
                                        "下一步不要重写整文件；请直接使用 `write_file(append=true)` 追加 slide sections，"
                                        "最后再追加 closing markup。"
                                    ),
                                }
                            )
                            continue
                        messages.append(
                            {
                                "role": "user",
                                "content": (
                                    f"[系统] 自动创建 `{expected_output}` skeleton 失败：{err or 'unknown error'}。"
                                    "请立即改用 `write_file` 自己创建 skeleton。"
                                ),
                            }
                        )
                        constrained_stall_rounds += 1
                        if constrained_stall_rounds > _MAX_CONSTRAINED_STALL_ROUNDS:
                            raise DeepAgentError(
                                "tool runtime constrained html stalled before artifact was ready",
                                partial_trace={"steps": trace_steps},
                            )
                        continue

                    if strategy.get("constrained_html_mode") and html_output_write_count < int(
                        strategy.get("minimum_output_writes") or _CONSTRAINED_HTML_MIN_WRITES
                    ):
                        constrained_stall_rounds += 1
                        warnings.append("tool_runtime_constrained_html_stall")
                        trace_steps.append(
                            {
                                "step": round_idx + 1,
                                "tool": "constrained_guidance",
                                "error": "final_answer_before_html_ready",
                                "timestamp": utc_now_iso(),
                            }
                        )
                        messages.append({"role": "assistant", "content": content or None})
                        messages.append(
                            {
                                "role": "user",
                                "content": _build_constrained_tool_nudge(
                                    strategy,
                                    extraction_done=extraction_done,
                                    html_output_write_count=html_output_write_count,
                                ),
                            }
                        )
                        if constrained_stall_rounds > _MAX_CONSTRAINED_STALL_ROUNDS:
                            raise DeepAgentError(
                                "tool runtime constrained html stalled before artifact was ready",
                                partial_trace={"steps": trace_steps},
                            )
                        continue

                    output_text = content or "任务完成。"
                    break
                constrained_stall_rounds = 0
                protocol_errors = 0

                remaining_tool_budget = max_steps - tool_calls_executed
                if remaining_tool_budget <= 0:
                    raise DeepAgentError(
                        f"tool runtime exceeded max_steps ({max_steps})",
                        partial_trace={"steps": trace_steps},
                    )
                if len(tool_calls) > remaining_tool_budget:
                    warnings.append("tool_runtime_tool_call_batch_truncated")
                    trace_steps.append(
                        {
                            "step": tool_calls_executed + 1,
                            "tool": "tool_call_batch_truncated",
                            "requested_tool_calls": len(tool_calls),
                            "remaining_tool_budget": remaining_tool_budget,
                            "timestamp": utc_now_iso(),
                        }
                    )
                    tool_calls = tool_calls[:remaining_tool_budget]

                messages.append(
                    {
                        "role": "assistant",
                        "content": content or None,
                        "tool_calls": tool_calls,
                    }
                )
                blocked_after_bootstrap = False

                for tool_call in tool_calls:
                    tool_calls_executed += 1

                    function = tool_call.get("function", {})
                    tool_name = function.get("name", "")
                    try:
                        tool_args = json.loads(function.get("arguments") or "{}")
                    except (json.JSONDecodeError, TypeError) as exc:
                        tool_result = json.dumps({"ok": False, "error": f"参数 JSON 解析失败: {exc}"}, ensure_ascii=False)
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tool_call.get("id"),
                                "content": tool_result,
                            }
                        )
                        continue

                    step_start = time.monotonic()
                    # Public-ready payload: allowlist fields only, no args.content or raw command
                    _public_payload: dict[str, Any] = {"tool": tool_name}
                    if tool_name == "read_file":
                        _public_payload["path"] = str(tool_args.get("path", ""))[:160]
                        if tool_args.get("offset"):
                            _public_payload["offset"] = tool_args["offset"]
                        if tool_args.get("max_chars"):
                            _public_payload["max_chars"] = tool_args["max_chars"]
                    elif tool_name == "write_file":
                        _public_payload["path"] = str(tool_args.get("path", ""))[:160]
                        _public_payload["append"] = bool(tool_args.get("append"))
                        _public_payload["mode"] = "append" if tool_args.get("append") else "overwrite"
                    elif tool_name == "list_files":
                        _public_payload["path"] = str(tool_args.get("path", ""))[:160]
                        _public_payload["recursive"] = bool(tool_args.get("recursive"))
                    elif tool_name == "execute_command":
                        _public_payload["cwd"] = str(tool_args.get("cwd", "/work"))[:160]
                        _public_payload["command_preview"] = str(tool_args.get("command", ""))[:160]
                    emit("tool_call_started", "running", tool_name, payload=_public_payload)

                    try:
                        if tool_name == "read_file":
                            path = _normalize_runtime_path(tool_args.get("path", ""), allowed_roots=("/skill", "/input", "/work", "/output", "/tmp"))
                            offset = max(0, int(tool_args.get("offset") or 0))
                            max_chars = int(tool_args.get("max_chars") or _READ_FILE_MAX_CHARS)
                            max_chars = max(1, min(max_chars, _READ_FILE_MAX_CHARS))
                            if _should_block_skill_read_after_bootstrap(
                                strategy=strategy,
                                auto_bootstrap_written=auto_bootstrap_written,
                                html_output_write_count=html_output_write_count,
                                path=path,
                            ):
                                tool_payload = {
                                    "ok": False,
                                    "path": path,
                                    "offset": offset,
                                    "max_chars": max_chars,
                                    "error": "auto-bootstrap 已创建 skeleton；不要继续读取 /skill 模板或样式文件，请直接 write_file(append=true) 追加 slide sections",
                                }
                                blocked_after_bootstrap = True
                                warnings.append("tool_runtime_constrained_html_blocked_skill_read_after_bootstrap")
                            else:
                                ok, payload = session.read_text_file(path, max_chars=max_chars, offset=offset)
                                tool_payload = {"ok": ok, "path": path, "offset": offset, "max_chars": max_chars}
                                if ok:
                                    tool_payload["content"] = payload
                                else:
                                    tool_payload["error"] = payload
                        elif tool_name == "write_file":
                            path = _normalize_runtime_path(tool_args.get("path", ""), allowed_roots=("/work", "/output", "/tmp"))
                            content_to_write = str(tool_args.get("content") or "")
                            overwrite = bool(tool_args.get("overwrite", True))
                            append_mode = bool(tool_args.get("append", False))
                            if len(content_to_write) > _WRITE_FILE_MAX_CHARS:
                                tool_payload = {"ok": False, "path": path, "error": f"content too large (> {_WRITE_FILE_MAX_CHARS} chars)"}
                            else:
                                if append_mode:
                                    ok, err = session.write_text_file(path, content_to_write, append=True)
                                    tool_payload = {"ok": ok, "path": path, "append": True}
                                    if not ok:
                                        tool_payload["error"] = err
                                else:
                                    exists, _ = session.read_text_file(path, max_chars=1)
                                    if exists and not overwrite:
                                        tool_payload = {"ok": False, "path": path, "error": "file already exists and overwrite=false"}
                                    else:
                                        ok, err = session.write_text_file(path, content_to_write, append=False)
                                        tool_payload = {"ok": ok, "path": path}
                                        if not ok:
                                            tool_payload["error"] = err
                        elif tool_name == "list_files":
                            path = _normalize_runtime_path(tool_args.get("path", ""), allowed_roots=("/skill", "/input", "/work", "/output", "/tmp"))
                            recursive = bool(tool_args.get("recursive", False))
                            max_entries = int(tool_args.get("max_entries") or _MAX_LIST_ENTRIES)
                            max_entries = max(1, min(max_entries, _MAX_LIST_ENTRIES))
                            ok, items, err = session.list_directory(path, recursive=recursive, max_entries=max_entries)
                            tool_payload = {"ok": ok, "path": path}
                            if ok:
                                tool_payload["entries"] = items
                            else:
                                tool_payload["error"] = err
                        elif tool_name == "execute_command":
                            command = str(tool_args.get("command") or "").strip()
                            cwd = _normalize_cwd(tool_args.get("cwd", "/work"))
                            timeout_seconds = int(tool_args.get("timeout_seconds") or _EXECUTE_COMMAND_MAX_SECONDS)
                            timeout_seconds = max(1, min(timeout_seconds, _EXECUTE_COMMAND_MAX_SECONDS))
                            if not command:
                                tool_payload = {"ok": False, "error": "command is required"}
                            else:
                                exit_code, stdout, stderr = session.execute_command(
                                    f"cd {_shell_quote(cwd)} && {command}",
                                    timeout=timeout_seconds,
                                )
                                offload_path = None
                                if session.last_stdout_was_truncated:
                                    offload_path = f"/work/tool_runtime_step_{tool_calls_executed}_stdout.txt"
                                    if not session.offload_last_stdout(offload_path):
                                        offload_path = None
                                tool_payload = {
                                    "ok": exit_code == 0,
                                    "cwd": cwd,
                                    "command": command[:200],
                                    "exit_code": exit_code,
                                    "stdout": stdout[:4000],
                                    "stderr": stderr[:2000],
                                    "stdout_truncated": bool(session.last_stdout_was_truncated),
                                }
                                if offload_path:
                                    tool_payload["stdout_offload_path"] = offload_path
                        else:
                            tool_payload = {"ok": False, "error": f"未知工具: {tool_name}"}
                    except Exception as exc:  # noqa: BLE001
                        tool_payload = {"ok": False, "error": str(exc)}

                    duration_ms = int((time.monotonic() - step_start) * 1000)
                    trace_steps.append(
                        {
                            "step": tool_calls_executed,
                            "tool": tool_name,
                            "args": {k: str(v)[:200] for k, v in tool_args.items()},
                            "result_preview": json.dumps(tool_payload, ensure_ascii=False)[:800],
                            "duration_ms": duration_ms,
                            "timestamp": utc_now_iso(),
                        }
                    )
                    tool_result = json.dumps(tool_payload, ensure_ascii=False)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call.get("id"),
                            "content": tool_result,
                        }
                    )
                    if tool_payload.get("ok"):
                        if tool_name == "execute_command":
                            command = str(tool_args.get("command") or "")
                            if "extract-pptx.py" in command:
                                extraction_done = True
                        elif tool_name == "read_file":
                            path = str(tool_payload.get("path") or "")
                            if path.endswith("/extracted-slides.json"):
                                extraction_done = True
                        elif tool_name == "write_file":
                            path = str(tool_payload.get("path") or "")
                            if path.startswith("/output/") and path.lower().endswith(".html"):
                                html_output_write_count += 1
                                prewrite_rounds_since_extraction = 0
                                if not strategy.get("expected_output_path"):
                                    strategy["expected_output_path"] = path
                    # Build public-ready finished/failed payload with stats
                    _finish_payload: dict[str, Any] = {
                        "tool": tool_name,
                        "duration_ms": duration_ms,
                        "ok": bool(tool_payload.get("ok")),
                    }
                    # Carry forward path/command for display context
                    if tool_name in ("read_file", "write_file", "list_files"):
                        _finish_payload["path"] = str(tool_args.get("path", ""))[:160]
                    if tool_name == "write_file":
                        _finish_payload["append"] = bool(tool_args.get("append"))
                        _finish_payload["mode"] = "append" if tool_args.get("append") else "overwrite"
                    if tool_name == "execute_command":
                        _finish_payload["command_preview"] = str(tool_args.get("command", ""))[:160]
                        _finish_payload["exit_code"] = tool_payload.get("exit_code", "")
                    # Stats from result
                    if tool_name == "read_file" and tool_payload.get("ok"):
                        content = tool_payload.get("content", "")
                        _finish_payload["chars_read"] = len(content) if isinstance(content, str) else 0
                    elif tool_name == "write_file" and tool_payload.get("ok"):
                        _finish_payload["chars_written"] = len(str(tool_args.get("content", "")))
                    elif tool_name == "list_files" and tool_payload.get("ok"):
                        entries = tool_payload.get("entries", [])
                        _finish_payload["entries_count"] = len(entries) if isinstance(entries, list) else 0

                    emit(
                        "tool_call_finished" if tool_payload.get("ok") else "tool_call_failed",
                        "done" if tool_payload.get("ok") else "error",
                        tool_name,
                        detail=(tool_payload.get("error") or "")[:200],
                        payload=_finish_payload,
                    )

                if blocked_after_bootstrap:
                    expected_output = str(strategy.get("expected_output_path") or "/output/result.html")
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"[系统] `{expected_output}` 的 skeleton 已经存在。"
                                "不要再读取 `/skill` 下的模板或样式文件；下一步直接对该 HTML 执行 `write_file(append=true)`，"
                                "追加一批 slide sections 或 closing markup。"
                            ),
                        }
                    )

                if extraction_done and html_output_write_count == 0 and not auto_bootstrap_written:
                    prewrite_rounds_since_extraction += 1
                    if _should_auto_bootstrap_constrained_html(
                        strategy=strategy,
                        extraction_done=extraction_done,
                        html_output_write_count=html_output_write_count,
                        auto_bootstrap_written=auto_bootstrap_written,
                        prewrite_rounds_since_extraction=prewrite_rounds_since_extraction,
                    ):
                        expected_output = str(strategy.get("expected_output_path") or "/output/result.html")
                        skeleton = _build_constrained_html_skeleton(strategy)
                        emit(
                            "tool_call_started",
                            "running",
                            "write_file(auto)",
                            payload={"tool": "write_file", "path": expected_output, "mode": "bootstrap"},
                        )
                        step_start = time.monotonic()
                        ok, err = session.write_text_file(expected_output, skeleton, append=False)
                        duration_ms = int((time.monotonic() - step_start) * 1000)
                        auto_payload = {
                            "ok": ok,
                            "path": expected_output,
                            "auto_bootstrap": True,
                            "duration_ms": duration_ms,
                            "reason": "prewrite_round_limit",
                        }
                        if not ok:
                            auto_payload["error"] = err
                        trace_steps.append(
                            {
                                "step": tool_calls_executed + 1,
                                "tool": "write_file(auto)",
                                "args": {"path": expected_output, "auto_bootstrap": "true", "reason": "prewrite_round_limit"},
                                "result_preview": json.dumps(auto_payload, ensure_ascii=False)[:800],
                                "duration_ms": duration_ms,
                                "timestamp": utc_now_iso(),
                            }
                        )
                        emit(
                            "tool_call_finished" if ok else "tool_call_failed",
                            "done" if ok else "error",
                            "write_file(auto)",
                            detail=(err or "")[:200],
                            payload={"tool": "write_file", "path": expected_output, "auto_bootstrap": True, "reason": "prewrite_round_limit"},
                        )
                        if ok:
                            auto_bootstrap_written = True
                            html_output_write_count = 1
                            prewrite_rounds_since_extraction = 0
                            warnings.append("tool_runtime_constrained_html_autobootstrap")
                            messages.append(
                                {
                                    "role": "user",
                                    "content": (
                                        f"[系统] 提取后已经过多轮仍未开始写 `{expected_output}`，"
                                        "我已为你创建基础 skeleton。下一步请直接使用 `write_file(append=true)` 追加 slide sections，"
                                        "不要再继续只读参考文件。"
                                    ),
                                }
                            )
                            continue
                        prewrite_rounds_since_extraction += 1
                        if prewrite_rounds_since_extraction > _MAX_CONSTRAINED_STALL_ROUNDS:
                            raise DeepAgentError(
                                "tool runtime constrained html stalled before artifact was ready",
                                partial_trace={"steps": trace_steps},
                            )
            else:
                raise DeepAgentError(
                    "tool runtime exhausted without final answer",
                    partial_trace={"steps": trace_steps},
                )

            artifacts = session.collect_output_artifacts(str(output_dir))

            # Fallback: if /output/ is empty, rescue common artifact files from /work/
            if not artifacts:
                _RESCUE_EXTS = {".pptx", ".docx", ".xlsx", ".pdf", ".html", ".zip", ".csv"}
                rescue_ok, rescue_entries, _ = session.list_directory("/work", recursive=True, max_entries=500)
                if rescue_ok:
                    rescued = []
                    for entry in rescue_entries:
                        name = entry.get("name", "")
                        rel_path = entry.get("path", "")
                        if entry.get("type") == "file" and any(name.lower().endswith(ext) for ext in _RESCUE_EXTS):
                            # Copy from /work to /output via execute_command
                            src = f"/work/{rel_path}" if rel_path else f"/work/{name}"
                            dst = f"/output/{name}"
                            session.execute_command(f"cp {_shell_quote(src)} {_shell_quote(dst)}", timeout=10)
                            rescued.append(dst)
                    if rescued:
                        warnings.append(f"产物文件未写入 /output，已从 /work 自动救回 {len(rescued)} 个文件")
                        artifacts = session.collect_output_artifacts(str(output_dir))

        if artifacts:
            artifacts = _persist_artifacts(run_id, output_dir, artifacts)
            for art in artifacts:
                emit(
                    "artifact_collected",
                    "done",
                    "artifact_collected",
                    payload={
                        "name": art.get("name"),
                        "path": art.get("path"),
                        "size_bytes": art.get("size_bytes"),
                    },
                )

    except DeepAgentError:
        raise
    except Exception as exc:
        logger.exception("Tool runtime execution failed for run %s", run_id)
        raise DeepAgentError(
            f"tool runtime failed: {exc}",
            partial_trace={"steps": trace_steps},
        ) from exc
    finally:
        cleanup_staged_dir(run_id)

    emit("completed", "done", "completed", payload={"artifacts": len(artifacts)})
    total_duration_ms = int((time.monotonic() - total_start) * 1000)
    return {
        "output": output_text,
        "artifacts": artifacts,
        "warnings": warnings,
        "trace": {
            "steps": trace_steps,
            "total_duration_ms": total_duration_ms,
            "protocol": "tool_runtime_v1",
            "tool_steps": len(trace_steps),
        },
        "sandbox_session_id": sandbox_session_id,
    }
