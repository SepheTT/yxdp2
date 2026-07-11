# Skill Authoring Capabilities

Scope: this file is a historical authoring checkpoint snapshot covering part of
the skill families (primarily the `tool_runtime_v1` harness track). 它不是全平台能力事实源。
Its `status` / `recommendation` values are candidate hints from the checkpoint
era — always re-verify against the live owners listed in
[SKILL_CAPABILITY_SOURCES.md](SKILL_CAPABILITY_SOURCES.md) and the current
environment before relying on them.

This file records code-backed capabilities for strong LLM authors. The
machine-readable catalog below is intentionally conservative: every code anchor
uses a file path plus a symbol or stable text key, not a bare line number.

`status` and `recommendation` are separate fields:

- `status`: what current code or real bundles prove.
- `recommendation`: how an author should treat the capability today.

## Status Values

- `observed_working`: a real bundle or path uses this today.
- `runtime_supported_undemonstrated`: runtime code supports this, but PPI v2
  does not demonstrate it or a real worked example is missing.
- `future_needed`: the product needs this, but authoring cannot claim it today.
- `out_of_scope`: deliberately not part of this authoring line.

## Recommendation Values

- `current_default_with_caveat`: usable today, with a migration caveat.
- `architecture_preferred_needs_example`: preferred direction, but not a
  production default until a production-backed or skill-specific smoke lands.
- `conditional`: usable only when flags/context/input prerequisites are met.
- `not_recommended`: do not use for new skills.
- `n/a`: not applicable.

## Machine-Readable Catalog

