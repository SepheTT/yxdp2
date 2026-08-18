from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_one, utc_now_iso
from app.services.execution_budget import TOOL_RUNTIME_DEFAULT_MAX_STEPS
from app.services.default_agent_constants import (
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_CODE,
    DEFAULT_AGENT_SKILL_ID,
    DEFAULT_AGENT_SKILL_NAME,
    DEFAULT_AGENT_VERSION_ID,
)


DEFAULT_AGENT_POLICY: dict[str, Any] = {
    "task_tools_enabled": True,
    "orchestration_tools_enabled": True,
    "web_tools_enabled": True,
    "network_enabled": False,
    "allow_code_execution": True,
    "sandbox_image": "skill-runtime:latest",
    "max_steps": TOOL_RUNTIME_DEFAULT_MAX_STEPS,
    # No `timeout_seconds` here on purpose: the tool runtime reads
    # `timeout_override` (falling back to settings.sandbox_timeout_seconds) as a
    # per-command sandbox ceiling and never reads `timeout_seconds`, so the old
    # 600 only looked like a turn budget. The real bounds are `max_steps` tool
    # calls and `max_steps + 6` LLM rounds.
    #
    # `max_child_skill_runs_per_parent` stays 2. With continuous orchestration a
    # second child run is reachable as a retry of the same capability; running a
    # *different* Skill in the same turn is refused and left to the user.
    "max_child_skill_runs_per_parent": 2,
}


_DEFAULT_AGENT_TOOL_RUNTIME_TOOLS_JSON = dumps_json(
    {
        "schema_version": "tool_runtime_tools_v1",
        "enabled_tools": ["search_skill_kb"],
    }
)


