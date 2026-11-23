"""Audit-only references for frontend capability-to-backend policy parity.

This catalog is not imported by production authorization code and never grants
access. The real security boundary remains ``require_role`` plus the existing
resource/owner/department policies used by each API.
"""

BACKEND_POLICY_REFERENCE_CATALOG: dict[str, dict[str, str]] = {
    "public": {"minimum_role": "public", "evidence": "backend/app/api/v1/auth.py"},
    "authenticated_viewer": {"minimum_role": "viewer", "evidence": "backend/app/api/deps.py::get_current_user"},
    "authenticated_member": {"minimum_role": "member", "evidence": "backend/app/api/deps.py::require_role(member)"},
    "authenticated_admin": {"minimum_role": "admin", "evidence": "backend/app/api/deps.py::require_role(admin)"},
    "viewer_resource_acl": {"minimum_role": "viewer", "evidence": "backend/app/services/*_access_policy.py"},
    "agent_exposure_acl": {"minimum_role": "viewer", "evidence": "backend/app/services/agent_exposure_service.py"},
    "capability_library_acl": {"minimum_role": "viewer", "evidence": "backend/app/services/capability_library_service.py"},
    "patient_record_owner_acl": {"minimum_role": "viewer", "evidence": "backend/app/api/v1/patient_records.py::_reader"},
    "member_resource_acl": {"minimum_role": "member", "evidence": "backend/app/services/visibility_policy.py"},
    "member_department_acl": {"minimum_role": "member", "evidence": "backend/app/api/v1/kb_submissions.py"},
    "terminology_admin_or_clinical_source_acl": {"minimum_role": "member", "evidence": "backend/app/services/vocabulary_admin.py::reviewer;candidates"},
    "member_owner_clinical_acl": {"minimum_role": "member", "evidence": "backend/app/api/v1/rule_assets.py"},
    "rule_asset_manager_owner_clinical_acl": {
        "minimum_role": "member",
        "evidence": "backend/app/api/v1/rule_assets.py::require_rule_asset_manager",
    },
    "admin_resource_acl": {"minimum_role": "admin", "evidence": "backend/app/api/deps.py::require_role(admin)"},
    "admin_or_skill_editor_acl": {"minimum_role": "member", "evidence": "backend/app/api/v1/skills.py"},
}