<!-- skill-authoring-capabilities-json -->
```json
{
  "schema_version": "skill_authoring_capabilities_v1",
  "status_values": [
    "observed_working",
    "runtime_supported_undemonstrated",
    "future_needed",
    "out_of_scope"
  ],
  "recommendation_values": [
    "current_default_with_caveat",
    "architecture_preferred_needs_example",
    "conditional",
    "not_recommended",
    "n/a"
  ],
  "capabilities": [
    {
      "id": "sandbox_tools",
      "status": "observed_working",
      "recommendation": "current_default_with_caveat",
      "tools": ["read_file", "write_file", "list_files", "execute_command"],
      "summary": "The four sandbox tools available to tool_runtime_v1 skills.",
      "anchors": [
        {
          "file": "backend/app/services/deep_agent_tool_runtime_service.py",
          "symbol": "_sandbox_tool_specs()"
        },
        {
          "file": "backend/app/services/deep_agent_tool_runtime_service.py",
          "symbol": "_build_sandbox_tool_catalog()"
        }
      ]
    },
    {
      "id": "ppi_bundle_local_assets",
      "status": "observed_working",
      "recommendation": "conditional",
      "summary": "PPI v2 uses bundle-local scripts, references, and SQLite through execute_command.",
      "caveat": "This is the only production-backed PPI KB path today. Use it for frozen/offline bundle assets or when a proven working PPI pattern matters, while documenting that it is a bundle-local workaround relative to the centralized evidence direction.",
      "anchors": [
        {
          "file": "storage/skill-templates/ppi-single-agentic-v2/SKILL.md",
          "symbol": "search-kb"
        },
        {
          "file": "storage/skill-templates/ppi-single-agentic-v2/SKILL.md",
          "symbol": "resolve-lead"
        },
        {
          "file": "storage/skill-templates/ppi-single-agentic-v2/scripts/ppi_review_tools.py",
          "symbol": "sub.add_parser(\"search-kb\")"
        },
        {
          "file": "storage/skill-templates/ppi-single-agentic-v2/scripts/ppi_review_tools.py",
          "symbol": "sub.add_parser(\"resolve-lead\")"
        },
        {
          "file": "storage/skill-templates/ppi-single-agentic-v2/references/database_schema.md",
          "symbol": "翻书工具"
        }
      ]
    },
    {
      "id": "required_check_command_coverage",
      "status": "observed_working",
      "recommendation": "current_default_with_caveat",
      "summary": "PPI required checks observe command invocation coverage; they never mutate findings.",
      "anchors": [
        {
          "file": "storage/skill-templates/ppi-single-agentic-v2/references/required_checks.json",
          "symbol": "required_checks"
        },
        {
          "file": "backend/app/services/tool_runtime/required_coverage.py",
          "symbol": "evaluate_required_coverage"
        }
      ]
    },
    {
      "id": "search_skill_kb",
      "status": "observed_working",
      "recommendation": "architecture_preferred_needs_example",
      "host_tool": "search_skill_kb",
      "summary": "Host KB search for tool_runtime_v1, declared through tool_runtime_tools.",
      "caveat": "Architecture-preferred platform-KB path. Stage 1 local smoke proved a real platform KB document, binding, search_skill_kb call, Evidence Token mint, and finalizer expansion. This is still not a production default, not a medical-correctness proof, not a weak-model proof, and not a global ECL retirement signal. PPI v2 still uses the bundle-local path.",
      "anchors": [
        {
          "file": "storage/skill-templates/search-kb-evidence-token-demo-v1/skill.pkg.json",
          "symbol": "\"tool_runtime_tools\": [\"search_skill_kb\"]"
        },
        {
          "file": "storage/skill-templates/search-kb-evidence-token-demo-v1/SKILL.md",
          "symbol": "search_skill_kb"
        },
        {
          "file": "backend/app/services/tool_runtime/tool_authority.py",
          "symbol": "SUPPORTED_TOOL_RUNTIME_HOST_TOOLS"
        },
        {
          "file": "backend/app/services/deep_agent_tool_runtime_service.py",
          "symbol": "_build_tool_runtime_tool_set"
        },
        {
          "file": "backend/app/services/tool_runtime/search_skill_kb_tool.py",
          "symbol": "build_search_skill_kb_runtime_tool"
        }
      ]
    },
    {
      "id": "evidence_token",
      "status": "observed_working",
      "recommendation": "architecture_preferred_needs_example",
      "summary": "Platform-authored evidence-token contract for final result.json evidence items.",
      "caveat": "Stage 1 local smoke proved token-only result evidence can be expanded by the platform finalizer into source_type, quote_text, doc_title, page_no, provenance.evidence_token_id, and retrieval metadata. This covers source provenance for tokenized result.json evidence only; production default status still requires a production-backed or skill-specific smoke.",
      "anchors": [
        {
          "file": "storage/skill-templates/search-kb-evidence-token-demo-v1/SKILL.md",
          "symbol": "evidence_token_id"
        },
        {
          "file": "storage/skill-templates/search-kb-evidence-token-demo-v1/references/output_contract.md",
          "symbol": "token-only"
        },
        {
          "file": "backend/app/services/tool_runtime/evidence_tokens.py",
          "symbol": "EvidenceTokenLedger"
        },
        {
          "file": "backend/app/services/tool_runtime/evidence_tokens.py",
          "symbol": "expand_token_to_evidence_item"
        },
        {
          "file": "backend/app/services/tool_runtime/evidence_contract.py",
          "symbol": "finalize_result_json_evidence_contract"
        },
        {
          "file": "backend/app/services/deep_agent_tool_runtime_service.py",
          "symbol": "_build_evidence_token_contract_prompt"
        }
      ]
    },
    {
      "id": "read_case_context",
      "status": "runtime_supported_undemonstrated",
      "recommendation": "conditional",
      "host_tool": "read_case_context",
      "summary": "Read-only HOST_CONTEXT tool over a supplied case_context_snapshot.",
      "caveat": "Runtime supports the tool, but it is flag-gated and requires case_context_snapshot. It is not a real PHI/bound-case authoring path in this phase.",
      "anchors": [
        {
          "file": "backend/app/services/tool_runtime/tool_authority.py",
          "symbol": "SUPPORTED_TOOL_RUNTIME_HOST_TOOLS"
        },
        {
          "file": "backend/app/services/deep_agent_tool_runtime_service.py",
          "symbol": "_build_tool_runtime_tool_set"
        },
        {
          "file": "backend/app/services/tool_runtime/case_context_tool.py",
          "symbol": "build_read_case_context_runtime_tool"
        },
        {
          "file": "backend/app/services/tool_runtime/case_context_tool.py",
          "symbol": "redact_read_case_context_trace_payload"
        }
      ]
    },
    {
      "id": "runtime_files_tool_runtime_v1",
      "status": "runtime_supported_undemonstrated",
      "recommendation": "conditional",
      "summary": "Uploaded files are resolved with visibility checks and staged read-only under /input for tool_runtime_v1 skills.",
      "caveat": "Use bundle scripts or read_file to consume /input files. This is file access, not KB evidence or arbitrary SQL.",
      "anchors": [
        {
          "file": "backend/app/services/general_task_service.py",
          "symbol": "_resolve_runtime_files_with_warnings"
        },
        {
          "file": "backend/app/services/general_agent_runtime_service.py",
          "symbol": "stage_input_files"
        },
        {
          "file": "backend/app/services/general_agent_runtime_service.py",
          "symbol": "_export_parsed_text_for_pdfs"
        },
        {
          "file": "backend/app/services/deep_agent_tool_runtime_service.py",
          "symbol": "_build_tool_runtime_prompt"
        },
        {
          "file": "backend/app/services/deep_agent_tool_runtime_service.py",
          "symbol": "_dispatch_sandbox_tool"
        }
      ]
    },
    {
      "id": "weak_llm_static_readiness",
      "status": "observed_working",
      "recommendation": "current_default_with_caveat",
      "summary": "Static authoring checker for weak-model execution scaffolding; it does not call or certify a weak LLM.",
      "anchors": [
        {
          "file": "docs/skill-authoring/validator/evaluate_weak_llm_readiness.py",
          "symbol": "evaluate_weak_llm_readiness"
        },
        {
          "file": "docs/skill-authoring/WEAK_LLM_EXECUTION.md",
          "symbol": "Static Artifact-Presence Evaluator"
        }
      ]
    },
    {
      "id": "table_or_view_query_tool_runtime_v1",
      "status": "future_needed",
      "recommendation": "n/a",
      "summary": "Default/general runtime has table concepts, but this is not a tool_runtime_v1 authoring contract yet."
    },
    {
      "id": "chart_qc_authoring_contract",
      "status": "runtime_supported_undemonstrated",
      "recommendation": "conditional",
      "summary": "Chart-QC authoring should use clinical_method_bundle with section_schema, facts_contract, report_template, and clinical_case runtime adapter.",
      "caveat": "This checkpoint documents the family boundary and code anchors; it does not publish a new Chart-QC skill or run real PHI.",
      "anchors": [
        {
          "file": "docs/skill-authoring/CHART_QC_AUTHORING.md",
          "symbol": "clinical_method_bundle"
        },
        {
          "file": "backend/app/services/clinical_method_bundle_service.py",
          "symbol": "build_clinical_method_bundle"
        },
        {
          "file": "backend/app/services/clinical_method_bundle_service.py",
          "symbol": "CLINICAL_CASE_RUNTIME_ADAPTER"
        },
        {
          "file": "backend/scripts/create_bingli_zhikong_0508.py",
          "symbol": "不沿用"
        },
        {
          "file": "backend/scripts/generate_shandong_chart_qc_skill.py",
          "symbol": "review_type=\"chart_qc_case_review\""
        },
        {
          "file": "backend/app/services/skill_authoring_service.py",
          "symbol": "load_facts_contract_preset"
        }
      ]
    },
    {
      "id": "case_facts_as_evidence",
      "status": "future_needed",
      "recommendation": "n/a",
      "summary": "Case facts as evidence require Case Evidence Token or another platform-authored evidence mechanism."
    },
    {
      "id": "arbitrary_sql_for_agent",
      "status": "out_of_scope",
      "recommendation": "not_recommended",
      "summary": "Do not expose arbitrary SQL to agent-authored skills."
    },
    {
      "id": "host_process_tools",
      "status": "out_of_scope",
      "recommendation": "not_recommended",
      "summary": "HOST_PROCESS tools are deliberately not part of this authoring map."
    },
    {
      "id": "ecl_retirement",
      "status": "observed_working",
      "recommendation": "conditional",
      "summary": "Decision matrix exists: keep ECL globally; retire only specific risk checks when harness-native replacements are demonstrated.",
      "anchors": [
        {
          "file": "docs/skill-authoring/ECL_RETIREMENT_MATRIX.md",
          "symbol": "ecl_retirement_matrix_v1"
        },
        {
          "file": "backend/app/services/tool_runtime/evidence_contract.py",
          "symbol": "finalize_result_json_evidence_contract"
        },
        {
          "file": "backend/app/services/tool_runtime/required_coverage.py",
          "symbol": "evaluate_required_coverage"
        },
        {
          "file": "backend/app/services/deep_agent_tool_runtime_service.py",
          "symbol": "_finalize_evidence_convergence"
        }
      ]
    }
  ]
}
```

## KB Evidence Choice Today

If a strong LLM must write a `tool_runtime_v1` skill with KB evidence today,
treat `search_skill_kb + Evidence Token` as the architecture-preferred platform
KB path, not as the production default. Stage 1 proved it with a local synthetic
KB document, real platform binding/search, real LLM run, token minting, and
finalizer expansion.

That proof is intentionally narrow: it does not prove medical correctness,
weak-model execution quality, real-PHI handling, or global ECL retirement.

The only production-backed PPI KB evidence path today is still the PPI-style
bundle-local script/SQLite pattern. Use it when you need a proven PPI-like
working path or frozen/offline assets, and mark that it is a bundle-local
workaround relative to the centralized evidence direction.