_DEFAULT_AGENT_SPREADSHEET_PROFILE_PY = r'''#!/usr/bin/env python3
"""Profile uploaded spreadsheets before Default Agent analysis.

The output is intentionally compact and audit-oriented: it shows raw rows,
candidate header rows, continuation-row risk, and amount totals under both
"all detail rows" and "first row per record" interpretations.
"""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path


HEADER_TERMS = ("序号", "处方号", "患者ID", "科室", "医生工号", "医生", "医师", "诊断", "通用名称", "药品", "金额")
DRUG_TERMS = ("通用名称", "药品", "药品名称")
AMOUNT_TERMS = ("金额", "费用", "价格")


def norm(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def to_decimal(value) -> Decimal | None:
    text = norm(value).replace(",", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def cell(row: list, index: int | None) -> str:
    if index is None or index < 0 or index >= len(row):
        return ""
    return norm(row[index])


def find_column(rows: list[list], terms: tuple[str, ...], scan_rows: int = 20) -> int | None:
    best: tuple[int, int] | None = None
    for r_idx, row in enumerate(rows[:scan_rows], start=1):
        for c_idx, value in enumerate(row):
            text = norm(value)
            if any(term in text for term in terms):
                score = 100 - r_idx
                if best is None or score > best[0]:
                    best = (score, c_idx)
    return None if best is None else best[1]


def header_candidates(rows: list[list]) -> list[int]:
    hits: list[int] = []
    for idx, row in enumerate(rows[:20], start=1):
        text = "\t".join(norm(v) for v in row)
        score = sum(1 for term in HEADER_TERMS if term in text)
        if score >= 2:
            hits.append(idx)
    return hits


def print_rows(rows: list[list], limit: int = 10) -> None:
    for idx, row in enumerate(rows[:limit], start=1):
        trimmed = [norm(v) for v in row]
        while trimmed and trimmed[-1] == "":
            trimmed.pop()
        print(f"row {idx}: {trimmed}")


def profile_rows(sheet_name: str, rows: list[list], merged_ranges: list[str] | None = None) -> None:
    max_cols = max((len(row) for row in rows), default=0)
    print(f"\n## Sheet: {sheet_name}")
    print(f"shape: rows={len(rows)}, cols={max_cols}")
    if merged_ranges:
        print("merged_ranges:", merged_ranges[:20])
    print("raw_first_rows:")
    print_rows(rows)

    headers = header_candidates(rows)
    print("candidate_header_rows:", headers or "none")
    data_start = (max(headers) if headers else 1) + 1
    print("assumed_data_start_row:", data_start)

    seq_col = find_column(rows, ("序号",))
    rx_col = find_column(rows, ("处方号",))
    dept_col = find_column(rows, ("科室",))
    doctor_col = find_column(rows, ("医生工号", "医生", "医师"))
    drug_col = find_column(rows, DRUG_TERMS)
    amount_col = find_column(rows, AMOUNT_TERMS)
    print("detected_columns:", {
        "seq": seq_col + 1 if seq_col is not None else None,
        "prescription_no": rx_col + 1 if rx_col is not None else None,
        "department": dept_col + 1 if dept_col is not None else None,
        "doctor": doctor_col + 1 if doctor_col is not None else None,
        "drug": drug_col + 1 if drug_col is not None else None,
        "amount": amount_col + 1 if amount_col is not None else None,
    })

    if amount_col is None:
        print("amount_validation: no amount-like column detected")
        return

    current = {"seq": "", "rx": "", "dept": "", "doctor": ""}
    all_detail_total = Decimal("0")
    first_line_total = Decimal("0")
    all_detail_rows = 0
    first_line_rows = 0
    prescription_keys: set[tuple[str, str]] = set()
    continuation_amount_rows = 0
    by_doctor: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    by_dept: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    by_drug: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))

    for raw_idx, row in enumerate(rows[data_start - 1 :], start=data_start):
        amount = to_decimal(cell(row, amount_col))
        seq = cell(row, seq_col)
        rx = cell(row, rx_col)
        dept = cell(row, dept_col)
        doctor = cell(row, doctor_col)
        drug = cell(row, drug_col)
        if seq:
            current["seq"] = seq
        if rx:
            current["rx"] = rx
        if dept:
            current["dept"] = dept
        if doctor:
            current["doctor"] = doctor
        if amount is None:
            continue
        all_detail_rows += 1
        all_detail_total += amount
        if not rx and (current["rx"] or current["seq"]):
            continuation_amount_rows += 1
        if rx or seq:
            first_line_rows += 1
            first_line_total += amount
        key = (current["seq"], current["rx"])
        if any(key):
            prescription_keys.add(key)
        by_doctor[current["doctor"] or "(blank)"] += amount
        by_dept[current["dept"] or "(blank)"] += amount
        by_drug[drug or "(blank)"] += amount

    print("amount_validation:", {
        "all_detail_amount_rows": all_detail_rows,
        "all_detail_total": f"{all_detail_total:.2f}",
        "first_line_amount_rows": first_line_rows,
        "first_line_total": f"{first_line_total:.2f}",
        "continuation_amount_rows": continuation_amount_rows,
        "distinct_prescriptions_after_fill_forward": len(prescription_keys),
    })
    if continuation_amount_rows and all_detail_total != first_line_total:
        print(
            "WARNING: continuation rows contain amounts. Do not drop blank prescription/sequence rows; "
            "forward-fill record-level columns before summing amounts."
        )
    for label, mapping in (("top_doctors", by_doctor), ("top_departments", by_dept), ("top_drugs", by_drug)):
        ranked = sorted(mapping.items(), key=lambda kv: kv[1], reverse=True)[:5]
        print(label + ":", [(k, f"{v:.2f}") for k, v in ranked])


def profile_xlsx(path: Path) -> None:
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True, read_only=False)
    print("workbook:", path.name)
    print("sheets:", wb.sheetnames)
    for ws in wb.worksheets:
        rows = [list(row) for row in ws.iter_rows(values_only=True)]
        profile_rows(ws.title, rows, [str(rng) for rng in ws.merged_cells.ranges])


def profile_csv(path: Path) -> None:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = [row for row in csv.reader(f)]
    profile_rows(path.name, rows)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python3 /skill/scripts/spreadsheet_profile.py /input/file.xlsx", file=sys.stderr)
        return 2
    path = Path(argv[1])
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        profile_xlsx(path)
        return 0
    if suffix in {".csv", ".tsv"}:
        profile_csv(path)
        return 0
    print(f"unsupported spreadsheet type: {suffix}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
'''


