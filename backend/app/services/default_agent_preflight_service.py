from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal


Route = Literal["direct_chat", "agent_run"]


@dataclass(frozen=True)
class DefaultAgentPreflightDecision:
    route: Route
    reason: str
    matched_rule: str
    confidence: str


_LONG_MESSAGE_THRESHOLD = 240

_BULLET_RE = re.compile(r"(^|\n)\s*(?:[-*•]|\d+[.)、])\s+")

_AGENT_KEYWORD_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "planning_or_tasks",
        (
            "计划",
            "规划",
            "拆解",
            "步骤",
            "任务",
            "待办",
            "流程",
            "方案",
            "roadmap",
        ),
    ),
    (
        "research_or_comparison",
        (
            "调研",
            "研究",
            "搜索",
            "联网",
            "查资料",
            "浏览",
            "对比",
            "比较",
            "评估",
            "审计",
            "review",
        ),
    ),
    (
        "file_or_artifact",
        (
            "生成",
            "写一份",
            "写个",
            "写段",
            "整理成",
            "导出",
            "下载",
            "保存",
            "预览",
            "文件",
            "文档",
            "报告",
            "代码",
            "程序",
            "ppt",
            "pdf",
            "excel",
            "csv",
            "html",
            "表格",
        ),
    ),
    (
        "skill_or_tool",
        (
            "技能",
            "能力",
            "调用",
            "运行",
            "执行",
            "工具",
            "脚本",
            "命令",
            "sandbox",
        ),
    ),
    (
        "previous_context",
        (
            "继续",
            "上面",
            "刚才",
            "之前",
            "这个结果",
            "这个文件",
        ),
    ),
    (
        "operational_request",
        (
            "帮我做",
            "处理一下",
            "跑一下",
            "执行一下",
            "弄一个",
            "做一个",
        ),
    ),
)


def _agent_decision(matched_rule: str, reason: str) -> DefaultAgentPreflightDecision:
    return DefaultAgentPreflightDecision(
        route="agent_run",
        reason=reason,
        matched_rule=matched_rule,
        confidence="conservative",
    )


def _direct_decision(matched_rule: str, reason: str) -> DefaultAgentPreflightDecision:
    return DefaultAgentPreflightDecision(
        route="direct_chat",
        reason=reason,
        matched_rule=matched_rule,
        confidence="high",
    )


def decide_default_agent_route(
    *,
    user_message: str,
    runtime_file_ids: list[str] | None,
    has_default_skill: bool,
) -> DefaultAgentPreflightDecision:
    """Conservatively decide whether an ordinary Chat turn needs Default Agent.

    D3 is a latency optimization, not a capability gate. Any non-trivial or
    uncertain request stays on the Default Agent path.
    """

    message = str(user_message or "").strip()
    lowered = message.lower()

    if runtime_file_ids:
        return _agent_decision("runtime_files", "message has uploaded or referenced files")

    if has_default_skill:
        return _agent_decision("default_skill", "session has a default Skill")

    if not message:
        return _direct_decision("empty_message", "empty message does not need Default Agent")

    if len(message) > _LONG_MESSAGE_THRESHOLD:
        return _agent_decision("long_message", "message is long enough to be treated as work")

    if "\n" in message:
        return _agent_decision("multiline_message", "message contains multiple lines")

    if _BULLET_RE.search(message):
        return _agent_decision("structured_message", "message appears to contain a list")

    for rule, keywords in _AGENT_KEYWORD_RULES:
        for keyword in keywords:
            if keyword in lowered:
                return _agent_decision(rule, f"matched keyword: {keyword}")

    return _direct_decision("simple_message", "short message without Agent work signals")
