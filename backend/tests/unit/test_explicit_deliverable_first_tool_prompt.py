"""Static Prompt clauses, not an intent router or a model-behavior simulation.

The manually labelled cases document the authorized applicability boundary.
Only real single-attempt Canary traces can prove first-tool model behavior.
"""
from __future__ import annotations

import pytest

from app.services.agent_runtime_contracts import default_agent_system_prompt


CASES = [
    ("你能帮我做 PPT 吗？", "consultation"),
    ("你能生成 Excel 吗？", "consultation"),
    ("帮我做一份 PPT。", "create"),
    ("帮我生成一个 Excel。", "create"),
    ("输出一个 Word 文档。", "create"),
    ("生成一份 PDF 报告。", "create"),
    ("把这个 CSV 转成 Excel。", "create_from_file"),
    ("根据这个 PDF 做 PPT。", "create_from_file"),
    ("分析这个 Excel。", "read"),
    ("总结这个 PDF。", "read"),
    ("这个 CSV 有多少行？", "read"),
    ("找一下我上传了什么文件。", "read"),
    ("帮我做一下。", "ambiguous"),
    ("帮我处理这个。", "ambiguous"),
]


@pytest.mark.parametrize("question,contract", CASES, ids=[case[0] for case in CASES])
def test_request_family_has_explicit_prompt_contract(question: str, contract: str) -> None:
    prompt = default_agent_system_prompt()
    discovery = next(line for line in prompt.splitlines() if line.startswith("- Capability discovery is"))
    # No artifact-specific phrase is needed in the universal discovery rule.
    assert question not in discovery
    if contract == "consultation":
        consultation = next(line for line in prompt.splitlines() if line.startswith("- Capability questions"))
        assert "Do not call list_skills, create a file or Artifact, or start a Skill or child task" in consultation
        assert "do not present current dynamic availability or a specific output format as already verified or guaranteed" in consultation
        assert "only to questions about possibility" in consultation
    elif contract in {"create", "create_from_file"}:
        assert "primary intent is to create" in discovery
        assert "sufficiently focused capability or deliverable term" in discovery
        assert "no structured requested capability hard binding is present" in discovery
        assert "list_skills with that focused term must be the first work-tool action" in discovery
        assert "before optional clarification or any other read/work tools" in discovery
        assert "Only run-local task_create/task_update and Host bookkeeping are exempt" in discovery
        assert "Do not inspect files, read documents, search KB/web, or use native tools" in discovery
        if contract == "create_from_file":
            assert "including when creating from an existing file" in discovery
            assert "selected Capability, dedicated task, or child Skill owns input inspection and required-input collection" in discovery
    elif contract == "read":
        assert "This priority does not apply when the primary request is only to inspect, read, analyze, compare, or summarize an existing resource; read tools may go first" in discovery
        assert "For any user-uploaded Excel/CSV/TSV file, inspect the raw sheet shape and first rows before analysis" in prompt
        assert "spreadsheet_profile.py" in prompt
    else:
        assert "When no focused term is present, ask a clarifying question instead of running ungrounded discovery" in discovery
