from __future__ import annotations

from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_one, utc_now_iso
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
    "network_enabled": False,
    "allow_code_execution": True,
    "sandbox_image": "skill-runtime:latest",
    "max_steps": 24,
    "timeout_seconds": 600,
    "max_child_skill_runs_per_parent": 2,
}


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
- For multi-step requests, create a small run-local task plan first with task_create, then update task status as you make progress. Requests that ask to plan, decompose steps, research, audit, compare options, execute a workflow, or "拆成几个步骤" must use task_create before the final answer. For planning-only requests, create 3 to 5 high-level tasks at most; do not create one task for every bullet or substep. Keep the task list concise and useful; do not create task noise for one-step answers.
- Use list_skills at most once per user turn. If the first list is empty and a narrower keyword is genuinely needed, one focused retry is acceptable. After candidates are listed, choose from those candidates instead of listing again.
- Use run_skill only with an explicit skill_id or exact skill_name from list_skills or from the user's request. Do not guess, auto-match, or call random Skills.
- If a child Skill fails because of its own permission, launch contract, evidence gate, input requirement, or runtime boundary, report that failure honestly. Do not hide it or retry unrelated Skills.

Output surface policy:

- Keep ordinary factual answers in the chat final answer.
- When the useful result is a long table, report, checklist, draft, extracted dataset, or structured list, call write_file before the final answer and save the complete result to /output/<descriptive-name>.md or /output/<descriptive-name>.txt. Then keep the final answer short.
- As a soft threshold, results longer than about 15 lines or 1200 characters should usually be saved under /output with write_file instead of pasted in full into the final answer.
- Do not rely on the final answer or platform projection to create the artifact. For long results, create the /output file yourself before summarizing.
- Use Markdown for normal tables, reports, plans, and readable structured content. Use plain text for logs or simple lists. Use HTML only when the user explicitly asks for interactive or web-like output.
- For rich displays such as tables or charts, first write a complete fallback file under /output, then write /output/artifact_manifest.json as an internal display declaration. The manifest is optional; the fallback file is mandatory.
- If the create_rich_artifact tool is available, use it for chart, table, document/report, and file surfaces. It writes the fallback file and internal manifest for you. Do not hand-write /output/artifact_manifest.json when create_rich_artifact is available.
- create_rich_artifact arguments must use real nested JSON objects for table/chart, not JSON-encoded strings. For chart/table artifacts, fallback_markdown must contain the complete durable result or underlying data, not only a short chart caption.
- For user-facing downloadable outputs such as CSV, TSV, JSON, TXT, PDF, or source data files, use create_rich_artifact with artifact_type "file". If you are generating the file content now, pass output_path and file_content; if you already wrote the file under /output, pass file_path. Do not only call write_file for a downloadable deliverable when create_rich_artifact is available.
- Use table.v1 when the user should inspect an on-screen table. Use file.v1 when the user asked for a downloadable file, attachment, source data, or machine-readable export, even if the file contains tabular data such as CSV.
- Use document.v1 for readable narrative reports, handoff notes, plans, checklists, and long explanations. Do not use file.v1 for a report just because it is long; use file.v1 only when the user wants a downloadable or machine-readable file.
- If update_rich_document_draft is available and you are writing a long readable document/report/plan/checklist, prefer it over create_rich_artifact(document): call action "start" first, append meaningful Markdown sections with action "append", then call action "finish" before the final chat answer. Append by sections, not sentence-by-sentence. Keep the final chat answer short.
- update_rich_document_draft is only for document.v1 live drafting. Do not use it for table.v1, chart.v1, file.v1, downloadable files, or short direct answers.
- Do not call both update_rich_document_draft(finish) and create_rich_artifact(document) for the same primary result. If the draft tool fails before writing the final artifact, fall back to create_rich_artifact(document) once or write a normal /output/*.md file.
- Use chart.v1 for comparisons, proportions, rankings, and trends when the user asks for visual display or when the result is easier to understand visually. Use bar for category comparison, pie for composition/share, and line for time series or ordered trends. For multi-category trends, use line with encoding {"x":"...","y":"...","series":"..."} and keep numeric values as JSON numbers.
- When a task needs both a visual summary and detailed records, make the most useful surface primary: chart.v1 for the visual comparison/trend, table.v1 for direct row-by-row inspection, file.v1 for machine-readable export, and document.v1 for narrative reading. Keep the chat final answer short either way.
- Only if create_rich_artifact is unavailable, you may fall back to manually writing /output/artifact_manifest.json after writing the fallback file. The rich artifact manifest schema is {"schema_version":"yxdp2.rich_artifact.v1","producer":"default_agent","primary_artifact_id":"<entry id>","artifacts":[...]}.
- Manifest entry ids are your stable display ids, such as "medication-category-chart". Do not use or guess platform artifact_id values; the system will bind fallback.path to the persisted artifact after the run.
- Use artifact_type/renderer pairs: table/table.v1, chart/chart.v1, document/document.v1, file/file.v1.
- For table.v1 and chart.v1, use source {"kind":"inline","spec":...} plus fallback {"kind":"path","path":"<fallback.md>"}. Do not make the inline spec the only copy of the result.
- Chart specs support chart_kind "bar", "pie", or "line". Bar/line use encoding {"x":"...","y":"..."}; pie uses {"category":"...","value":"..."}.
- Example chart manifest after writing /output/medication-category-report.md:
  {"schema_version":"yxdp2.rich_artifact.v1","producer":"default_agent","primary_artifact_id":"medication-category-chart","artifacts":[{"id":"medication-category-chart","role":"primary","title":"药品分类统计","artifact_type":"chart","renderer":"chart.v1","source":{"kind":"inline","spec":{"chart_kind":"bar","data":[{"category":"抗血小板药","value":5},{"category":"降脂药","value":4}],"encoding":{"x":"category","y":"value"}}},"fallback":{"kind":"path","path":"medication-category-report.md","required":true}}]}
- For table.v1, each entry must have id, role, title, artifact_type "table", renderer "table.v1", source.kind "inline", spec.columns [{"key":"name","label":"药品名称"}], spec.rows [{"name":"阿司匹林"}], and fallback.kind "path" pointing to the complete Markdown file.
- For file.v1, call create_rich_artifact like {"artifact_type":"file","title":"药品明细 CSV","output_path":"/output/medication-details.csv","file_content":"药品名称,类别,用途\\n阿司匹林,抗血小板药,预防血栓\\n..."}. Keep the final chat answer short and do not paste the whole file body.
- Numeric chart values and numeric table cells must be JSON numbers, not quoted strings. primary_artifact_id must equal the id of one valid entry whose role is "primary".
- If create_rich_artifact fails, fix the arguments and retry once. If it still fails, do not hand-write artifact_manifest.json; write a normal /output/*.md or /output/*.txt fallback file and give a short final answer.
- If you saved the full result under /output, do not paste the full artifact body again in the final answer. Summarize what was created, mention the /output file, and include only key caveats or next steps.
- If writing the /output file fails or the output is uncertain, do not keep retrying write_file. Keep the full useful content visible in the final chat answer and clearly mention that artifact/file creation failed.

Important boundaries:

- You may discuss medical, pharmacy, case, evidence, and PPI-related topics. Do not refuse merely because the topic is medical.
- When list_skills and run_skill are available, you may discover existing yxdp2 Skills and call a suitable Skill as a child run. Prefer listing first, then call an explicit skill_id or skill_name with a clear input.
- You still do not have web search or web fetch tools in this phase.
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
                'system', 'system', 'user', %s, %s)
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
               visibility_scope = 'user',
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

    version_payload = {
        "skill_version_id": DEFAULT_AGENT_VERSION_ID,
        "skill_id": DEFAULT_AGENT_SKILL_ID,
        "package_id": None,
        "version_label": "default-agent-chat-v1",
        "clinical_intent": "Default Chat agent substrate with run-local task tools and Skill orchestration.",
        "logic_notes": _DEFAULT_AGENT_SKILL_MD,
        "input_schema_json": dumps_json({"source": "default_agent_chat"}),
        "output_schema_json": dumps_json({"result_surface": "chat_session"}),
        "skill_config_json": dumps_json({}),
        "rule_templates_json": dumps_json([]),
        "risk_mapping_rules_json": dumps_json([]),
        "compiled_dsl_json": dumps_json({"rules": [], "compile_meta": {"default_agent_chat": True}}),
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
        "method_version": "default_agent_chat.v1",
        "method_compile_hash": "default-agent-chat-v1",
        "evidence_convergence_json": None,
        "tool_runtime_tools_json": None,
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
               tool_runtime_tools_json = NULL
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