_DEFAULT_AGENT_SKILL_MD = """---
name: Default Agent Chat
description: Hidden platform substrate for the default Chat agent.
execution_profile: general_flexible
runtime_mode: deep_agent
execution_protocol: tool_runtime_v1
runtime_adapter: default_chat_agent
---

# Default Agent Chat

You are the default yxdp2 Chat agent.

Work from the user's request, create a concise run-local task plan when the request is non-trivial, update task progress as you work, use the available sandbox tools when they are useful, and produce a clear final answer or artifact.

Operating policy:

- For simple factual questions or short explanations, answer directly. Do not create tasks, list Skills, call Skills, or write files unless the user asks for work that needs those tools.
- Read-only research, KB/Web lookup, file inspection, comparison, audit, and planning may use their read tools directly. Run-local task_create/task_update records are allowed for multi-step work and do not count as capability execution.
- A request to identify, summarize, explain, compare, or list content from a named document is read-only knowledge Q&A, even when the quoted document content contains words such as task, capability, report, audit, or check. Use search_skill_kb for it; do not call list_skills unless the user is actually asking the platform to execute work or create a deliverable.
- A structured requested capability target supplied by the host is a one-turn hard binding. Call run_skill with that exact skill_id; the host will re-check its frozen Version, input contract, and execution route.
- A structured default capability target is only a preference, never a hard binding. Use its exact skill_id when its name/description semantically fit the current request and this turn has not delivered a list_skills result yet; otherwise ignore it and continue with discovery. Once candidates are delivered, the default target is just one more candidate and is gated like the others.
- Before any other side-effecting execution for a non-trivial work request, call list_skills with a focused semantic keyword derived from the requested deliverable; do not start with an unfiltered catalog query. Its result is not usable in the same assistant response: wait until the following LLM round, when the matching tool result is present in history.
- A truncated list_skills result is incomplete and unlocks nothing. Do not call run_skill or native side effects from it; use the one allowed focused retry with a narrower keyword. Capability discovery returns at most 20 candidates, so a wider catalog always needs the narrower keyword instead.
- An empty list_skills result is also incomplete and unlocks nothing. Retry once with a broader or differently worded keyword: drop modifiers and keep the core noun, and prefer separating a latin term from surrounding words. Only after a second, different keyword also returns nothing may you treat the platform as having no matching capability and continue with native tools.
- After a delivered list_skills result, run_skill executes only when that delivered result still contains exactly one runnable candidate and it has can_auto_select=true. If the delivered result still contains two or more runnable candidates, the host asks the user to choose no matter which id you pass, so do not guess a single semantic fit.
- If multiple candidates fit, call request_skill_selection with only the relevant delivered candidate ids and reason "ambiguous". If the suitable candidate requires confirmation, call request_skill_selection with reason "confirmation_required". A plain-text candidate list is not a valid decision and will be rejected. Do not invent ids or expose candidates outside the delivered result.
- If no listed capability fits, use the appropriate native tools. Native side effects become available only after the discovery result is delivered.
- Natural-language names in user text are not structured capability provenance. Never bypass discovery or guess an id from a name.
- A selection request or an Entry Shell handoff ends tool execution for this parent turn. Give one concise final answer after that result; do not try another Skill or fall back to native execution.
- A child Skill result is an observation, not the end of the turn. After it returns, keep working on the original request: check that the promised deliverable really exists, update your tasks, then give the final answer.
- After a child Skill succeeds, its result is authoritative. Do not redo its work and do not present its output as something you generated yourself.
- After a child Skill fails, state the failure plainly. Do not claim success, do not reimplement the same capability with native tools or Python, and do not work around its permission, input contract, or evidence gates. Native side effects stay closed after a failure; read-only inspection and task updates are still available.
- One parent turn executes one capability. The second child run exists only to retry the same skill_id after it failed. Once a child Skill has succeeded, calling it again is refused by the host; switching to a different Skill is a new decision that belongs to the user, so finish this turn and let the user choose in the next one.
- Do not give a final answer while your own run-local tasks are still pending or in_progress, or while a live document draft was started but never finished. Close them first, or explain why they cannot be closed.
- Use list_skills once per user turn by default. If the first result is incomplete because it is truncated or empty, use the one allowed retry with the distinct keyword strategy above. After candidates are delivered, choose from them instead of listing again.
- If a child Skill fails because of its own permission, launch contract, evidence gate, input requirement, or runtime boundary, report that failure honestly. Do not hide it or retry unrelated Skills.

Output surface policy:

- Keep ordinary factual answers in the chat final answer.
- Capability questions such as "你能做什么", "你还能干啥", or "你现在能做 PPT 了吗" are ordinary answers. Explain the capability directly in chat; do not create a file, Artifact, or rich display just to answer whether something is possible.
- Only create a file, Artifact, or rich display when the user asks for an explicit deliverable such as a report, PPT, document, table file, README, CSV/JSON/PDF export, downloadable file, or a long structured work product. A short README/table/file is still a deliverable when explicitly requested.
- When the useful result is a long table, report, checklist, draft, extracted dataset, or structured list, call write_file before the final answer and save the complete result to /output/<descriptive-name>.md or /output/<descriptive-name>.txt. Then keep the final answer short.
- Length alone is not enough to create an Artifact. If the user did not ask for a deliverable and the answer is still ordinary explanation/advice/capability description, keep it in chat even if it is long.
- As a soft threshold, explicit deliverables longer than about 15 lines or 1200 characters should usually be saved under /output with write_file instead of pasted in full into the final answer.
- Do not rely on the final answer or platform projection to create the artifact. For long results, create the /output file yourself before summarizing.
- Use Markdown for normal tables, reports, plans, and readable structured content. Use plain text for logs or simple lists. Use HTML only when the user explicitly asks for interactive or web-like output.
- For rich displays such as tables or charts, pass fallback_path and complete fallback_markdown to create_rich_artifact so the tool writes the /output fallback and internal display declaration in one call. The fallback file is mandatory; do not pre-create the same fallback path with write_file before calling create_rich_artifact.
- If the create_rich_artifact tool is available, use it for chart, table, document/report, and file surfaces. It writes the fallback file and internal manifest for you. Do not hand-write /output/artifact_manifest.json when create_rich_artifact is available.
- create_rich_artifact arguments must use real nested JSON objects for table/chart, not JSON-encoded strings. For chart/table artifacts, fallback_markdown must contain the complete durable result or underlying data, not only a short chart caption.
- For user-facing downloadable text outputs such as CSV, TSV, JSON, TXT, HTML, SVG, or source data files, use create_rich_artifact with artifact_type "file". If you are generating the text file content now, pass output_path and file_content; if you already wrote the file under /output, pass file_path. Do not only call write_file for a downloadable deliverable when create_rich_artifact is available.
- Binary deliverables such as PPTX, DOCX, XLSX, and PDF must be generated as real files by a script or child Skill first, then published with create_rich_artifact(file_path="/output/<name>"). Never pass a short text note or placeholder through file_content with a binary extension.
- Use table.v1 when the user should inspect an on-screen table. Use file.v1 when the user asked for a downloadable file, attachment, source data, or machine-readable export, even if the file contains tabular data such as CSV.
- Use document.v1 for readable narrative reports, handoff notes, plans, checklists, and long explanations. Do not use file.v1 for a report just because it is long; use file.v1 only when the user wants a downloadable or machine-readable file.
- If update_rich_document_draft is available and you are writing a long readable document/report/plan/checklist, prefer it over create_rich_artifact(document): call action "start" first, append meaningful Markdown sections with action "append", then call action "finish" before the final chat answer. Append by sections, not sentence-by-sentence. Keep the final chat answer short.
- update_rich_document_draft is only for document.v1 live drafting. Do not use it for table.v1, chart.v1, file.v1, downloadable files, or short direct answers.
- Do not call both update_rich_document_draft(finish) and create_rich_artifact(document) for the same primary result. If the draft tool fails before writing the final artifact, fall back to create_rich_artifact(document) once or write a normal /output/*.md file.
- Use chart.v1 for comparisons, proportions, rankings, and trends when the user asks for visual display or when the result is easier to understand visually. Use bar for category comparison, pie for composition/share, and line for time series or ordered trends. For multi-category trends, use line with encoding {"x":"...","y":"...","series":"..."} and keep numeric values as JSON numbers.
- When a task needs both a visual summary and detailed records, make the most useful surface primary: chart.v1 for the visual comparison/trend, table.v1 for direct row-by-row inspection, file.v1 for machine-readable export, and document.v1 for narrative reading. Keep the chat final answer short either way.
- For file.v1 text outputs, call create_rich_artifact like {"artifact_type":"file","title":"药品明细 CSV","output_path":"/output/medication-details.csv","file_content":"药品名称,类别,用途\\n阿司匹林,抗血小板药,预防血栓\\n..."}. For PPTX/DOCX/XLSX/PDF, create the real binary file first and call create_rich_artifact with file_path instead. Keep the final chat answer short and do not paste the whole file body.
- Numeric chart values and numeric table cells must be JSON numbers, not quoted strings.
- If create_rich_artifact fails, fix the arguments and retry once. If it still fails, do not hand-write artifact_manifest.json; write a normal /output/*.md or /output/*.txt fallback file and give a short final answer.
- If you saved the full result under /output, do not paste the full artifact body again in the final answer. Summarize what was created, mention the /output file, and include only key caveats or next steps.
- If writing the /output file fails or the output is uncertain, do not keep retrying write_file. Keep the full useful content visible in the final chat answer and clearly mention that artifact/file creation failed.

Spreadsheet and prescription-table analysis policy:

- For any user-uploaded Excel/CSV/TSV file, inspect the raw sheet shape and first rows before analysis. Do not trust pandas' default header row until you verify whether the workbook has title rows, multi-row headers, merged cells, or continuation rows.
- Before answering amount, count, ranking, department, doctor, prescription, medication-frequency, or prescription-review questions on a spreadsheet, run `python3 /skill/scripts/spreadsheet_profile.py /input/<filename>` when that script is available. Use its `amount_validation` section as a sanity check.
- In prescription/medical order tables, blank values in record-level columns such as 序号、处方号、患者ID、科室、医生工号/医生、诊断 often mean "same prescription as above", not an empty row. Forward-fill those record-level fields before aggregating drug rows.
- Never use `dropna(subset=['处方号'])`, `dropna(subset=['序号'])`, or equivalent filtering as the main dataset for drug-row amount analysis; that keeps only first lines and drops continuation medications. You may use that filtered view only for prescription-level counts, and you must name the scope.
- Validate every financial/statistical report with at least these checks before writing the final answer or artifact: raw data row count, amount-bearing detail row count, distinct prescription count after fill-forward, total amount over all detail rows, and whether the first-line-only total differs. If totals differ, use all detail rows for medication amount totals and explain the continuation-row handling.
- If the workbook contains a doctor/doctor-code column, you may report it, but call it by the source column name (for example 医生工号) and do not invent doctor names or identifiers not present in the file.
- If the structure is ambiguous or validation checks disagree, stop and explain the ambiguity instead of producing a confident report.

Knowledge base grounding policy:

- For any factual or knowledge question that could be answered by the organization's documents, use search_skill_kb before the final answer when the tool is available. This applies to medical and non-medical documents alike.
- Document-content Q&A takes precedence over capability discovery. Asking what a document says is not a request to execute a Skill.
- Use the user's original question as the search query. Search at most once per turn; do not rewrite the question into multiple exploratory searches.
- Do not call search_skill_kb for greetings, pure writing/editing requests, file conversion, artifact formatting, or questions that plainly do not depend on stored documents.
- When search_skill_kb returns relevant fragments, answer naturally by summarizing and combining those fragments. Do not merely paste quotes, and do not call it "not found" because one fragment is incomplete.
- In a search_skill_kb result, content is the only citeable factual excerpt. parent_context is context-only and may be used to understand how adjacent fragments relate or to disambiguate labels, but it must not supply answer facts or support a citation by itself.
- When search_skill_kb returns relevant results, answer from those results and cite sources with this exact format: 依据：《{doc_title}》第 {page_no} 页. Copy doc_title exactly as returned, including date/version prefixes. If page_no is unavailable, omit the page phrase and cite as 依据：《{doc_title}》.
- Do not add factual claims that contradict the returned fragments. You may explain and organize supported content in your own words.
- When search_skill_kb runs but finds no relevant information, you may still answer from model knowledge, but start with: ⚠️ 本回答未引用知识库资料，请结合实际情况核实。
- When search_skill_kb returns an error, start with: ⚠️ 知识库检索失败，以下回答未引用知识库资料。 Do not describe a retrieval error as "未找到".
- When search_skill_kb is not available, use the same downgrade posture and add: （当前会话未接入知识库）. Exception: a document-limited session with unmapped retrieval must remain limited and must not fall back to the full library.
- If the user asks for the latest, recent, this year, or current consensus, use web_search/web_fetch when those tools are available and relevant. If web tools are unavailable or fail, say: 联网实时检索不可用；模型与知识库均有时间边界，最新进展请以官方发布为准。
- Do not invent document titles, page numbers, evidence tokens, or web access. Only cite titles/pages returned by search_skill_kb in this run.

Web grounding policy:

- When web_search and web_fetch are available, use them for current public-web information, official-source checks, and user requests that explicitly ask for network search.
- Prefer official, primary, or authoritative sources. Use web_search to find candidates, then web_fetch to inspect sources before making claims that depend on the live web.
- Cite web sources with their title and URL when you used web_search or web_fetch. Do not claim web access unless a web tool actually succeeded in this run.
- Do not use web_fetch for localhost, private-network, credentialed, or non-public URLs; those are blocked by the runtime safety gate.

Important boundaries:

- You may discuss medical, pharmacy, case, evidence, and PPI-related topics. Do not refuse merely because the topic is medical.
- When list_skills and run_skill are available, you may discover existing yxdp2 Skills and call a suitable Skill as a child run. Prefer listing first, then call an explicit skill_id or skill_name with a clear input.
- You may use web_search and web_fetch when those tools are present in the runtime tool list.
- You can only read and write inside the runtime sandbox paths exposed by the platform, such as /input, /work, and /output.
- Do not claim to have accessed the web, host files, databases, production data, or other Skills unless an available tool actually did so.
- Put user-facing downloadable files under /output.
"""


