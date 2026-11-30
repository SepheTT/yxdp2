"""Read-only unified Agent/Skill capability projection.

The projection owns no lifecycle or authorization state. It composes existing
Skill, Version, install, Product Profile and Runtime Resolver facts with a
shared runtime resolution and returns only ordinary product fields.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from app.core.config import get_settings
from app.core.database import fetch_all, fetch_one, loads_json
from app.services.platform_batch_wrapper import platform_batch_wrapper_child, processing_targets
from app.services.agent_product_profile_service import validate_agent_product_profile
from app.services.default_agent_substrate_marker import default_agent_substrate_exclusion_sql
from app.services.default_agent_capability_service import (
    derive_default_agent_capability_action,
    evaluate_default_agent_auto_select,
    resolve_default_agent_execution_route,
)
from app.services.launch_contract_service import (
    infer_launch_contract,
    resolve_version_completion_contract,
)
from app.services.skill_runtime_policy import batch_resolve_runtime_policies
from app.services.skill_service import _normalize_output_object_types, resolve_preferred_entry_shell

PRESENTATIONS = {"all", "agent", "skill"}
RELATIONS = {"all", "created", "installed", "system", "shared"}
KINDS = {"all", "skill", "workflow"}
LIFECYCLES = {"active", "draft", "published", "archived"}
SORTS = {"updated_at", "seq"}  # "seq": hospital agent centre only

_PUBLIC_LAUNCH_CONTRACT_FIELDS = {
    "contract_schema_version",
    "mode",
    "entry_label",
    "result_surface",
    "supports_inline_edit",
    "export_formats",
    "history_mode",
    "runner_scope",
    "accepts_file_types",
    "requires_upload",
    "max_files_per_run",
    "max_file_size_mb",
    "needs_kb_docs",
    "needs_rule_assets",
    "generates_rule_assets",
    "needs_case_pdf",
    "input_mode",
    "inline_input_key",
}

# Default Agent delegation is gated on the completion contract, not on the
# launch entry. Legacy versions stay browsable and manually launchable; they
# just cannot be handed to a Child run until they declare a v3 completion.
_DELEGATE_REASON_MAP = {
    "legacy_v2": "completion_contract_legacy",
    "missing": "completion_contract_missing",
    "invalid": "completion_contract_invalid",
    "validator_unavailable": "completion_validator_unavailable",
}

_PUBLIC_REASON_MAP = {
    "archived": "unavailable",
    "drift_repair_required": "unavailable",
    "not_published": "unavailable",
    "no_published_version": "version_unavailable",
    "runtime_not_ready": "runtime_unavailable",
    "not_general_flexible": "launch_unavailable",
    "install_required": "install_required",
    "skill_not_found": "permission_denied",
}


def _is_table_review_entry(version: dict[str, Any] | None) -> bool:
    """Same rule the run page uses to open the table preparation surface."""
    if not version:
        return False
    from app.services.user_table_review import qualified_definition as user_table_definition
    definition = loads_json(version.get("compiled_dsl_json"), {})
    return bool(user_table_definition(definition))


def _table_batch_run_entry(version: dict[str, Any] | None, runtime_map: dict[str, Any]) -> str | None:
    """The run page of a one-object table skill's published "·表格批量" entry, if the viewer may run it."""
    meta = loads_json((version or {}).get("authoring_meta_json"), {}) or {}
    entry = meta.get("table_batch_entry") if isinstance(meta, dict) else None
    batch_id = str((entry or {}).get("skill_id") or "") if isinstance(entry, dict) else ""
    batch = runtime_map.get(batch_id) or {}
    batch_version = batch.get("version") or {}
    if not batch_id or not batch.get("can_run") or not _is_table_review_entry(batch_version):
        return None
    return (f"/skills/{quote(batch_id, safe='')}/run"
            f"?skill_version_id={quote(str(batch_version.get('skill_version_id') or ''), safe='')}")


def _owner_id(skill: dict[str, Any]) -> str:
    return str(skill.get("owner_user_id") or skill.get("updated_by") or "system")


def content_edit_managed_sql(skill_id_sql: str) -> str:
    """Same installed-metadata/managed-asset boundary as skill_test PATCH (#896)."""
    return f"""(EXISTS (SELECT 1 FROM skill_versions managed_version
        WHERE managed_version.skill_id = {skill_id_sql}
          AND managed_version.authoring_meta_json::jsonb #>> '{{content_release,schema_version}}' = 'content_release_general_install/v1')
        OR EXISTS (SELECT 1 FROM content_managed_assets managed_asset
        WHERE managed_asset.asset_type IN ('skill', 'workflow')
          AND managed_asset.target_refs_json::jsonb ->> 'skill_id' = {skill_id_sql}))"""


