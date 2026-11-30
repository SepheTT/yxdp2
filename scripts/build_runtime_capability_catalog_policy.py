#!/usr/bin/env python3
"""Offline compiler of the frozen inventory and the 2026-10-04 decisions.

No application imports, settings, database or network. Source schemas continue
to belong to their registries; only identity and verdict metadata deploy here.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_SHA256 = 'ebb3e2357bc1a50602d12bc95c84d363db25bd25c1122c2cd160bdf32cc5c6d8'
SOURCE_CATALOGS_SHA256 = 'ec67a56ee342a0bc765c949288ba6d0e1312811631f15dec4b28f00985213e95'
DECISION_REF = 'tasks/platform-capability/catalog-unify-plan.v1.md#6; user-confirmed-2026-10-04-slices-AB'
DYNAMIC = {'external_operations', 'live_rules', 'db_packages', 'llm_models'}
PENDING_KEEP = {('runtime_declarations', 'adapter:default_chat_agent'), ('guardrail_contracts', 'ecl')}
# Code removed after the frozen inventory (user-confirmed 2026-10-16 retirement of legacy pages).
# Their frozen decisions stay as history; tests require each one to be absent from code.
REMOVED_CODE_KEYS = frozenset({
    ('frontend_navigation', 'platform.nanobot'),  # User-authorized retirement, 2026-11-17.
    ('repo_packages', 'chart_qc_0514_v1'),
    ('repo_packages', 'chart_qc_0516_v1'),
    ('repo_packages', 'chart_qc_0519_v1'),
    ('repo_packages', 'chart_qc_0603_v1'),
    ('repo_packages', 'medication_order_safety_v0'),
    ('repo_packages', 'ppi_table_batch_v1'),
    ('policy_references', 'admin_ui_member_read_api'),
    ('frontend_navigation', 'agent_admin.ai_create'),  # 2026-10-18: conversational authoring retired; form is the only entry
    ('frontend_navigation', 'agent_admin.eval'), ('frontend_navigation', 'agent_admin.eval_benchmark'),
    ('frontend_navigation', 'agent_admin.eval_iteration'), ('frontend_navigation', 'agent_admin.package_detail'),
    ('frontend_navigation', 'agent_admin.packages'), ('frontend_navigation', 'agent_admin.sandbox'),
    ('frontend_navigation', 'agents.catalog'), ('frontend_navigation', 'agents.skill_run_compat'),
    ('frontend_navigation', 'agents.skill_workspace_compat'), ('frontend_navigation', 'agents.writing'),
    ('frontend_navigation', 'tasks.review_batch_compat'), ('frontend_navigation', 'tasks.review_detail_compat'),
    ('frontend_navigation', 'tasks.review_new_compat'), ('frontend_navigation', 'tasks.reviews_compat'),
    ('clinical_domain_profiles', 'antibiotic_medication_review'),
    ('clinical_domain_profiles', 'pneumonia_medication_review'),
    ('clinical_domain_profiles', 'ppi_medication_review'),
    ('clinical_domain_profiles', 'stroke_medication_review'),
    ('clinical_graph_nodes', 'aggregate_findings'),
    ('clinical_graph_nodes', 'assess_findings'),
    ('clinical_graph_nodes', 'bind_evidence'),
    ('clinical_graph_nodes', 'blocked_compiler_mismatch'),
    ('clinical_graph_nodes', 'blocked_ingest'),
    ('clinical_graph_nodes', 'blocked_kb'),
    ('clinical_graph_nodes', 'blocked_route'),
    ('clinical_graph_nodes', 'blocked_skills'),
    ('clinical_graph_nodes', 'blocked_snapshot'),
    ('clinical_graph_nodes', 'blocked_structured_facts'),
    ('clinical_graph_nodes', 'blocked_table'),
    ('clinical_graph_nodes', 'build_document_sections'),
    ('clinical_graph_nodes', 'build_extension_facts'),
    ('clinical_graph_nodes', 'build_report_inputs'),
    ('clinical_graph_nodes', 'chunk_and_index'),
    ('clinical_graph_nodes', 'compile_chart_qc_report'),
    ('clinical_graph_nodes', 'derive_skill_views'),
    ('clinical_graph_nodes', 'ensure_current_medical_record_map'),
    ('clinical_graph_nodes', 'evaluate_catalog_shadow'),
    ('clinical_graph_nodes', 'extract_clinical_facts_v1'),
    ('clinical_graph_nodes', 'extract_patient_facts'),
    ('clinical_graph_nodes', 'extract_table_facts'),
    ('clinical_graph_nodes', 'finalize'),
    ('clinical_graph_nodes', 'generate_artifact_from_blueprint'),
    ('clinical_graph_nodes', 'generate_report'),
    ('clinical_graph_nodes', 'generate_table_batch_report'),
    ('clinical_graph_nodes', 'ingest_case'),
    ('clinical_graph_nodes', 'load_skill_version'),
    ('clinical_graph_nodes', 'parse_pdf'),
    ('clinical_graph_nodes', 'parse_prescription_json'),
    ('clinical_graph_nodes', 'parse_table'),
    ('clinical_graph_nodes', 'populate_chart_assets'),
    ('clinical_graph_nodes', 'postprocess_findings'),
    ('clinical_graph_nodes', 'preload_skill_config'),
    ('clinical_graph_nodes', 'project_compiler_shadow'),
    ('clinical_graph_nodes', 'retrieve_evidence'),
    ('clinical_graph_nodes', 'route_input_kind'),
    ('clinical_graph_nodes', 'route_loaded_skill_path'),
    ('clinical_graph_nodes', 'run_chart_qc_0603'),
    ('clinical_graph_nodes', 'run_prescription_review_engine'),
    ('clinical_graph_nodes', 'run_reasoning_units'),
    ('clinical_graph_nodes', 'run_skill_reasoning'),
    ('clinical_graph_nodes', 'synth_clinical_facts_for_table'),
    ('clinical_steps', 'audit_persist'),
    ('clinical_steps', 'bind_evidence'),
    ('clinical_steps', 'build_document_sections'),
    ('clinical_steps', 'build_extension_facts'),
    ('clinical_steps', 'build_report_inputs'),
    ('clinical_steps', 'catalog_evaluate'),
    ('clinical_steps', 'chunk_documents'),
    ('clinical_steps', 'compile_chart_qc_report'),
    ('clinical_steps', 'derive_skill_views'),
    ('clinical_steps', 'extract_chart_sections'),
    ('clinical_steps', 'extract_clinical_facts_v1'),
    ('clinical_steps', 'extract_patient_facts'),
    ('clinical_steps', 'finalize_run'),
    ('clinical_steps', 'generate_report'),
    ('clinical_steps', 'load_skill_version'),
    ('clinical_steps', 'parse_pdf'),
    ('clinical_steps', 'persist_artifact'),
    ('clinical_steps', 'persist_finding'),
    ('clinical_steps', 'populate_chart_assets'),
    ('clinical_steps', 'pre_retrieve_kb'),
    ('clinical_steps', 'project_compiler_shadow'),
    ('clinical_steps', 'retrieve_evidence'),
    ('clinical_steps', 'run_reasoning_units'),
    ('method_types', 'antibiotic_medication_review'),
    ('method_types', 'chart_qc_case_review'),
    ('method_types', 'clinical_pathway_review'),
    ('method_types', 'custom_clinical_method'),
    ('method_types', 'followup_plan'),
    ('method_types', 'insurance_appeal'),
    ('method_types', 'insurance_audit'),
    ('method_types', 'medication_analysis_case_review'),
    ('method_types', 'medication_order_safety_review'),
    ('method_types', 'personalized_medication_plan'),
    ('method_types', 'pneumonia_medication_review'),
    ('method_types', 'ppi_medication_review'),
    ('method_types', 'stroke_medication_review'),
    ('products', 'chart_qc_case_review'),
    ('products', 'clinical_pathway_review'),
    ('products', 'clinical_table_batch_review'),
    ('products', 'custom_clinical_method'),
    ('products', 'followup_plan'),
    ('products', 'insurance_appeal'),
    ('products', 'insurance_audit'),
    ('products', 'medication_analysis_case_review'),
    ('products', 'medication_order_safety_case_review'),
    ('products', 'personalized_medication_plan'),
    ('products', 'ppi_single_review'),
    ('repo_templates', 'backend/app/data/skill_templates:yibao_appeal'),
    ('repo_templates', 'storage/skill-templates:authoring-trial-drug-label-kb-qa-v1'),
    ('repo_templates', 'storage/skill-templates:bingli-zhikong-new'),
    ('repo_templates', 'storage/skill-templates:medication-table-file-check-spike-v1'),
    ('repo_templates', 'storage/skill-templates:ppi-prescription-table-review-v1'),
    ('repo_templates', 'storage/skill-templates:ppi-single-agentic'),
    ('repo_templates', 'storage/skill-templates:ppi-single-agentic-v2'),
    ('repo_templates', 'storage/skill-templates:search-kb-evidence-token-demo-v1'),
    ('repo_templates', 'storage/skill-templates:shuguan-notice'),
    ('authoring_checkpoint', 'chart_qc_authoring_contract'),
    ('authoring_checkpoint', 'ppi_bundle_local_assets'),
    ('external_adapters', 'case_review_pdf'),
    ('external_adapters', 'clinical_prescription_review'),
    ('external_adapters', 'clinical_table_batch'),
    ('external_interface_profiles', 'clinical_prescription_review.record_findings.v1'),
    ('external_interface_profiles', 'clinical_table_batch.table_batch_report.v1'),
    ('frontend_navigation', 'agent_admin.capability_catalog'),
    ('frontend_navigation', 'agent_admin.capability_matrix'),
    ('frontend_navigation', 'agent_admin.chart'),
    ('frontend_navigation', 'agent_admin.chart_detail'),
    ('frontend_navigation', 'agent_admin.nl_author'),
    ('frontend_navigation', 'agent_admin.prompt'),
    ('frontend_navigation', 'agent_admin.prompt_detail'),
    ('frontend_navigation', 'agent_admin.releases'),
    ('frontend_navigation', 'agent_admin.type_registry'),
    ('runtime_declarations', 'adapter:clinical_case'),
    ('runtime_declarations', 'adapter:clinical_prescription_json'),
    ('runtime_declarations', 'adapter:clinical_table_batch'),
    ('pipeline_contracts', 'parse_pdf'),
    ('pipeline_contracts', 'chunk_documents'),
    ('pipeline_contracts', 'classify_subtype'),
    ('pipeline_contracts', 'extract_chart_sections'),
    ('pipeline_contracts', 'populate_chart_assets'),
    ('pipeline_contracts', 'build_document_sections'),
    ('pipeline_contracts', 'extract_patient_facts'),
    ('pipeline_contracts', 'extract_clinical_facts_v1'),
    ('pipeline_contracts', 'build_extension_facts'),
    ('pipeline_contracts', 'derive_skill_views'),
    ('pipeline_contracts', 'load_skill_version'),
    ('pipeline_contracts', 'retrieve_evidence'),
    ('pipeline_contracts', 'bind_evidence'),
    ('pipeline_contracts', 'run_reasoning_units'),
    ('pipeline_contracts', 'aggregate_findings'),
    ('pipeline_contracts', 'assess_findings_with_llm'),
    ('pipeline_contracts', 'postprocess_findings'),
    ('pipeline_contracts', 'chart_qc_rule_gate_v2'),
    ('pipeline_contracts', 'build_report_inputs'),
    ('pipeline_contracts', 'compile_chart_qc_report'),
    ('pipeline_contracts', 'project_compiler_shadow'),
    ('pipeline_contracts', 'generate_report'),
    ('pipeline_contracts', 'finalize_run'),
    ('pipeline_contracts', 'audit_persist'),
    ('pipeline_contracts', 'pre_retrieve_kb'),
    ('pipeline_contracts', 'llm_reason'),
    ('pipeline_contracts', 'catalog_evaluate'),
    ('pipeline_contracts', 'persist_finding'),
    ('pipeline_contracts', 'persist_artifact'),
    ('rag_dependencies', 'files.sandbox_runs'),
})
# Explicit code additions after the frozen inventory; never infer a keep verdict.
NEW_CODE_KEYS = {
    ('packet_v2', 'record_source_rows'): 'input.record_source_rows',
    ('packet_v2', 'per_check_packet/v2'): 'guarantee.per_check_packet',
    ('packet_v2', 'fact_preparation/v1'): 'material.record.fact_preparation',
    ('packet_v2', 'fixed_calculation/v1'): 'material.record.fixed_calculation',
    ('packet_v2', 'background_source_rows'): 'material.record.background_source_rows',
    ('packet_v2', 'original_pages'): 'material.record.original_pages',
    ('workflow_v2', 'document_prepare'): 'workflow.document_prepare',
    ('workflow_v2', 'document_merge'): 'workflow.document_merge',
    ('tool_runtime', 'read_skill_kb_section'): 'tool.read_skill_kb_section',
    ('tool_runtime', 'check_drug_interactions'): 'tool.check_drug_interactions',
    ('tool_runtime', 'read_drug_label'): 'tool.read_drug_label',
    ('rag_dependencies', 'kb_documents.identity_events'): 'source.rag_dependencies/kb_documents.identity_events',
    ('rag_dependencies', 'kb_documents.replacement_pointer'): 'source.rag_dependencies/kb_documents.replacement_pointer',
    ('rag_dependencies', 'artifact_paths.patient_record_snapshots'): 'source.rag_dependencies/artifact_paths.patient_record_snapshots',
    ('rag_dependencies', 'patient_record_snapshots.version'): 'source.rag_dependencies/patient_record_snapshots.version',
    ('frontend_navigation', 'knowledge_admin.vocabulary'): 'source.frontend_navigation/knowledge_admin.vocabulary',
    ('frontend_navigation', 'agent_admin.structured_create'): 'source.frontend_navigation/agent_admin.structured_create',
    ('frontend_navigation', 'agent_admin.encounter_trials'): 'source.frontend_navigation/agent_admin.encounter_trials',
    ('frontend_navigation', 'agents.skill_trial'): 'source.frontend_navigation/agents.skill_trial',
    ('policy_references', 'rule_asset_manager_owner_clinical_acl'): 'source.policy_references/rule_asset_manager_owner_clinical_acl',
    ('policy_references', 'terminology_admin_or_clinical_source_acl'): 'source.policy_references/terminology_admin_or_clinical_source_acl',
    ('workflow_v2', 'table_prepare'): 'workflow.table_prepare',
    ('workflow_v2', 'table_review_result'): 'workflow.table_review_result',
    ('input_value_types', 'input:encounter'): 'input.encounter',
    ('input_value_types', 'value:encounter'): 'input.encounter',
    ('input_value_types', 'input:list<encounter>'): 'input.list<encounter>',
}
# Hospital branch (hospital/eryuan) navigation entries, registered as support
# references like the other frontend_navigation additions above.
HOSPITAL_NAV_KEYS = (
    'home.patient_workspace', 'home.pharmacist_workbench', 'home.pharmacist_workstation', 'home.task_center',
    'home.workbench', 'office.documents', 'patient_records.agent_groups', 'patient_records.batch_jobs',
    'patient_records.case_analysis', 'patient_records.medcase_agent', 'patient_records.medcase_import',
    'patient_records.medcase_reports', 'patient_records.medcases', 'pharmacy.expiry_analysis',
    'pharmacy.expiry_report', 'pharmacy.rooms',
)
HOSPITAL_DECISION_REF = 'docs/hospital/HANDOVER.md; user-approved-hospital-eryuan-2026-11-30'
NEW_CODE_KEYS.update({('frontend_navigation', item): 'source.frontend_navigation/' + item for item in HOSPITAL_NAV_KEYS})
PENDING_RETIRE = {
    ('gateway', 'effect_probe.increment'), ('gateway', 'authoring.draft.get'), ('gateway', 'authoring.draft.revise'),
    ('runtime_declarations', 'adapter:tool_runtime'), ('runtime_declarations', 'adapter:consult'),
    ('runtime_declarations', 'adapter:research'), ('runtime_declarations', 'adapter:compliance'),
}

# Explicitly resolved themes. A support/reference/deferred target is a ledger
# relationship, not a newly implemented callable. No guessed Chinese slug.
MERGE_TARGETS = {
    '知识/可追溯规则参考资产': ('knowledge.rule_reference', 'reference'),
    'N-6 业务样板/专业参考内容': ('composition.professional_reference', 'deferred_composition'),
    'N-6 业务卡片 + 需求卡': ('composition.business_cards', 'deferred_composition'),
    '异步对外调用/通用 skill 结果契约': ('output.external_skill_result', 'support'),
    '知识/search_skill_kb': ('tool.search_skill_kb', 'implementation'),
    '知识/文书识别参考词表': ('knowledge.document_vocabulary', 'reference'),
    '共享文档解析（document_parse_orchestrator_service）': ('support.document_parse_orchestrator', 'support'),
    '共享文档切块/检索投影': ('support.document_retrieval_projection', 'support'),
    '共享文档结构（document_parsed_content_service）': ('support.document_parsed_content', 'support'),
    '底线保证/按实际 runtime 的来源校验': ('guarantee.runtime_specific_evidence', 'support'),
    '输出/通用 artifact 与报告契约': ('output.artifact_report_contract', 'support'),
    '底线保证/通用宿主审计': ('guarantee.host_audit', 'support'),
    '底线保证/CompletionReceipt': ('guarantee.completion_receipt', 'support'),
    '输出/通用报告结果 surface': ('output.report_surface', 'support'),
    '共享 owner/sandbox_tools': ('support.sandbox_tools', 'support'),
    '共享 owner/ppi_bundle_local_assets': ('support.ppi_bundle_local_assets', 'support'),
    '底线保证/required_check_command_coverage': ('guarantee.required_check_command_coverage', 'support'),
    '共享 owner/search_skill_kb': ('tool.search_skill_kb', 'implementation'),
    '共享 owner/evidence_token': ('guarantee.evidence_token', 'support'),
    '共享 owner/runtime_files_tool_runtime_v1': ('support.runtime_files_tool_runtime_v1', 'support'),
    '底线保证/weak_llm_static_readiness': ('guarantee.weak_llm_static_readiness', 'support'),
    '底线保证/ecl_retirement': ('guarantee.ecl', 'support'),
    '共享 Python 网关工具/query_data_table': ('migration.query_data_table', 'deferred_binding'),
    '共享 Python 网关工具/read_reference_file': ('migration.read_reference_file', 'deferred_binding'),
    '共享 Python 网关工具/read_uploaded_file': ('migration.read_uploaded_file', 'deferred_binding'),
    '共享 Python 网关工具/run_script': ('migration.run_script', 'deferred_binding'),
    'runtime_authoring/input:text': ('input.text', 'implementation'),
    'runtime_authoring/input:number': ('input.number', 'implementation'),
}


def source_key(source, item, environment='code', revision=None):
    return dict(source_id=source, item_id=item, environment=environment, contract_revision=revision)


def canonical_identity(source, item):
    if (source, item) == ('input_value_types', 'input:file'):
        return 'input.file', 'implementation'
    if source == 'source_contract_profiles':
        return 'guarantee.controlled_document_evidence', 'support'
    if source == 'tool_runtime':
        return 'tool.' + item, 'implementation'
    if source == 'runtime_authoring' and item.startswith('input:'):
        return 'input.' + item[6:], 'implementation'
    if source == 'workflow_v2':
        return 'workflow.' + item, 'implementation'
    if source == 'material_blocks':
        return 'material.' + item, 'implementation'
    if source == 'material_templates':
        return 'template.check_one_record', 'implementation'
    if source == 'guardrail_contracts':
        return 'guarantee.' + item, 'support'
    # Scoped ledger identity; not published as a callable entry.
    return 'source.' + source + '/' + item, 'snapshot_instance' if source in DYNAMIC else 'support'


def resolve_merge(target, rows_by_key):
    if target.startswith('tool_runtime/'):
        key = ('tool_runtime', target.split('/', 1)[1])
        row = rows_by_key.get(key)
        if not row or row['proposed_verdict'] != 'keep':
            raise ValueError('merge target is missing, retired or cyclic: ' + target)
        return canonical_identity(*key)
    if target not in MERGE_TARGETS:
        raise ValueError('unresolved merge target: ' + target)
    return MERGE_TARGETS[target]


def compile_policy(snapshot: bytes):
    if hashlib.sha256(snapshot).hexdigest() != SNAPSHOT_SHA256:
        raise ValueError('frozen inventory SHA256 mismatch')
    rows = list(csv.DictReader(io.StringIO(snapshot.decode('utf-8-sig'))))
    by_key = {(r['catalog_id'], r['item_id']): r for r in rows}
    if len(by_key) != len(rows):
        raise ValueError('duplicate inventory key')
    counts = Counter(r['proposed_verdict'] for r in rows)
    if counts != {'keep': 310, 'merge': 115, 'retire': 371, 'needs_user_decision': 32}:
        raise ValueError('frozen inventory count mismatch')
    decisions, targets = [], {}
    pending_counts = Counter()
    for row in rows:
        source, item = row['catalog_id'], row['item_id']
        verdict = row['proposed_verdict']
        if verdict == 'needs_user_decision':
            key = (source, item)
            verdict = 'keep' if key in PENDING_KEEP else 'retire' if key in PENDING_RETIRE else 'merge' if source == 'source_contract_profiles' else None
            if verdict is None:
                raise ValueError('unconfirmed pending key: ' + repr(key))
            pending_counts[verdict] += 1
        retired_nanobot = (source, item) == ('frontend_navigation', 'platform.nanobot')
        if retired_nanobot:
            verdict = 'retire'
        ref, scope = canonical_identity(source, item)
        if verdict == 'merge':
            ref, scope = (canonical_identity(source, item) if source == 'source_contract_profiles'
                          else resolve_merge(row['merge_target'], by_key))
        if source in DYNAMIC:
            scope = 'snapshot_instance'
        if verdict != 'retire':
            targets[ref] = {'scope': scope}
        environments = json.loads(row['asset_environment_status'] or '{}') if source in DYNAMIC else {'code': {}}
        if not environments:
            raise ValueError('dynamic key has no environment: ' + item)
        for environment, metadata in environments.items():
            # Never copy names, owner/patient IDs, URLs, authentication or usage.
            revision_fields = {k: metadata[k] for k in ('config_revision', 'version', 'contract_revision') if k in metadata}
            revision = hashlib.sha256(json.dumps(revision_fields, sort_keys=True).encode()).hexdigest() if revision_fields else 'snapshot_unversioned'
            decisions.append(dict(source_key=source_key(source, item, environment, revision if source in DYNAMIC else None),
                verdict={'keep': 'canonical', 'merge': 'merged', 'retire': 'excluded'}[verdict],
                canonical_ref=ref if verdict != 'retire' else None,
                excluded_reason=('user-confirmed-2026-11-17; nanobot retired; implementation removed' if retired_nanobot else
                                 'confirmed_retirement; discovery_only; implementation_retained' if (source, item) in PENDING_RETIRE
                                 else row['reason']) if verdict == 'retire' else None,
                binding_scope=scope, decision_ref=('user-authorized-nanobot-retirement-2026-11-17' if retired_nanobot else
                          'tasks/platform-capability/organize-per-section-plan.md; user-authorized-A-C-2026-10-08' if source=='workflow_v2' and item in {'document_prepare','document_merge'} else
                          'tasks/platform-capability/prompts/user-table-review-route.report.md; user-authorized-2026-10-07' if (source,item)==('input_value_types','input:file') else DECISION_REF)))
    # Current additions to the frozen 828-row denominator (plan sections 2/8).
    for source, items in (
        ('material_blocks', ['record.medications', 'record.basics', 'record.diagnoses', 'record.procedures',
                             'record.key_labs', 'record.original_pages', 'knowledge.topic_search', 'compute.medication_math']),
        ('material_templates', ['check_one_record/v1/medication_review', 'check_one_record/v1/general_record_check']),
    ):
        for item in items:
            ref, scope = canonical_identity(source, item)
            targets[ref] = {'scope': scope}
            decisions.append(dict(source_key=source_key(source, item), verdict='canonical', canonical_ref=ref,
                                  excluded_reason=None, binding_scope=scope, decision_ref=DECISION_REF))
    for (source, item), ref in NEW_CODE_KEYS.items():
        scope = 'support' if source in {'frontend_navigation', 'policy_references', 'rag_dependencies'} else 'implementation'
        targets[ref] = {'scope': scope}
        decisions.append(dict(source_key=source_key(source, item),
            verdict='merged' if ref in {'input.encounter', 'material.record.original_pages'} else 'canonical', canonical_ref=ref,
            excluded_reason=None, binding_scope=scope,
            decision_ref=(HOSPITAL_DECISION_REF if source == 'frontend_navigation' and item in HOSPITAL_NAV_KEYS else
                          'tasks/b2-runtime/offline/C-ACCEPTANCE-PROTOCOL.md; user-authorized-I3-C-2026-11-10' if (source,item)==('packet_v2','original_pages') else
                          '固定计算方案 v2 §3.5' if item == 'fixed_calculation/v1' else
                          'tasks/b2-runtime/offline/C-ACCEPTANCE-PROTOCOL.md; user-authorized-O2-C-2026-11-09' if source == 'packet_v2' else
                          'tasks/platform-capability/prompts/document-organize-route.report.md; user-confirmed-2026-10-07' if (source,item)==('tool_runtime','read_skill_kb_section') else
                          'tasks/patient-record-platform/his-source-plan-2026-10-08.md#7; user-authorized-batch1-continuation' if source == 'rag_dependencies' and item in {'artifact_paths.patient_record_snapshots', 'patient_record_snapshots.version'} else
                          'tasks/platform-capability/document-identity-cards-plan.md#已确认决定; user-approved-Now1-2026-10-06' if source == 'rag_dependencies' else
                          'tasks/platform-capability/authoring-v3-phase1-implementation-plan.md#4.6; user-approved-2026-10-09' if (source,item)==('frontend_navigation','agent_admin.structured_create') else
                          'frontend/src/app/(admin)/platform-config/encounter-trials/page.tsx; ux8-admin-2aafcfa11' if (source,item)==('frontend_navigation','agent_admin.encounter_trials') else
                          'frontend/src/app/skills/[skillId]/trials/[runId]/page.tsx; ux8-skills-d459cdbc2' if (source,item)==('frontend_navigation','agents.skill_trial') else
                          'backend/app/api/v1/rule_assets.py::require_rule_asset_manager; fix59-WP-A-c58beb295' if (source,item)==('policy_references','rule_asset_manager_owner_clinical_acl') else
                          'tasks/platform-capability/vocabulary/vocabulary-plan.v1.md#7; user-approved-S5-2026-10-05' if source in {'frontend_navigation', 'policy_references'} else
                          'tasks/ppi-review/ppi-review-workflow-plan.v1.md#8; user-authorized-S3S4' if source == 'workflow_v2' else
                          'tasks/platform-capability/catalog-unify-plan.v1.md#3.2; user-requested-batch-type-registration-2026-10-04')))
    if pending_counts != {'keep': 2, 'merge': 23, 'retire': 7}:
        raise ValueError('confirmed pending counts mismatch')
    # Ten subcatalogs are aliases of the parent tool set, not extra executors.
    catalog_snapshot = (ROOT / 'tasks/platform-capability/inventory/catalogs.json').read_bytes()
    if hashlib.sha256(catalog_snapshot).hexdigest() != SOURCE_CATALOGS_SHA256:
        raise ValueError('frozen source catalog SHA256 mismatch')
    catalogs = json.loads(catalog_snapshot)
    for catalog in catalogs:
        if catalog.get('kind') != 'subcatalog':
            continue
        for item in catalog['item_ids']:
            parent = next(d for d in decisions if d['source_key'] == source_key('tool_runtime', item))
            decisions.append({**parent, 'source_key': source_key(catalog['catalog_id'], item),
                              'verdict': 'excluded' if parent['verdict'] == 'excluded' else 'merged'})
    return dict(schema_version='runtime_capability_catalog_policy_v1', source_snapshot_sha256=SNAPSHOT_SHA256,
                decision_status='confirmed', confirmed_at='2026-10-04', decision_ref=DECISION_REF,
                baseline_counts=dict(sorted(counts.items())), confirmed_pending_counts=dict(sorted(pending_counts.items())),
                source_catalogs=sorted({c['catalog_id'] for c in catalogs} | {'material_blocks', 'material_templates', 'packet_v2'}),
                targets=dict(sorted(targets.items())), decisions=sorted(decisions, key=lambda d: json.dumps(d['source_key'], sort_keys=True)))


def encoded_policy(policy):
    return json.dumps(policy, ensure_ascii=False, sort_keys=True, indent=2) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='verify deployed artifact without writing')
    args = parser.parse_args()
    output = ROOT / 'backend/app/services/runtime_capability_catalog_policy.json'
    result = encoded_policy(compile_policy((ROOT / 'tasks/platform-capability/inventory/capabilities.csv').read_bytes()))
    if args.check:
        if output.read_text() != result:
            raise SystemExit('deployed catalog policy differs from confirmed compiler output')
    else:
        output.write_text(result)
    print('catalog policy: ' + ('verified' if args.check else 'generated'))


if __name__ == '__main__':
    main()
