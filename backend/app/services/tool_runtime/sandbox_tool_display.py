from __future__ import annotations

import re
import shlex
from pathlib import PurePosixPath
from typing import Any


def runtime_filename_only(value: Any) -> str:
    raw = str(value or "").strip().replace("\\", "/")
    if not raw:
        return ""
    return PurePosixPath(raw).name or raw


def runtime_command_parts(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def runtime_command_option(command: str, flag: str) -> str:
    parts = runtime_command_parts(command)
    for idx, part in enumerate(parts):
        if part == flag and idx + 1 < len(parts):
            return str(parts[idx + 1] or "").strip()
        if part.startswith(f"{flag}="):
            return part.split("=", 1)[1].strip()
    return ""


def runtime_script_display(command: str) -> tuple[str, str]:
    command = str(command or "").strip()
    if not command:
        return "", ""
    if "parse_ppi_prescriptions.py" in command:
        source = runtime_filename_only(runtime_command_option(command, "--input"))
        output = runtime_filename_only(runtime_command_option(command, "--output"))
        if source and output:
            return "解析 PPI 处方表", f"{source} → {output}"
        return "解析 PPI 处方表", source or output
    if "ppi_review_tools.py" in command:
        if "normalize-prescription" in command:
            return "规范化处方", ""
        if "query-indication" in command:
            return "查询适应证依据", ""
        if "query-ddi" in command:
            return "查询相互作用", ""
        if "query-dose-regimen" in command:
            return "查询用法用量依据", ""
        if "query-administration" in command:
            return "查询给药约束", ""
        if "search-kb" in command:
            return "检索知识库线索", ""
        if "resolve-lead" in command:
            return "解析证据线索", ""
        if "get-evidence" in command:
            return "读取证据原文", ""
        return "执行 PPI 点评工具", ""
    if "validate_result.py" in command:
        return "校验输出结果", runtime_filename_only(command.split()[-1])
    if "match_rules.py" in command:
        return "匹配医保规则", ""
    if "evaluate_deterministic.py" in command:
        return "执行确定性评估", ""
    if "collect_evidence.py" in command:
        return "收集申诉证据", ""
    if "assemble_report.py" in command:
        return "生成报告", ""
    if "wc -c" in command and "tail -c" in command:
        match = re.search(r"(?:wc -c|tail -c \d+)\s+(\S+)", command)
        return "检查结果文件摘要", runtime_filename_only(match.group(1)) if match else "结果文件"

    parts = runtime_command_parts(command)
    script = next((part for part in parts if part.endswith(".py")), "")
    return ("执行脚本", runtime_filename_only(script)) if script else ("执行脚本", "")


def runtime_file_purpose(path: str) -> str:
    normalized = str(path or "").replace("\\", "/")
    if normalized == "/input" or normalized.startswith("/input/"):
        return "输入文件"
    if normalized == "/output" or normalized.startswith("/output/"):
        return "结果文件"
    if normalized == "/skill" or normalized.startswith("/skill/"):
        return "Skill 文件"
    if normalized == "/work" or normalized.startswith("/work/"):
        return "工作文件"
    return "文件"


def display_execute_command(args: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, str]:
    payload = payload if isinstance(payload, dict) else {}
    title, summary = runtime_script_display(str(args.get("command") or payload.get("command") or ""))
    return (
        {"display_title": title or "执行脚本", "display_summary": summary}
        if summary
        else {"display_title": title or "执行脚本"}
    )


def display_read_file(args: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, str]:
    payload = payload if isinstance(payload, dict) else {}
    path = str(args.get("path") or payload.get("path") or "")
    parts = [runtime_filename_only(path) or runtime_file_purpose(path)]
    offset = args.get("offset", payload.get("offset"))
    max_chars = args.get("max_chars", payload.get("max_chars"))
    try:
        offset_int = int(offset or 0)
    except (TypeError, ValueError):
        offset_int = 0
    try:
        max_chars_int = int(max_chars or 0)
    except (TypeError, ValueError):
        max_chars_int = 0
    if offset_int > 0:
        parts.append(f"从第 {offset_int} 字符继续读取")
    if max_chars_int > 0:
        parts.append(f"最多 {max_chars_int} 字符")
    content = payload.get("content")
    if isinstance(content, str) and content:
        parts.append(f"已读取 {len(content)} 字符")
    return {"display_title": "读取文件", "display_summary": " · ".join(part for part in parts if part)}


def display_write_file(args: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, str]:
    payload = payload if isinstance(payload, dict) else {}
    path = str(args.get("path") or payload.get("path") or "")
    filename = runtime_filename_only(path) or runtime_file_purpose(path)
    append = bool(args.get("append") or payload.get("append"))
    return {
        "display_title": "写入结果文件",
        "display_summary": f"{filename} · {'追加内容' if append else '写入内容'}",
    }


def display_list_files(args: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, str]:
    payload = payload if isinstance(payload, dict) else {}
    path = str(args.get("path") or payload.get("path") or "")
    entries = payload.get("entries")
    summary = f"{runtime_file_purpose(path)}目录"
    if isinstance(entries, list):
        summary = f"{summary} · {len(entries)} 项"
    return {"display_title": "列出文件", "display_summary": summary}