def _version_object(version: dict[str, Any] | None, field: str) -> dict[str, Any]:
    value = (version or {}).get(field)
    if not isinstance(value, dict):
        value = loads_json((version or {}).get(field + '_json'), {})
    return value if isinstance(value, dict) else {}


def form_version_source(version: dict[str, Any] | None) -> dict[str, Any] | None:
    meta = _version_object(version, 'authoring_meta')
    source = meta.get('form_source')
    return source if (meta.get('schema_version') == 'general_authoring_apply_v1'
                      and isinstance(source, dict) and source.get('form_draft_id')) else None


def preserved_form_version(skill: dict[str, Any], version: dict[str, Any] | None) -> bool:
    """A non-workflow general version the form did not build; the form edits only its prose and files."""
    return (bool(version) and form_version_source(version) is None
            and str(skill.get('execution_profile') or '') == 'general_flexible'
            and str(version.get('runtime_mode') or 'default') in {'default', 'deep_agent'})


def _candidate_rows(
    conn: Any,
    *,
    subject: dict[str, Any],
    lifecycle: str = "active",
) -> list[dict[str, Any]]:
    from app.services.managed_workflow import exclude_private_steps_sql

    role = str(subject.get("role") or "viewer")
    user_id = str(subject.get("user_id") or "")
    params: list[Any] = []
    owner_sql = (
        "COALESCE(NULLIF(BTRIM(s.owner_user_id), ''), "
        "NULLIF(BTRIM(s.updated_by), ''), 'system')"
    )
    if lifecycle == "archived":
        if role == "admin":
            entitlement_sql = "TRUE"
        elif role == "member":
            entitlement_sql = f"{owner_sql} = %s"
            params.append(user_id)
        else:
            entitlement_sql = "FALSE"
        status_sql = "(s.status = 'archived' OR NULLIF(BTRIM(COALESCE(s.archived_at, '')), '') IS NOT NULL)"
    else:
        status_sql = "s.status IN ('draft', 'published') AND NULLIF(BTRIM(COALESCE(s.archived_at, '')), '') IS NULL"
        if role == "admin":
            # /my-skills is not a governance surface: admins see all published
            # capabilities plus only their own drafts.
            entitlement_sql = f"(s.status = 'published' OR (s.status = 'draft' AND {owner_sql} = %s))"
            params.append(user_id)
        elif role == "viewer":
            entitlement_sql = "s.status = 'published' AND s.visibility_scope IN ('system', 'shared')"
        else:
            entitlement_sql = f"""(
                (s.status = 'draft' AND {owner_sql} = %s)
                OR (
                    s.status = 'published'
                    AND (
                        {owner_sql} = %s
                        OR s.visibility_scope IN ('system', 'shared')
                        OR EXISTS (
                            SELECT 1 FROM skill_installs entitlement_install
                             WHERE entitlement_install.installed_skill_id = s.skill_id
                               AND entitlement_install.user_id = %s
                               AND entitlement_install.status = 'active'
                        )
                    )
                )
            )"""
            params.extend([user_id, user_id, user_id])

    return list(fetch_all(
        conn,
        f"""SELECT s.*, {content_edit_managed_sql('s.skill_id')} AS content_edit_managed,
                   (SELECT COUNT(*) FROM skill_versions published_count
                     WHERE published_count.skill_id = s.skill_id
                       AND published_count.is_published = 1) AS published_version_count
              FROM skills s
             WHERE {status_sql}
               AND NULLIF(BTRIM(COALESCE(s.replaced_by_skill_id, '')), '') IS NULL
               AND {default_agent_substrate_exclusion_sql(skill_alias='s', version_alias='sv_capability_hidden')}
               AND {exclude_private_steps_sql('s.skill_id')}
               AND {entitlement_sql}
             ORDER BY s.updated_at DESC, s.skill_id ASC""",
        tuple(params),
    ) or [])


def _agent_group_member_ids(conn: Any, *, subject: dict[str, Any], agent_group_id: str | None) -> set[str] | None:
    """Member skill ids of one of the viewer's own agent groups.

    ``None`` means "no group filter". A group that does not exist, is deleted or
    belongs to someone else yields an empty set: /my-skills only ever filters by
    the current user's own groups, so an unknown id must not widen the list.
    """
    group_id = str(agent_group_id or "").strip()
    if not group_id:
        return None
    owned = fetch_one(
        conn,
        """SELECT id FROM mda_agent_groups
            WHERE id = %s AND created_by = %s AND deleted_at IS NULL AND type = 0""",
        (group_id, str(subject.get("user_id") or "")),
    )
    if not owned:
        return set()
    rows = fetch_all(
        conn,
        "SELECT agent_id FROM mda_agent_group_members WHERE group_id = %s",
        (group_id,),
    )
    return {str(row.get("agent_id")) for row in (rows or []) if row.get("agent_id")}


