#!/usr/bin/env bash
# Run from this checkout only; tests.support.test_env owns PG isolation.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache

group1=(
  test_runtime_limits_derived test_skill_tool_loop_budget test_check_result_completion
  test_execution_budget_audit_service test_runtime_limit_visibility test_run_completion_sql
  test_record_skill_input test_record_per_object_fanout test_table_check_items test_table_output_truncation
  test_document_section_attempt_cap test_document_sections test_general_workflow_v2_runtime
  test_bound_document_delivery test_tool_runtime_dispatch_helper test_tool_runtime_file_tools
  test_reference_data_tools test_author_result_service test_batch_report_service
  test_authoring_form_trial_pg test_run_limit_visibility_local_smoke test_decision_fact_collection
)
group2=(
  test_source_qa_contract test_source_qa_whole_document test_source_qa_whole_document_view
  test_source_qa_model_view test_source_qa_selection_budget test_source_qa_supplement_input_capacity
  test_source_qa_common_reserves test_source_qa_deadline_failure test_source_qa_retrieval
  test_label_qa_source test_agent_runtime_phase6_chat_adapter test_agent_runtime_phase6_host_policy
  test_chat_content_work_context_service test_consistency_review test_check_items_reason_consistency
  test_patient_record_structure test_patient_record_structure_storage test_document_grounded_dual_layer_rag
)
new=(
  test_runtime_limit_delivery_edges test_runtime_limit_projection_safety test_document_rag_answerability_runtime test_source_read_lifecycle
  test_chat_file_analysis test_agent_default_policy test_runtime_instance_job_ownership
  test_agent_kb_search_invocation_ordinal test_default_agent_capability_decision
  test_agent_composable_completion_loop
  test_agent_controlled_excerpt_native_service
)

run_group() {
  local module modules=()
  for module in "$@"; do
    modules+=("backend.tests.unit.$module")
  done
  backend/.venv/bin/python -m unittest "${modules[@]}" -v
}
case "${1:-all}" in
  group1) run_group "${group1[@]}" ;;
  group2) run_group "${group2[@]}" ;;
  new) run_group "${new[@]}" ;;
  all) run_group "${group1[@]}"; run_group "${group2[@]}"; run_group "${new[@]}" ;;
  --list) printf '%s\n' 'group1 (22):' "${group1[@]}" 'group2 (18):' "${group2[@]}" 'new (11):' "${new[@]}" ;;
  *) printf '%s\n' 'usage: bash scripts/run_limit_visibility_regression.sh [group1|group2|new|all|--list]' >&2; exit 2 ;;
esac