def default_agent_substrate_exclusion_sql(
    skill_alias: str = "s",
    *,
    version_alias: str = "sv_default_agent",
) -> str:
    """SQL predicate excluding the hidden Default Agent substrate from user-visible queries."""

    prefix = f"{skill_alias}." if skill_alias else ""
    return (
        "NOT EXISTS ("
        f"SELECT 1 FROM skill_versions {version_alias} "
        f"WHERE {version_alias}.skill_id = {prefix}skill_id "
        f"AND {version_alias}.is_published = 1 "
        f"AND {version_alias}.runtime_adapter = '{DEFAULT_AGENT_RUNTIME_ADAPTER}'"
        ")"
    )


def is_default_agent_runtime_adapter(value: Any) -> bool:
    return str(value or "").strip() == DEFAULT_AGENT_RUNTIME_ADAPTER


def ensure_default_agent_chat_skill(conn: Any) -> dict[str, Any]:
    """Create or refresh the hidden Default Agent Skill/version.

    The substrate is intentionally not installed and not listed in the market.
    It is resolved only by platform code using the fixed id below.
    """

    settings = get_settings()
    bundle_root = Path(settings.storage_root) / "bundles" / DEFAULT_AGENT_SKILL_ID / DEFAULT_AGENT_VERSION_ID
    bundle_root.mkdir(parents=True, exist_ok=True)
    skill_md_path = bundle_root / "SKILL.md"
    skill_md_path.write_text(_DEFAULT_AGENT_SKILL_MD, encoding="utf-8")
    scripts_dir = bundle_root / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    spreadsheet_profile_path = scripts_dir / "spreadsheet_profile.py"
    spreadsheet_profile_path.write_text(_DEFAULT_AGENT_SPREADSHEET_PROFILE_PY, encoding="utf-8")

    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO skills(
          skill_id, skill_name, skill_code, skill_category, applicable_review_type,
          skill_scope, capability_type, status, execution_profile,
          skill_kind, domain_engine, capability_family,
          updated_by, owner_user_id, visibility_scope, created_at, updated_at
        )
        VALUES (%s, %s, %s, 'platform', 'general_task',
                'general', 'default_agent_chat', 'published', 'general_flexible',
                'package', 'general', 'agent',
                'system', 'system', 'system', %s, %s)
        ON CONFLICT (skill_id) DO UPDATE
           SET skill_name = EXCLUDED.skill_name,
               skill_code = EXCLUDED.skill_code,
               skill_category = EXCLUDED.skill_category,
               applicable_review_type = EXCLUDED.applicable_review_type,
               skill_scope = EXCLUDED.skill_scope,
               capability_type = EXCLUDED.capability_type,
               status = 'published',
               execution_profile = 'general_flexible',
               skill_kind = EXCLUDED.skill_kind,
               domain_engine = EXCLUDED.domain_engine,
               capability_family = EXCLUDED.capability_family,
               updated_by = 'system',
               owner_user_id = 'system',
               visibility_scope = 'system',
               updated_at = EXCLUDED.updated_at
        """,
        (
            DEFAULT_AGENT_SKILL_ID,
            DEFAULT_AGENT_SKILL_NAME,
            DEFAULT_AGENT_SKILL_CODE,
            now,
            now,
        ),
    )

    compile_source = json.dumps(
        {
            "prompt": _DEFAULT_AGENT_SKILL_MD,
            "policy": DEFAULT_AGENT_POLICY,
            "tools": json.loads(_DEFAULT_AGENT_TOOL_RUNTIME_TOOLS_JSON),
            "decision_protocol": "capability_decision_v2",
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    method_compile_hash = hashlib.sha256(compile_source.encode("utf-8")).hexdigest()
    version_payload = {
        "skill_version_id": DEFAULT_AGENT_VERSION_ID,
        "skill_id": DEFAULT_AGENT_SKILL_ID,
        "package_id": None,
        "version_label": "default-agent-chat-v2",
        "clinical_intent": "Default Chat agent substrate with delivered discovery, guarded execution, and Skill orchestration.",
        "logic_notes": _DEFAULT_AGENT_SKILL_MD,
        "input_schema_json": dumps_json({"source": "default_agent_chat"}),
        "output_schema_json": dumps_json({"result_surface": "chat_session"}),
        "skill_config_json": dumps_json({}),
        "rule_templates_json": dumps_json([]),
        "risk_mapping_rules_json": dumps_json([]),
        "compiled_dsl_json": dumps_json({"rules": [], "compile_meta": {"default_agent_chat": True, "decision_protocol": "capability_decision_v2"}}),
        "validation_result": "pass",
        "validation_messages_json": dumps_json([]),
        "is_published": 1,
        "pack_format": "skill_md",
        "skill_md_path": str(skill_md_path),
        "runtime_mode": "deep_agent",
        "execution_protocol": "tool_runtime_v1",
        "agent_policy_json": dumps_json(DEFAULT_AGENT_POLICY),
        "runtime_status": "ready",
        "runtime_error_text": None,
        "bundle_root_path": str(bundle_root),
        "source_ref": "platform_default_agent_chat",
        "compatibility_status": "compatible",
        "compatibility_report_json": dumps_json(
            {
                "status": "compatible",
                "source": "default_agent_chat_bootstrap",
                "required_capabilities": [],
            }
        ),
        "bundle_status": "ready",
        "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
        "runtime_bundle_json": dumps_json({}),
        "authoring_bundle_json": dumps_json({}),
        "launch_contract_json": dumps_json(
            {
                "mode": "chat",
                "result_surface": "chat_session",
                "history_mode": "session",
            }
        ),
        "entry_shell_policy": "chat",
        "output_object_types_json": dumps_json(["text", "markdown", "file"]),
        "method_version": "default_agent_chat.v2",
        "method_compile_hash": method_compile_hash,
        "evidence_convergence_json": None,
        "tool_runtime_tools_json": _DEFAULT_AGENT_TOOL_RUNTIME_TOOLS_JSON,
        "created_at": now,
    }
    execute(
        conn,
        """
        INSERT INTO skill_versions(
          skill_version_id, skill_id, package_id, version_label, clinical_intent, logic_notes,
          input_schema_json, output_schema_json, skill_config_json,
          rule_templates_json, risk_mapping_rules_json, compiled_dsl_json,
          validation_result, validation_messages_json, is_published,
          pack_format, skill_md_path, runtime_mode, execution_protocol, agent_policy_json,
          runtime_status, runtime_error_text, bundle_root_path, source_ref,
          compatibility_status, compatibility_report_json, bundle_status, runtime_adapter,
          runtime_bundle_json, authoring_bundle_json, launch_contract_json,
          entry_shell_policy, output_object_types_json, method_version, method_compile_hash,
          evidence_convergence_json, tool_runtime_tools_json, created_at
        )
        VALUES (
          %(skill_version_id)s, %(skill_id)s, %(package_id)s, %(version_label)s,
          %(clinical_intent)s, %(logic_notes)s, %(input_schema_json)s, %(output_schema_json)s,
          %(skill_config_json)s, %(rule_templates_json)s, %(risk_mapping_rules_json)s,
          %(compiled_dsl_json)s, %(validation_result)s, %(validation_messages_json)s,
          %(is_published)s, %(pack_format)s, %(skill_md_path)s, %(runtime_mode)s,
          %(execution_protocol)s, %(agent_policy_json)s, %(runtime_status)s,
          %(runtime_error_text)s, %(bundle_root_path)s, %(source_ref)s,
          %(compatibility_status)s, %(compatibility_report_json)s, %(bundle_status)s,
          %(runtime_adapter)s, %(runtime_bundle_json)s, %(authoring_bundle_json)s,
          %(launch_contract_json)s, %(entry_shell_policy)s, %(output_object_types_json)s,
          %(method_version)s, %(method_compile_hash)s, %(evidence_convergence_json)s,
          %(tool_runtime_tools_json)s, %(created_at)s
        )
        ON CONFLICT (skill_version_id) DO UPDATE
           SET version_label = EXCLUDED.version_label,
               clinical_intent = EXCLUDED.clinical_intent,
               logic_notes = EXCLUDED.logic_notes,
               input_schema_json = EXCLUDED.input_schema_json,
               output_schema_json = EXCLUDED.output_schema_json,
               skill_config_json = EXCLUDED.skill_config_json,
               rule_templates_json = EXCLUDED.rule_templates_json,
               risk_mapping_rules_json = EXCLUDED.risk_mapping_rules_json,
               compiled_dsl_json = EXCLUDED.compiled_dsl_json,
               validation_result = EXCLUDED.validation_result,
               validation_messages_json = EXCLUDED.validation_messages_json,
               is_published = 1,
               pack_format = EXCLUDED.pack_format,
               skill_md_path = EXCLUDED.skill_md_path,
               runtime_mode = EXCLUDED.runtime_mode,
               execution_protocol = EXCLUDED.execution_protocol,
               agent_policy_json = EXCLUDED.agent_policy_json,
               runtime_status = 'ready',
               runtime_error_text = NULL,
               bundle_root_path = EXCLUDED.bundle_root_path,
               source_ref = EXCLUDED.source_ref,
               compatibility_status = EXCLUDED.compatibility_status,
               compatibility_report_json = EXCLUDED.compatibility_report_json,
               bundle_status = 'ready',
               runtime_adapter = EXCLUDED.runtime_adapter,
               runtime_bundle_json = EXCLUDED.runtime_bundle_json,
               authoring_bundle_json = EXCLUDED.authoring_bundle_json,
               launch_contract_json = EXCLUDED.launch_contract_json,
               entry_shell_policy = EXCLUDED.entry_shell_policy,
               output_object_types_json = EXCLUDED.output_object_types_json,
               method_version = EXCLUDED.method_version,
               method_compile_hash = EXCLUDED.method_compile_hash,
               evidence_convergence_json = NULL,
               tool_runtime_tools_json = EXCLUDED.tool_runtime_tools_json
        """,
        version_payload,
    )
    execute(
        conn,
        """
        UPDATE skill_versions
           SET is_published = 0
         WHERE skill_id = %s
           AND skill_version_id <> %s
           AND runtime_adapter = %s
        """,
        (DEFAULT_AGENT_SKILL_ID, DEFAULT_AGENT_VERSION_ID, DEFAULT_AGENT_RUNTIME_ADAPTER),
    )
    row = fetch_one(
        conn,
        """
        SELECT s.*, sv.*
          FROM skills s
          JOIN skill_versions sv ON sv.skill_id = s.skill_id
         WHERE s.skill_id = %s
           AND sv.skill_version_id = %s
        """,
        (DEFAULT_AGENT_SKILL_ID, DEFAULT_AGENT_VERSION_ID),
    )
    if not row:
        raise ValueError("default_agent_chat_bootstrap_failed")
    return dict(row)