def _latest_unpublished_version_map(conn: Any, skill_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not skill_ids:
        return {}
    rows = fetch_all(
        conn,
        """SELECT DISTINCT ON (candidate.skill_id) candidate.*
             FROM skill_versions candidate
             LEFT JOIN LATERAL (
                 SELECT MAX(published.created_at) AS published_created_at
                   FROM skill_versions published
                  WHERE published.skill_id = candidate.skill_id
                    AND published.is_published = 1
             ) current_publish ON TRUE
            WHERE candidate.skill_id = ANY(%s)
              AND candidate.is_published = 0
              AND (
                  current_publish.published_created_at IS NULL
                  OR candidate.created_at > current_publish.published_created_at
              )
            ORDER BY candidate.skill_id, candidate.created_at DESC, candidate.skill_version_id DESC""",
        (skill_ids,),
    )
    return {str(row.get("skill_id") or ""): dict(row) for row in rows or []}


def _latest_timestamp(*values: Any) -> Any:
    present = [value for value in values if value is not None and str(value).strip()]
    return max(present, key=lambda value: str(value)) if present else None


def _listing_map(conn: Any, skill_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not skill_ids:
        return {}
    rows = fetch_all(
        conn,
        """SELECT DISTINCT ON (skill_id)
                  skill_id, display_name, display_description, tags, status, updated_at
             FROM skill_market_listings
            WHERE skill_id = ANY(%s)
            ORDER BY skill_id, (status = 'published') DESC, updated_at DESC NULLS LAST""",
        (skill_ids,),
    )
    return {str(row.get("skill_id") or ""): dict(row) for row in rows or []}


def _safe_tags(value: Any) -> list[str]:
    parsed = value if isinstance(value, list) else loads_json(value, [])
    if not isinstance(parsed, list):
        return []
    return list(dict.fromkeys(str(item).strip() for item in parsed if str(item or "").strip()))


_ROLE_INTRO = re.compile(
    r"^(?:(?:你|您)(?:的角色|是|扮演|将扮演)|请(?:你)?扮演|角色(?:设定|说明)?\s*[:：]|"
    r"系统提示词\s*[:：]|you\s+are\b|act\s+as\b|role\s*[:：])", re.IGNORECASE,
)
_DESCRIPTION_SENTENCE = re.compile(r"(?<=[。！？!?])|(?<=\.)\s+|\n+")
_TASK_START = re.compile(r"^(?:你的任务是|任务(?:描述)?\s*[:：]|用途\s*[:：])\s*")


def _description_sentence(text: str) -> str:
    return re.sub(r"^(?:#{1,6}\s+|[-*+]\s+)", "", text.strip()).strip("*_「」“” ")


def _card_description(overview, task_description, skill_name):
    """Prefer display copy, with a short task fallback for imported prompts."""
    overview = str(overview or "").strip()
    if overview and not any(_ROLE_INTRO.match(_description_sentence(line))
            for line in _DESCRIPTION_SENTENCE.split(overview)):
        return overview
    task = str(task_description or "").strip()
    # Markdown imports may prefix the task synopsis with the skill title.
    for colon in ("：", ":"):
        if skill_name and task.startswith(skill_name + colon):
            task = task[len(skill_name) + 1:].lstrip()
            break
    short_fallback = None
    for line in task.splitlines():
        if re.match(r"^\s*#{1,6}\s+", line):
            continue
        line_text = _description_sentence(line)
        for fragment in _DESCRIPTION_SENTENCE.split(line):
            sentence = _TASK_START.sub("", _description_sentence(fragment))
            if not sentence or _ROLE_INTRO.match(sentence):
                continue
            # Defer unpunctuated short lines until we see whether a description follows.
            if (sentence == line_text and len(line_text) <= 8
                    and not line_text.endswith(("。", "！", "？", ".", "!", "?", "…"))):
                short_fallback = sentence
                break
            return sentence
    return short_fallback


def _public_launch_contract(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {key: value[key] for key in _PUBLIC_LAUNCH_CONTRACT_FIELDS if key in value}


def _compiled_format(version: dict[str, Any] | None) -> str:
    if not version:
        return ""
    compiled = version.get("compiled_dsl")
    if not isinstance(compiled, dict):
        compiled = loads_json(version.get("compiled_dsl_json"), {})
    return str(compiled.get("format") or "") if isinstance(compiled, dict) else ""


def derive_ability_kind(
    skill: dict[str, Any],
    *,
    editable_version: dict[str, Any] | None,
    runnable_version: dict[str, Any] | None,
) -> str:
    if str(skill.get("skill_kind") or "").strip().lower() == "workflow":
        return "workflow"
    if any(
        str((version or {}).get("runtime_mode") or "").strip().lower() == "workflow"
        for version in (editable_version, runnable_version)
    ):
        return "workflow"
    if str(skill.get("skill_category") or "").strip().lower() == "workflow":
        return "workflow"
    return "skill"


def _workflow_requires_fixed_view(version: dict[str, Any]) -> bool:
    # Mirror the existing V2 form's representability boundary, using the host
    # registry rather than a second list of clinical/fixed node names.
    from app.services.general_workflow_v2_registry import FORM_EDITABLE_NODE_TYPES

    compiled = version.get("compiled_dsl")
    if not isinstance(compiled, dict):
        compiled = loads_json(version.get("compiled_dsl_json"), {})

    def fixed(graph: Any) -> bool:
        if not isinstance(graph, dict) or not isinstance(graph.get("nodes"), list):
            return True
        for node in graph["nodes"]:
            if not isinstance(node, dict) or node.get("type") not in FORM_EDITABLE_NODE_TYPES:
                return True
            config = node.get("config") or {}
            if not isinstance(config, dict):
                return True
            if node.get("type") in {"table_prepare","table_review_result"} and config.get("mode") != "user_table_review/v1":
                return True
            fields = config.get("fields", [])
            if not isinstance(fields, list):
                return True
            if node.get("type") == "start_input" and any(
                isinstance(field, dict) and field.get("type") == "list<encounter>"
                for field in fields
            ):
                return True
            if config.get("body") and fixed(config["body"]):
                return True
        return False

    return fixed(compiled)


def derive_editor_contract(
    skill: dict[str, Any],
    *,
    ability_kind: str,
    editable_version: dict[str, Any] | None,
    role: str,
    can_manage: bool,
    runnable_version: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if can_manage and skill.get('content_edit_managed'):
        return {'editor_kind': 'none', 'editor_url': None, 'blocked_reason': 'content_release_managed'}
    if ability_kind == "workflow":
        # Version browsing currently accepts owners/admins or shared/system
        # visibility. An install alone does not grant the versions API access.
        if not can_manage and skill.get("visibility_scope") not in {"system", "shared"}:
            return {"editor_kind": "none", "editor_url": None, "view_url": None, "blocked_reason": "not_owner"}
        version = editable_version if can_manage and editable_version else runnable_version
        if not version:
            return {"editor_kind": "none", "editor_url": None, "view_url": None, "blocked_reason": "no_editable_draft"}
        skill_id = quote(str(skill.get("skill_id") or ""), safe="")
        version_id = quote(str(version.get("skill_version_id") or ""), safe="")
        workflow_format = _compiled_format(version)
        if workflow_format == "general_workflow_v2":
            url = f"/skill-studio/flow/{skill_id}?format=general_workflow_v2&version_id={version_id}"
            reason = "fixed_workflow_read_only" if _workflow_requires_fixed_view(version) else "not_owner" if not can_manage else None
            return {"editor_kind": "workflow_v2", "editor_url": url if not reason else None,
                    "view_url": url + "&view=readonly" if reason else None, "blocked_reason": reason}
        return {"editor_kind": "none", "editor_url": None, "blocked_reason": "not_owner" if not can_manage else "workflow_format_unsupported"}

    if not can_manage:
        return {"editor_kind": "none", "editor_url": None, "blocked_reason": "not_owner"}
    form_version = editable_version or runnable_version
    source = form_version_source(form_version)
    if (source or {}).get('workspace_root_id'):
        return {'editor_kind': 'form', 'editor_url': '/skill-studio/create'
                f"?skill_id={quote(str(skill.get('skill_id') or ''), safe='')}"
                f"&version_id={quote(str(form_version.get('skill_version_id') or ''), safe='')}",
                'blocked_reason': None}
    # Versions made the old way, or imported, run as published but are no longer edited in a form.
    if source:
        return {'editor_kind': 'none', 'editor_url': None, 'blocked_reason': 'legacy_authoring_read_only'}
    if preserved_form_version(skill, form_version):
        return {'editor_kind': 'none', 'editor_url': None, 'blocked_reason': 'imported_read_only'}
    if not editable_version:
        return {"editor_kind": "none", "editor_url": None, "blocked_reason": "no_editable_draft"}

    return {
        "editor_kind": "none",
        "editor_url": None,
        "blocked_reason": "non_form_authoring_unsupported",
    }


def get_capability_editor(conn: Any, *, skill_id: str, version_id: str | None, subject: dict[str, Any]) -> dict[str, Any]:
    """Exact-version detail entry uses the same projection as the library cards."""
    skill = fetch_one(conn, f"SELECT s.*, {content_edit_managed_sql('s.skill_id')} AS content_edit_managed FROM skills s WHERE s.skill_id=%s", (skill_id,))
    if not skill:
        raise ValueError('skill_not_found')
    owner = _owner_id(skill) == subject.get('user_id')
    role = str(subject.get('role') or 'viewer')
    # Nonowners must not get private version/editor information.
    if not owner and role != 'admin':
        return {'editor_kind': 'none', 'editor_url': None, 'blocked_reason': 'not_owner'}
    if version_id:
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s', (skill_id, version_id))
    else:
        version = fetch_one(conn, '''SELECT * FROM skill_versions WHERE skill_id=%s
            ORDER BY created_at DESC, skill_version_id DESC LIMIT 1''', (skill_id,))
    if not version:
        raise ValueError('version_not_found')
    from app.services.managed_workflow import private_step
    if private_step(version) is not None:
        raise ValueError('version_not_found')
    from app.services.authoring_workspace_identity import editor
    if role != 'viewer' and not skill.get('content_edit_managed'):
        if contract := editor(conn, version, user_id=subject.get('user_id'), explicit=bool(version_id)):
            return contract
    kind = derive_ability_kind(skill, editable_version=version, runnable_version=None)
    contract = derive_editor_contract(skill, ability_kind=kind, editable_version=version, role=role,
                                      can_manage=role != 'viewer')
    if ((contract['blocked_reason'] == 'imported_read_only' or contract['editor_kind'] == 'workflow_v2')
            and version.get('package_id')
            and not version.get('is_published') and not version.get('snapshot_digest')
            and not version.get('published_at') and not version.get('published_version_number')
            and not version.get('origin_listing_id') and not skill.get('archived_at')
            and skill.get('status') != 'archived'):
        imported = fetch_one(conn, """SELECT 1 FROM skill_packages
            WHERE package_id=%s AND materialized_skill_id=%s AND materialized_version_id=%s
              AND source_type IN ('local_upload', 'remote_personal', 'upload_file')""",
            (version['package_id'], skill_id, version['skill_version_id']))
        if imported:
            contract['trial_import_version_id'] = str(version['skill_version_id'])
    return contract


def _matches_query(item: dict[str, Any], query: str) -> bool:
    needles = [
        token for token in re.split(r"[\s,，;；|/]+", query.strip().lower())
        if token
    ]
    if not needles:
        return True
    display = item["display"]
    haystack = [
        display.get("name"),
        display.get("description"),
        display.get("category"),
        *display.get("tags", []),
        *item.get("_search_terms", []),
    ]
    searchable = "\n".join(str(value or "").lower() for value in haystack)
    return any(needle in searchable for needle in needles)


def _matches_relation(item: dict[str, Any], relation: str) -> bool:
    if relation == "all":
        return True
    key = {
        "created": "created_by_me",
        "installed": "installed",
        "system": "system",
        "shared": "shared",
    }[relation]
    return bool(item["relations"].get(key))


def _facet_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "all": len(items),
        "agent": sum(item["presentation"] == "agent" for item in items),
        "skill": sum(item["presentation"] == "skill" for item in items),
        "created": sum(bool(item["relations"]["created_by_me"]) for item in items),
        "installed": sum(bool(item["relations"]["installed"]) for item in items),
        "system": sum(bool(item["relations"]["system"]) for item in items),
        "shared": sum(bool(item["relations"]["shared"]) for item in items),
    }


def _kind_facet_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "all": len(items),
        "skill": sum(item["ability_kind"] == "skill" for item in items),
        "workflow": sum(item["ability_kind"] == "workflow" for item in items),
    }


def _lifecycle_facet_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "active": sum(item["lifecycle"]["status"] != "archived" for item in items),
        "draft": sum(item["lifecycle"]["status"] == "draft" for item in items),
        "published": sum(item["lifecycle"]["status"] == "published" for item in items),
        "archived": sum(item["lifecycle"]["status"] == "archived" for item in items),
    }


def list_capability_library(
    conn: Any,
    *,
    subject: dict[str, Any],
    presentation: str = "all",
    kind: str = "all",
    relation: str = "all",
    lifecycle: str = "active",
    sort: str = "updated_at",
    query: str | None = None,
    category: str | None = None,
    processing_target: str | None = None,
    agent_group_id: str | None = None,
    page: int = 1,
    page_size: int = 24,
) -> dict[str, Any]:
    if presentation not in PRESENTATIONS:
        raise ValueError("capability_presentation_invalid")
    if relation not in RELATIONS:
        raise ValueError("capability_relation_invalid")
    if kind not in KINDS:
        raise ValueError("capability_kind_invalid")
    if lifecycle not in LIFECYCLES:
        raise ValueError("capability_lifecycle_invalid")
    if sort not in SORTS:
        raise ValueError("capability_sort_invalid")

    candidates = _candidate_rows(conn, subject=subject, lifecycle=lifecycle)
    # Defensive de-duplication protects the product contract even if future SQL
    # joins accidentally multiply a Skill row.
    skill_map = {
        str(row.get("skill_id") or ""): dict(row)
        for row in candidates
        if str(row.get("skill_id") or "").strip()
    }
    skill_ids = list(skill_map)
    user_id = str(subject.get("user_id") or "")
    editable_skill_ids = [
        skill_id for skill_id, skill in skill_map.items()
        if _owner_id(skill) == user_id
        or str(subject.get("role") or "") == "admin"
    ]
    # Ordinary members only hydrate their own drafts. Admins may edit visible
    # capabilities owned by others, matching the existing revise API ACL.
    editable_versions = _latest_unpublished_version_map(conn, editable_skill_ids)
    runtime_map = batch_resolve_runtime_policies(
        conn,
        skill_ids,
        user_id=str(subject.get("user_id") or ""),
        is_admin=str(subject.get("role") or "") == "admin",
        purpose="capability_library",
        require_general=False,
        prefetched_skills=skill_map,
    )
    from app.services.published_version_display import published_version_numbers
    version_numbers = published_version_numbers(conn, skill_ids)
    listings = _listing_map(conn, skill_ids)
    role = str(subject.get("role") or "viewer")
    agent_detail_flag = bool(get_settings().feature_agent_catalog_v1)

    projected: list[dict[str, Any]] = []
    for skill_id in skill_ids:
        skill = skill_map[skill_id]
        runtime = runtime_map.get(skill_id, {})
        runnable_version = runtime.get("version") or {}
        editable_version = editable_versions.get(skill_id)
        # Keep runtime_map intact: single cards and launch resolvers need shells.
        if any(platform_batch_wrapper_child(conn, version)
               for version in (runnable_version, editable_version) if version):
            continue
        # Preserve the existing Skill projection; the newly exposed admin draft
        # entry only applies to workflows, including legacy runtime_mode rows.
        if _owner_id(skill) != user_id and derive_ability_kind(
            skill, editable_version=editable_version, runnable_version=runnable_version,
        ) != "workflow":
            editable_version = None
        display_version = runnable_version or editable_version or {}
        listing = listings.get(skill_id, {})
        profile_validation = validate_agent_product_profile(skill.get("agent_product_profile_json"))
        profile = profile_validation.get("profile") or {}
        is_agent = bool(profile_validation.get("valid") and profile.get("agent_enabled"))

        inferred_contract = (
            infer_launch_contract(skill=skill, version=runnable_version)
            if runnable_version else {}
        )
        launch_contract = _public_launch_contract(inferred_contract)
        output_types = _normalize_output_object_types(
            loads_json(
                runnable_version.get("output_object_types_json"),
                runnable_version.get("output_object_types_json"),
            ),
            execution_profile=str(skill.get("execution_profile") or ""),
            runtime_mode=str(runnable_version.get("runtime_mode") or "default"),
        ) if runnable_version else []
        entry_shell_policy = str(runnable_version.get("entry_shell_policy") or "").strip() or None
        preferred_entry_shell = resolve_preferred_entry_shell(
            skill,
            runnable_version or None,
            launch_contract=inferred_contract,
        )
        execution_route = resolve_default_agent_execution_route(preferred_entry_shell)
        table_review_entry = _is_table_review_entry(runnable_version)
        table_batch_run_entry = _table_batch_run_entry(runnable_version, runtime_map)
        listing_tags = _safe_tags(listing.get("tags"))
        display = {
            "name": str(profile.get("display_name") if is_agent else skill.get("skill_name") or "未命名能力"),
            "description": _card_description(
                profile.get("short_description") if is_agent else listing.get("display_description"),
                display_version.get("clinical_intent"), skill.get("skill_name"),
            ),
            "category": str(
                profile.get("product_category") if is_agent else skill.get("skill_category") or ""
            ).strip() or None,
            "tags": _safe_tags(profile.get("tags")) if is_agent else listing_tags,
        }
        relations = {
            "created_by_me": _owner_id(skill) == user_id,
            "installed": bool(runtime.get("is_installed")),
            "system": str(skill.get("visibility_scope") or "user") == "system",
            "shared": str(skill.get("visibility_scope") or "user") == "shared",
        }
        can_launch = role != "viewer" and bool(runtime.get("can_run"))
        if role == "viewer":
            reason = "viewer_browse_only"
        elif can_launch:
            reason = None
        elif str(skill.get("status") or "") == "draft":
            reason = "draft_not_published"
        else:
            reason = _PUBLIC_REASON_MAP.get(str(runtime.get("reason") or ""), "unavailable")
        # The authoritative resolver reads the raw persisted contract, so a row
        # that slipped past a write-side gate is still refused here.
        completion = resolve_version_completion_contract(runnable_version or None, skill=skill)
        if execution_route == "child_run":
            can_delegate = can_launch and completion.is_valid_v3
            delegate_reason = (
                None
                if can_delegate
                else (
                    _DELEGATE_REASON_MAP.get(completion.status, "completion_contract_invalid")
                    if can_launch
                    else reason
                )
            )
        else:
            # Entry Shell capabilities are a hand-off, not a Child run, so they
            # carry no Child completion obligation.
            can_delegate = can_launch
            delegate_reason = None if can_delegate else reason
        can_manage = role != "viewer" and (role == "admin" or relations["created_by_me"])
        published_version_count = int(skill.get("published_version_count") or 0)
        ability_kind = derive_ability_kind(
            skill,
            editable_version=editable_version,
            runnable_version=runnable_version,
        )
        authoring = derive_editor_contract(
            skill,
            ability_kind=ability_kind,
            editable_version=editable_version,
            role=role,
            can_manage=can_manage,
            # main never offered other authors' ordinary Skill card editors.
            # Preserve that boundary when falling back to a published form;
            # admins can still edit its exact version through the detail page.
            runnable_version=(runnable_version or None) if relations['created_by_me'] or ability_kind == 'workflow' else None,
        )
        if can_manage and not skill.get('content_edit_managed') and (editable_version or runnable_version):
            from app.services.authoring_workspace_identity import editor
            authoring = editor(conn, editable_version or runnable_version, user_id=user_id, explicit=False) or authoring
        lifecycle_status = (
            "archived"
            if str(skill.get("status") or "") == "archived" or skill.get("archived_at")
            else "draft"
            if str(skill.get("status") or "") == "draft"
            else "published"
        )
        auto_select = evaluate_default_agent_auto_select(
            skill=skill,
            version=runnable_version or None,
            published_version_count=published_version_count,
            role=role,
            can_run=can_launch,
            display_name=str(display.get("name") or ""),
            display_description=str(display.get("description") or ""),
            execution_route=execution_route,
            require_opt_in=True,
        )
        agent_detail_available = bool(
            is_agent
            and agent_detail_flag
            and runtime.get("can_run")
            and published_version_count == 1
            and launch_contract.get("mode")
            and output_types
        )
        item = {
            "skill_id": skill_id,
            "seq": skill.get("seq"),
            "tag": str(skill.get("tag") or ""),
            "ability_kind": ability_kind,
            "presentation": "agent" if is_agent else "skill",
            "updated_at": _latest_timestamp(
                skill.get("updated_at"),
                editable_version.get("created_at") if editable_version else None,
            ),
            "display": display,
            "processing_targets": processing_targets(display_version),
            "relations": relations,
            "install": {
                "install_id": runtime.get("active_install_id"),
                "installed_at": runtime.get("active_installed_at"),
            },
            "availability": {
                "can_browse": True,
                "can_launch": can_launch,
                "reason": reason,
                "can_delegate": can_delegate,
                "delegate_reason": delegate_reason,
                "can_auto_select": bool(auto_select["eligible"]),
                "auto_select_reason": auto_select["reason"],
            },
            "completion_contract": {
                "status": completion.status,
                "kind": completion.kind,
                "formats": completion.formats,
            },
            "lifecycle": {
                "status": lifecycle_status,
                "has_published_version": bool(published_version_count),
                "has_unpublished_changes": bool(editable_version),
                "editable_version_id": (editable_version or {}).get("skill_version_id") or None,
                "runnable_version_id": runnable_version.get("skill_version_id") or None,
                "runnable_version_label": runnable_version.get("version_label") or None,
                "runnable_version_number": version_numbers.get(runnable_version.get("skill_version_id")),
                "can_edit": can_manage,
                "can_share": can_manage,
                "can_archive": can_manage and lifecycle_status != "archived",
                "can_delete": can_manage,
                "can_uninstall": role in {"member", "admin"} and relations["installed"],
            },
            "authoring": authoring,
            "launch_contract": launch_contract,
            "resolved_version_id": runnable_version.get("skill_version_id") or None,
            "execution_route": execution_route,
            "entry_shell_policy": entry_shell_policy,
            "preferred_entry_shell": preferred_entry_shell,
            "table_review_entry": table_review_entry,
            "table_batch_run_entry": table_batch_run_entry,
            "output_object_types": output_types,
            "agent_detail_available": agent_detail_available,
            "_search_terms": [
                skill.get("skill_name"),
                display_version.get("clinical_intent"),
                listing.get("display_name"),
                listing.get("display_description"),
                *(profile.get("use_cases") or []),
            ],
        }
        item["capability_action"] = derive_default_agent_capability_action(item)
        projected.append(item)

    normalized_query = str(query or "").strip()
    normalized_category = str(category or "").strip()
    group_member_ids = _agent_group_member_ids(conn, subject=subject, agent_group_id=agent_group_id)
    scoped = [
        item for item in projected
        if (not normalized_category or item["display"].get("category") == normalized_category)
        and (not processing_target or processing_target in item["processing_targets"])
        and (group_member_ids is None or item["skill_id"] in group_member_ids)
        and _matches_query(item, normalized_query)
    ]
    lifecycle_scoped = [
        item for item in scoped
        if (
            lifecycle == "active" and item["lifecycle"]["status"] != "archived"
        ) or item["lifecycle"]["status"] == lifecycle
    ]
    facets = _facet_counts(lifecycle_scoped)
    kind_facets = _kind_facet_counts(lifecycle_scoped)
    lifecycle_facets = _lifecycle_facet_counts(scoped)
    filtered = [
        item for item in lifecycle_scoped
        if (presentation == "all" or item["presentation"] == presentation)
        and (kind == "all" or item["ability_kind"] == kind)
        and _matches_relation(item, relation)
    ]
    if sort == "seq" or group_member_ids is not None:
        # Hospital agent centre (explicit sort=seq or a group filter): seq first.
        filtered.sort(
            key=lambda item: (
                item.get("seq") is not None,
                item["seq"] if item.get("seq") is not None else 0,
                str(item.get("updated_at") or ""),
                str(item.get("skill_id") or ""),
            ),
            reverse=True,
        )
    else:
        filtered.sort(key=lambda item: (str(item.get("updated_at") or ""), str(item.get("skill_id") or "")),
                      reverse=True)
    total = len(filtered)
    start = (page - 1) * page_size
    page_items = filtered[start:start + page_size]

    for item in page_items:
        item.pop("_search_terms", None)

    return {
        "items": page_items,
        "facets": facets,
        "kind_facets": kind_facets,
        "lifecycle_facets": lifecycle_facets,
        "page": page,
        "page_size": page_size,
        "total": total,
    }


SKILL_TAG_MAX_CHARS = 40


def _tag_skill(conn: Any, skill_id: str, subject: dict[str, Any], *, lock: bool = False) -> dict[str, Any]:
    from app.services.skill_lifecycle_service import can_manage_skill_lifecycle

    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s" + (" FOR UPDATE" if lock else ""), (skill_id,))
    if not skill:
        raise LookupError("skill_not_found")
    if not can_manage_skill_lifecycle(subject, skill, allow_owner=True):
        raise PermissionError("skill_tag_forbidden")
    return skill


def get_skill_tag(conn: Any, *, skill_id: str, subject: dict[str, Any]) -> dict[str, Any]:
    """Hospital capability-card label (skills.tag): skill-level text, not versioned."""
    skill = _tag_skill(conn, skill_id, subject)
    return {"skill_id": skill_id, "tag": str(skill.get("tag") or "")}


def set_skill_tag(conn: Any, *, skill_id: str, tag: str, subject: dict[str, Any]) -> dict[str, Any]:
    from app.core.database import execute

    value = str(tag or "").strip()
    if len(value) > SKILL_TAG_MAX_CHARS:
        raise ValueError("skill_tag_too_long")
    _tag_skill(conn, skill_id, subject, lock=True)
    execute(conn, "UPDATE skills SET tag = %s WHERE skill_id = %s", (value, skill_id))
    return {"skill_id": skill_id, "tag": value}

