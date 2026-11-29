"""Read-only Studio projections the frozen Workflow V2 UI needs.

M5 is a UI milestone: nothing here changes node semantics, the scheduler, an
executor, graph validation, the evidence rules, the publish proof, the DB
schema or runtime authority.  Every function is a *projection* over owners that
M1-M4 already closed:

* ``build_workflow_v2_resource_catalog`` — the member-safe knowledge and
  capability catalog the knowledge-scope picker and the 调用能力 picker must
  select from.  The authoring host already refuses any ref that is not in this
  catalog (``_assert_v2_refs_from_catalog``), so a canvas that offered a wider
  list would only produce drafts Apply then rejects.
* ``build_workflow_v2_publish_readiness`` — the publish view's facts.  It calls
  the *same* compiler and the *same* publish gate the publish transaction calls
  and reports what they say; it never re-implements either, and it never writes.

The catalog deliberately reuses ``DbDependencyResolver`` — the resolver that
freezes a scope — so "选得到" and "冻结得了" can never drift apart.
"""

from __future__ import annotations

from typing import Any

from app.core.database import fetch_all, fetch_one, loads_json

# Keep the picker bounded; the catalog is a chooser, not an export.
MAX_CATALOG_DOCUMENTS = 200
MAX_CATALOG_COLLECTIONS = 100

RESOURCE_CATALOG_SCHEMA_VERSION = 1
PUBLISH_READINESS_SCHEMA_VERSION = 1
PUBLISH_RESULT_SCHEMA_VERSION = 1


def _document_rows(conn: Any, *, user_id: str, is_admin: bool) -> list[dict[str, Any]]:
    from app.services.visibility_policy import visibility_where_for_files

    vis_sql, vis_params = visibility_where_for_files(
        user_id=user_id,
        is_admin=is_admin,
        table_alias="f",
    )
    return fetch_all(
        conn,
        f"""
        SELECT d.doc_id, d.doc_title, d.index_status, d.is_searchable, f.folder_id
        FROM kb_documents d
        JOIN files f ON f.file_id = d.source_file_id
        WHERE f.lifecycle_status = 'active' AND {vis_sql}
        ORDER BY d.doc_title, d.doc_id
        LIMIT {MAX_CATALOG_DOCUMENTS}
        """,
        tuple(vis_params),
    )


def read_workflow_v2_resource_definitions(
    conn: Any, *, user_id: str, is_admin: bool
) -> dict[str, Any]:
    """Everything a V2 step may point at, as business facts only.

    Documents and collections carry business name, readiness and — for a
    collection — how many readable documents it currently holds.  Storage
    paths, chunk ids and the canonical doc ids a collection expands into never
    appear: the canvas submits the author's ``scope_refs`` and the host expands
    them at freeze time.
    """

    from app.services.general_workflow_v2_service import (
        build_workflow_v2_skill_catalog,
        workflow_v2_collection_readiness,
    )
    from app.services.library_folder_service import list_folders

    documents = [
        {
            "id": str(row.get("doc_id") or ""),
            "display_name": str(row.get("doc_title") or ""),
            "ready": bool(row.get("is_searchable")) and row.get("index_status") == "success",
            "reason_code": (
                None
                if bool(row.get("is_searchable")) and row.get("index_status") == "success"
                else "workflow_knowledge_not_indexed"
            ),
        }
        for row in _document_rows(conn, user_id=user_id, is_admin=is_admin)
        if row.get("doc_id")
    ]

    collections: list[dict[str, Any]] = []
    for folder in list_folders(conn, user_id=user_id, is_admin=is_admin)[:MAX_CATALOG_COLLECTIONS]:
        collection_id = str(folder.get("folder_id") or "")
        if not collection_id:
            continue
        readiness = workflow_v2_collection_readiness(
            conn, collection_id=collection_id, user_id=user_id, is_admin=is_admin
        )
        collections.append(
            {
                "id": collection_id,
                "display_name": str(folder.get("folder_name") or ""),
                "ready": bool(readiness.get("ready")),
                "reason_code": readiness.get("reason_code"),
                "document_count": int(readiness.get("document_count") or 0),
            }
        )

    return {
        "schema_version": RESOURCE_CATALOG_SCHEMA_VERSION,
        "documents": documents,
        "collections": collections,
        "capabilities": build_workflow_v2_skill_catalog(conn, user_id=user_id, is_admin=is_admin),
    }


def build_workflow_v2_resource_catalog(conn: Any, *, user_id: str, is_admin: bool) -> dict[str, Any]:
    from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog
    return build_runtime_capability_catalog(conn, user_id=user_id,
        role='admin' if is_admin else 'member')['resources']


def read_workflow_v2_call_contract(
    conn: Any, *, skill_id: str, version_id: str, user_id: str, is_admin: bool,
) -> dict[str, Any]:
    """Live discovery first, then exact published pin. Refusals contain no contract."""
    import hashlib
    import json
    from app.services.general_workflow_v2_registry import NODE_SPECS
    from app.services.general_workflow_v2_service import (
        DbDependencyResolver, DependencyUnavailable, require_workflow_v2_enabled,
        workflow_v2_child_input_fields,
    )

    require_workflow_v2_enabled()
    identity = {"schema_version": 1, "skill_id": skill_id, "version_id": version_id}
    def refused(code):
        return {**identity, "callable": False, "reason_code": code}

    entries = build_workflow_v2_resource_catalog(conn, user_id=user_id, is_admin=is_admin)["capabilities"]
    entry = next((e for e in entries if e.get("skill_id") == skill_id
                  and e.get("callable") and e.get("selectable")), None)
    if entry is None:
        return refused("workflow_skill_unavailable")
    try:
        resolved = DbDependencyResolver(conn, user_id=user_id, is_admin=is_admin,
            ensure_bindings=False).resolve_skill(node_id="call-contract", skill_id=skill_id, skill_version_id=version_id)
    except (DependencyUnavailable, ValueError, OSError):
        return refused("workflow_skill_unavailable")
    if resolved.get("skill_id") != skill_id or resolved.get("skill_version_id") != version_id:
        return refused("workflow_skill_pin_invalid")
    if resolved.get("external_write_capable"):
        return refused("external_write")
    if resolved.get("document_section_child"):
        return refused("workflow_skill_unavailable")
    output_schema = resolved.get("output_schema") or {}
    contract = output_schema.get("result_contract")
    result = {**identity, "version_label": resolved.get("version_label") or "",
        "display_name": entry.get("display_name") or "", "callable": True, "reason_code": None,
        "input_fields": workflow_v2_child_input_fields(resolved.get("input_schema")),
        "output_fields": [f.as_dict() for f in NODE_SPECS["skill"].output_schema],
        "result_contract": contract if isinstance(contract, dict) else None}
    result["contract_hash"] = hashlib.sha256(json.dumps(result, ensure_ascii=False,
        sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return result


def read_workflow_v2_draft(
    conn: Any,
    *,
    skill_id: str,
    version_id: str,
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    """The stored draft plus the ETag the next autosave must present.

    The editor cannot compute the ETag itself — it is a host digest — so
    without this read its first compare-and-swap would have nothing to compare
    against. Returning it here keeps the autosave strict instead of tempting a
    "no ETag means overwrite" escape hatch.
    """

    from app.services.general_workflow_v2_service import (
        is_workflow_v2_definition,
        normalize_workflow_v2_definition,
        require_workflow_v2_enabled,
        workflow_v2_hashes,
    )

    require_workflow_v2_enabled()
    row = fetch_one(
        conn,
        """
        SELECT sv.skill_version_id, sv.is_published, sv.compiled_dsl_json,
               sv.validation_result, sv.validation_messages_json, sv.authoring_meta_json,
               sv.input_schema_json, sv.output_schema_json, sv.skill_id,
               s.owner_user_id, s.updated_by
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_id = %s AND sv.skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not row:
        raise LookupError("version_not_found")
    owner = str(row.get("owner_user_id") or row.get("updated_by") or "")
    if not (is_admin or owner == user_id):
        raise PermissionError("resource_access_denied")
    stored = loads_json(row.get("compiled_dsl_json"), {}) or {}
    if not is_workflow_v2_definition(stored):
        raise ValueError("workflow_format_unsupported")
    normalized = normalize_workflow_v2_definition(stored)
    from app.services.user_table_review import PROFILE, qualified_definition
    from app.services.skill_run_service import table_preparation_config

    preparation = table_preparation_config(conn, row, table_profile=PROFILE) if qualified_definition(stored) else None
    return {
        "skill_id": skill_id,
        "version_id": version_id,
        "is_published": bool(row.get("is_published")),
        "workflow_definition": normalized,
        **({'table_preparation': preparation} if preparation is not None else {}),
        **({'batch_plan': ((loads_json(row.get('authoring_meta_json'), {}) or {}).get('form_source') or {})['batch_form']['batch_plan'],
            'batch_form_draft_id': ((loads_json(row.get('authoring_meta_json'), {}) or {}).get('form_source') or {}).get('form_draft_id')}
            if ((loads_json(row.get('authoring_meta_json'), {}) or {}).get('form_source') or {}).get('batch_form') else {}),
        "validation_result": row.get("validation_result"),
        "validation_messages": loads_json(row.get("validation_messages_json"), []) or [],
        **workflow_v2_hashes(normalized),
    }


# -- publish readiness -----------------------------------------------------
# The publish view is not allowed to invent a verdict. It asks the real gate.

#: Stable prefix the publish gate raises with.
_PUBLISH_PREFIX = "cannot publish: "


def _stable_publish_code(message: str) -> str:
    """Reduce the gate's message to its leading stable code.

    The gate raises ``ValueError('cannot publish: <code> — <detail>')``. Only
    the code crosses this boundary; the detail may embed node ids or resource
    identifiers and is never projected to a normal user.
    """

    text = str(message or "").strip()
    if text.startswith(_PUBLISH_PREFIX):
        text = text[len(_PUBLISH_PREFIX):]
    head = text.split("—", 1)[0].split(":", 1)[0].strip()
    return head or "workflow_v2_publish_blocked"


def build_workflow_v2_publish_readiness(
    conn: Any,
    *,
    skill_id: str,
    version_id: str,
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    """Whether this exact unpublished Version could be published right now.

    Runs the same two steps the publish transaction runs, in the same order,
    and reports them:

    1. re-normalize + re-validate + re-resolve dependencies for the stored
       definition (``ensure_bindings=False`` — a read must not create a
       Skill-level knowledge binding);
    2. ask ``assert_workflow_v2_publish_proof`` whether a matching successful
       full-flow ``studio_eval`` run exists.

    Nothing is written and no proof is cached, so the answer cannot go stale.
    """

    from app.services.general_workflow_v2_service import (
        assert_workflow_v2_publish_proof,
        match_workflow_v2_proof_runs,
        compile_workflow_v2_for_version,
        is_workflow_v2_definition,
        require_workflow_v2_enabled,
    )

    require_workflow_v2_enabled()
    row = fetch_one(
        conn,
        """
        SELECT sv.skill_version_id, sv.skill_id, sv.version_label, sv.is_published, sv.runtime_mode,
               sv.compiled_dsl_json, sv.authoring_meta_json, s.owner_user_id, s.updated_by, s.skill_name
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_id = %s AND sv.skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not row:
        return {
            "schema_version": PUBLISH_READINESS_SCHEMA_VERSION,
            "publishable": False,
            "blocking": [{"code": "version_not_found"}],
        }
    owner = str(row.get("owner_user_id") or row.get("updated_by") or "")
    if not (is_admin or owner == user_id):
        return {
            "schema_version": PUBLISH_READINESS_SCHEMA_VERSION,
            "publishable": False,
            "blocking": [{"code": "resource_access_denied"}],
        }

    stored = loads_json(row.get("compiled_dsl_json"), {}) or {}
    if not is_workflow_v2_definition(stored):
        return {
            "schema_version": PUBLISH_READINESS_SCHEMA_VERSION,
            "publishable": False,
            "blocking": [{"code": "workflow_format_unsupported"}],
        }

    from app.services import managed_workflow
    if managed_workflow.definition(row) is not None:
        from app.services.authoring_workspace_identity import review_readiness, version_root

        readiness = review_readiness(conn, row) or {}
        proof_run_id = readiness.get('run_id')
        blocking = []
        valid = tested = False
        try:
            origin = version_root(conn, row)
            if not origin:
                raise ValueError('workspace_source_changed')
            managed_workflow.validate_frozen(conn, row, user_id=origin['owner_user_id'])
            valid = True
            if not readiness.get('ready'):
                raise ValueError('workspace_review_target_changed')
            assert_workflow_v2_publish_proof(conn, skill_id=skill_id, version_id=version_id,
                workflow_definition=stored, owner_user_id=origin['owner_user_id'], workspace_review_run_id=proof_run_id)
            tested = True
        except ValueError as exc:
            blocking.append({'code': _stable_publish_code(str(exc))})
        return dict(schema_version=PUBLISH_READINESS_SCHEMA_VERSION, skill_id=skill_id, version_id=version_id,
            version_label=str(row.get('version_label') or ''), is_published=bool(row['is_published']),
            definition_valid=valid, tested=tested, publishable=tested and is_admin and not row['is_published'],
            dependencies=_project_dependencies(stored.get('frozen_dependencies') or {}), blocking=blocking,
            **_cards_publish_display(conn, row, stored, proof_run_id))

    blocking: list[dict[str, Any]] = []
    from app.services.batch_check_service import fixed_batch_child
    admin_required = False
    if fixed_batch_child(conn, stored) is not None and not is_admin:
        from app.services.fixed_batch_authoring import assert_record_version_author
        try:
            assert_record_version_author(conn, skill_id=skill_id, version_id=version_id, user_id=user_id)
        except ValueError as exc:
            admin_required = True
            blocking.append({'code': str(exc)})
    dependencies: dict[str, Any] = {}
    frozen: dict[str, Any] = {}
    try:
        status, issues, normalized = compile_workflow_v2_for_version(
            conn,
            parent_skill={"skill_id": skill_id, "owner_user_id": owner},
            workflow_definition=stored,
            user_id=owner or user_id,
            is_admin=is_admin,
            freeze_dependencies=True,
            ensure_bindings=False,
        )
    except Exception as exc:  # noqa: BLE001 - reported as a stable blocking code
        status, issues, normalized = "error", [], {}
        blocking.append({"code": _stable_publish_code(str(exc))})
    if status == "error":
        for issue in issues[:20]:
            blocking.append(
                {
                    "code": str(issue.get("code") or "workflow_definition_invalid"),
                    "node_id": issue.get("node_id"),
                    "field": issue.get("field"),
                }
            )
    else:
        frozen = normalized.get("frozen_dependencies") if isinstance(normalized, dict) else {}
        frozen = frozen if isinstance(frozen, dict) else {}
        dependencies = _project_dependencies(frozen)

    proof_ok = False
    proof_run_id = None
    if status != "error":
        try:
            assert_workflow_v2_publish_proof(
                conn,
                skill_id=skill_id,
                version_id=version_id,
                workflow_definition=normalized,
                owner_user_id=owner,
            )
            proof_ok = True
            if (loads_json(row.get('authoring_meta_json'), {}) or {}).get('workflow_cards'):
                proof_run_id = next(iter(match_workflow_v2_proof_runs(conn, skill_id=skill_id, version_id=version_id,
                    workflow_definition=normalized, owner_user_id=owner).get('matched_runs') or []), None)
        except ValueError as exc:
            blocking.append({"code": _stable_publish_code(str(exc))})

    return {
        "schema_version": PUBLISH_READINESS_SCHEMA_VERSION,
        "skill_id": skill_id,
        "version_id": version_id,
        "version_label": str(row.get("version_label") or ""),
        "is_published": bool(row.get("is_published")),
        "definition_valid": status != "error",
        "tested": proof_ok,
        "publishable": bool(status != "error" and proof_ok and not row.get("is_published") and not admin_required),
        "dependencies": dependencies,
        "blocking": blocking[:20],
        **_cards_publish_display(conn, row, normalized if status != 'error' else stored, proof_run_id),
    }


# -- explicit V1 → V2 upgrade ----------------------------------------------


def upgrade_workflow_v1_version_to_v2(
    conn: Any,
    *,
    skill_id: str,
    source_version_id: str,
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    """Create a new unpublished V2 Version from an exact V1 Version.

    Reuses ``create_skill_version`` — the one owner of the Skill Version
    lifecycle — so the new draft is validated by the real V2 compiler and lands
    exactly like a hand-built one. The source Version is only *read*: it keeps
    its definition, its published flag and its own history.
    """

    from app.services.general_workflow_v1_to_v2_upgrade import (
        upgrade_general_workflow_v1_to_v2,
    )
    from app.services.general_workflow_v2_service import require_workflow_v2_enabled
    from app.services.skill_service import create_skill_version

    require_workflow_v2_enabled()
    row = fetch_one(
        conn,
        """
        SELECT sv.skill_version_id, sv.version_label, sv.clinical_intent,
               sv.compiled_dsl_json, sv.is_published,
               s.owner_user_id, s.updated_by
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_id = %s AND sv.skill_version_id = %s
        """,
        (skill_id, source_version_id),
    )
    if not row:
        raise LookupError("version_not_found")
    owner = str(row.get("owner_user_id") or row.get("updated_by") or "")
    if not (is_admin or owner == user_id):
        raise PermissionError("resource_access_denied")

    stored = loads_json(row.get("compiled_dsl_json"), {}) or {}
    upgraded = upgrade_general_workflow_v1_to_v2(stored)

    new_version_id = create_skill_version(
        conn,
        skill_id,
        {
            "clinical_intent": str(row.get("clinical_intent") or ""),
            "runtime_mode": "workflow",
            # The Version owner's contract for a workflow version is
            # ``workflow_definition``; it compiles that into ``compiled_dsl``
            # itself. Passing ``compiled_dsl`` here bypassed nothing — it simply
            # failed the owner's own required-field check.
            "workflow_definition": upgraded,
        },
        caller_is_admin=is_admin,
        caller_user_id=user_id,
    )
    conn.commit()
    return {
        "skill_id": skill_id,
        "source_version_id": source_version_id,
        "version_id": new_version_id,
        # Stated explicitly so the caller cannot mistake this for a publishable
        # object: it has no test proof and it is not published.
        "is_published": False,
        "has_test_proof": False,
    }


# -- studio test runs ------------------------------------------------------
# The workbench owns no run state of its own. Which run is current, what it did
# and whether it can be continued are all read back from here, so a refresh, a
# route change or a reopened editor recovers the same run.

MAX_TEST_RUN_HISTORY = 20
TEST_RUN_HISTORY_SCHEMA_VERSION = 1
RESUME_PLAN_SCHEMA_VERSION = 1


def _run_scope(snapshot: Any) -> dict[str, Any]:
    payload = loads_json(snapshot, {}) or {}
    proof = payload.get("workflow_v2_proof") if isinstance(payload, dict) else None
    proof = proof if isinstance(proof, dict) else {}
    return {
        "test_scope": str(proof.get("test_scope") or "") or None,
        "target_node_id": proof.get("target_node_id"),
        "external_write_test_mode": proof.get("requested_external_write_test_mode"),
        "execution_definition_hash": proof.get("execution_definition_hash"),
        "dependency_manifest_hash": proof.get("dependency_manifest_hash"),
        "input_schema_hash": proof.get("input_schema_hash"),
    }


def list_workflow_v2_test_runs(
    conn: Any,
    *,
    skill_id: str,
    version_id: str,
    user_id: str,
    is_admin: bool,
    limit: int = MAX_TEST_RUN_HISTORY,
    archived: bool = False,
) -> dict[str, Any]:
    """Owner-scoped Studio test history for one exact Version.

    This is what makes 「离页后恢复」 real: the run id lives in ``general_runs``,
    not in a component's state, so reopening the workbench — or opening it in a
    new tab — finds the same run. ``current`` is the newest still-running one,
    which is what the workbench resubscribes to.
    """

    from app.services.skill_run_router_service import studio_history_rows
    rows = studio_history_rows(conn, skill_id=skill_id, version_id=version_id,
                               user_id=user_id, role='admin' if is_admin else 'member', archived=archived)
    limit = max(1, min(int(limit or MAX_TEST_RUN_HISTORY), MAX_TEST_RUN_HISTORY))
    items: list[dict[str, Any]] = []
    for row in rows[:limit]:
        scope = _run_scope(row.get("skill_version_snapshot_json"))
        items.append(
            {
                "run_id": str(row.get("run_id") or ""),
                "status": str(row.get("status") or ""),
                "started_at": row.get("started_at") or row.get("created_at"),
                "ended_at": row.get("ended_at"),
                "duration_ms": row.get("duration_ms"),
                "test_scope": scope["test_scope"],
                "target_node_id": scope["target_node_id"],
                "external_write_test_mode": scope["external_write_test_mode"],
                "archived_at": row.get("archived_at"),
                "can_archive": bool(row.get("can_archive")),
            }
        )
    current = next((item for item in items if item["status"] == "running"), None)
    return {
        "schema_version": TEST_RUN_HISTORY_SCHEMA_VERSION,
        "skill_id": skill_id,
        "version_id": version_id,
        "items": items,
        "current_run_id": (current or {}).get("run_id"),
        "latest_run_id": items[0]["run_id"] if items else None,
    }


def read_workflow_v2_run_events(
    conn: Any,
    *,
    run_id: str,
    user_id: str,
    is_admin: bool,
    after_seq: int = 0,
) -> dict[str, Any]:
    """Incremental node events for one owner-scoped Studio run.

    The workbench polls this with the last ``seq`` it saw instead of
    re-downloading the whole trace, which is the frozen plan's read contract
    (§9.5: "事件接口首次读取和增量读取均使用 ``after_seq``").
    """

    from app.services.general_run_event_service import list_general_run_events

    row = fetch_one(
        conn,
        """
        SELECT run_id, user_id, status, run_purpose, duration_ms, ended_at, inputs_json, input_files_json,
               skill_id, skill_version_id, options_json, skill_version_snapshot_json
          FROM general_runs
         WHERE run_id = %s
        """,
        (run_id,),
    )
    from app.services.skill_run_router_service import studio_run_read_error
    if studio_run_read_error(conn, row, user_id=user_id, role='admin' if is_admin else 'member'):
        raise LookupError("run_not_found")
    from app.services import workspace_material_binding as materials
    binding = (loads_json(row.get('options_json'), {}) or {}).get(materials.KEY) or {}
    workspace_events = bool(binding.get('workflow_hashes'))
    live = None
    if workspace_events:
        try:
            saved = materials.saved_row(conn, run_id)
            live = materials.read_binding(conn, saved, user_id=user_id) if saved else None
        except (ValueError, KeyError, OSError, TypeError) as exc:
            raise LookupError('run_not_found') from exc
        if not live:
            raise LookupError('run_not_found')
    business_fields = {'node_id', 'node_type', 'iteration_index', 'status', 'active_ports',
                       'started_at', 'ended_at', 'duration_ms', 'child_run_id'}
    def event_payload(event):
        payload = event.get('payload') or {}
        if workspace_events:
            project = getattr(live[0], 'project_workflow_event', None)
            return project(event, live[3]) if project else {}
        return payload if is_admin else {key: value for key, value in payload.items() if key in business_fields}

    events = [
        {
            "seq": int(event.get("seq") or 0),
            "event_type": event.get("event_type"),
            "status": event.get("status"),
            "payload": event_payload(event),
        }
        for event in list_general_run_events(conn, run_id, after_seq=int(after_seq or 0))
    ]
    return {
        "run_id": run_id,
        "status": str(row.get("status") or ""),
        "duration_ms": row.get("duration_ms"),
        "ended_at": row.get("ended_at"),
        "events": events,
        "last_seq": events[-1]["seq"] if events else int(after_seq or 0),
    }


def build_workflow_v2_resume_plan(
    conn: Any,
    *,
    skill_id: str,
    version_id: str,
    run_id: str,
    node_id: str,
    user_id: str,
    is_admin: bool,
    include_seeds: bool = False,
) -> dict[str, Any]:
    """Whether 「修复后从这里继续」 is safe for this failed step, and why not.

    ``include_seeds`` is deliberately off for every reader that answers a
    browser: the executable reused values are a *runtime* input, and handing
    them out would make a continuation only as trustworthy as the round trip.
    The Studio route therefore gets ``reused_node_ids`` — enough to say which
    steps will be reused — while the runtime calls the very same resolver with
    ``include_seeds=True`` just before it builds the new Run.

    The rule is the frozen one (plan §4.4): continuing always creates a *new*
    Run — the failed one is never touched — and it is only offered when

    * the current draft still hashes to what the failed run executed, so the
      reused values really belong to this definition;
    * every step in the reused interval finished successfully in that run and
      kept a reusable value in the persisted trace;
    * the reused interval contains no external write, because reusing an
      interval says nothing about what the external system now holds.

    A refusal is a named code, never a silently disabled button.
    """

    from app.services.general_workflow_v2_service import (
        is_workflow_v2_definition,
        normalize_workflow_v2_definition,
        require_workflow_v2_enabled,
        workflow_v2_hashes,
    )
    from app.services.general_workflow_v2_registry import SIDE_EFFECT_WRITE, resolve_side_effect

    require_workflow_v2_enabled()

    def blocked(code: str) -> dict[str, Any]:
        return {
            "schema_version": RESUME_PLAN_SCHEMA_VERSION,
            "run_id": run_id,
            "node_id": node_id,
            "can_resume": False,
            "blocking_code": code,
            "reused_node_ids": [],
        }

    version_row = fetch_one(
        conn,
        """
        SELECT sv.compiled_dsl_json, sv.authoring_meta_json, sv.runtime_mode, s.owner_user_id, s.updated_by
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_id = %s AND sv.skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not version_row:
        raise LookupError("version_not_found")
    owner = str(version_row.get("owner_user_id") or version_row.get("updated_by") or "")
    if not (is_admin or owner == user_id):
        raise PermissionError("resource_access_denied")

    from app.services.managed_workflow import definition as managed_definition
    if managed_definition(version_row) is not None:
        return blocked('workspace_workflow_trial_in_workspace')

    stored = loads_json(version_row.get("compiled_dsl_json"), {}) or {}
    if not is_workflow_v2_definition(stored):
        raise ValueError("workflow_format_unsupported")
    definition = normalize_workflow_v2_definition(stored)

    run_row = fetch_one(
        conn,
        """
        SELECT run_id, user_id, status, run_purpose, workflow_trace_json, process_cleared_at,
               skill_version_snapshot_json
          FROM general_runs
         WHERE run_id = %s AND skill_id = %s AND skill_version_id = %s
        """,
        (run_id, skill_id, version_id),
    )
    if (
        not run_row
        or str(run_row.get("run_purpose") or "") != "studio_eval"
        or (not is_admin and str(run_row.get("user_id") or "") != user_id)
    ):
        raise LookupError("run_not_found")

    if run_row.get('process_cleared_at'):
        return blocked('workflow_resume_process_expired')

    node_map = {
        str(node.get("id") or ""): node
        for node in (definition.get("nodes") or [])
        if isinstance(node, dict) and node.get("id")
    }
    if node_id not in node_map:
        return blocked("workflow_resume_step_missing")

    scope = _run_scope(run_row.get("skill_version_snapshot_json"))
    current = workflow_v2_hashes(definition)
    if any(
        scope.get(key) != current.get(key)
        for key in ("execution_definition_hash", "dependency_manifest_hash", "input_schema_hash")
    ):
        return blocked("workflow_resume_definition_changed")

    # Reused interval: everything the failed step depends on.
    incoming: dict[str, list[str]] = {node_id_: [] for node_id_ in node_map}
    for edge in definition.get("edges") or []:
        if not isinstance(edge, dict):
            continue
        source = str(edge.get("source") or "")
        target = str(edge.get("target") or "")
        if source in node_map and target in node_map:
            incoming[target].append(source)
    reused: set[str] = set()
    stack = list(incoming.get(node_id, []))
    while stack:
        current_id = stack.pop()
        if current_id in reused:
            continue
        reused.add(current_id)
        stack.extend(incoming.get(current_id, []))

    trace = loads_json(run_row.get("workflow_trace_json"), {}) or {}
    entries = trace.get("nodes") if isinstance(trace, dict) else None
    by_node = {
        str(entry.get("node_id") or ""): entry
        for entry in (entries or [])
        if isinstance(entry, dict) and entry.get("iteration_index") is None
    }

    manifest = definition.get("frozen_dependencies")
    manifest = manifest if isinstance(manifest, dict) else {}
    for reused_id in sorted(reused):
        node = node_map[reused_id]
        entry = by_node.get(reused_id)
        if entry is None or str(entry.get("status") or "") != "success":
            # A branch that was not taken is fine — it produced no value the
            # failed step depends on — but a step that never finished is not.
            if entry is not None and str(entry.get("status") or "") == "skipped":
                continue
            return blocked("workflow_resume_upstream_missing")
        if not isinstance(entry.get("resume_outputs"), dict):
            return blocked("workflow_resume_value_unavailable")
        effect = resolve_side_effect(node)
        if str(node.get("type") or "") == "skill":
            skill_entry = (manifest.get("skills") or {}).get(reused_id)
            if isinstance(skill_entry, dict) and skill_entry.get("external_write_capable"):
                effect = SIDE_EFFECT_WRITE
        if effect == SIDE_EFFECT_WRITE:
            return blocked("workflow_resume_write_in_interval")

    seeded = {
        reused_id: {
            "outputs": by_node[reused_id]["resume_outputs"],
            "active_ports": by_node[reused_id].get("active_ports") or ["default"],
            "source": "resume",
        }
        for reused_id in sorted(reused)
        if reused_id in by_node and isinstance(by_node[reused_id].get("resume_outputs"), dict)
    }
    plan: dict[str, Any] = {
        "schema_version": RESUME_PLAN_SCHEMA_VERSION,
        "run_id": run_id,
        "node_id": node_id,
        "can_resume": True,
        "blocking_code": None,
        "reused_node_ids": sorted(seeded),
    }
    if include_seeds:
        # Runtime-only. The browser asks to continue by naming the failed run;
        # it never carries the values themselves.
        plan["seeded_outputs"] = seeded
    return plan


# -- publish result --------------------------------------------------------
# The success page is a receipt. Everything on it has to come from a persisted
# fact, so reopening the version later shows the same thing.


def build_workflow_v2_publish_result(
    conn: Any,
    *,
    skill_id: str,
    version_id: str,
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    """What is provably true about *this* publish, from persisted rows only.

    Every field has one named owner:

    * ``published_at`` / ``published_by`` — the ``publish_attempt_audit`` row the
      publish gate wrote inside the publish transaction. A rolled-back publish
      takes its audit row with it, so an ``allowed`` row for this exact version
      is proof the publish committed. ``skill_versions.created_at`` (version
      creation) and ``skills.owner_user_id`` (ownership) are *not* substitutes
      and are never used here.
    * ``test_record`` / ``external_write_test_mode`` — the successful full-graph
      ``studio_eval`` run the publish gate matched, found with the gate's own
      matcher rather than a second lookup.
    * ``dependencies`` — the ``frozen_dependencies`` written onto the published
      Version at publish time.
    * ``release_note`` — the column publish wrote.

    Anything that cannot be proven comes back ``None`` and the UI says so
    instead of asserting that everything is fine.
    """

    from app.services.general_workflow_v2_service import (
        is_workflow_v2_definition,
        match_workflow_v2_proof_runs,
        normalize_workflow_v2_definition,
        require_workflow_v2_enabled,
        workflow_v2_write_node_ids,
    )

    require_workflow_v2_enabled()
    row = fetch_one(
        conn,
        """
        SELECT sv.skill_version_id, sv.version_label, sv.is_published, sv.release_note, sv.runtime_mode,
               sv.compiled_dsl_json, sv.authoring_meta_json, s.owner_user_id, s.updated_by, s.skill_name
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_id = %s AND sv.skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not row:
        raise LookupError("version_not_found")
    owner = str(row.get("owner_user_id") or row.get("updated_by") or "")
    if not (is_admin or owner == user_id):
        raise PermissionError("resource_access_denied")

    stored = loads_json(row.get("compiled_dsl_json"), {}) or {}
    if not is_workflow_v2_definition(stored):
        raise ValueError("workflow_format_unsupported")
    definition = normalize_workflow_v2_definition(stored)
    frozen = definition.get("frozen_dependencies")
    frozen = frozen if isinstance(frozen, dict) else {}

    audit = fetch_one(
        conn,
        """
        SELECT ts, attempted_by
          FROM publish_attempt_audit
         WHERE skill_id = %s AND skill_version_id = %s AND decision = 'allowed'
         ORDER BY ts DESC
         LIMIT 1
        """,
        (skill_id, version_id),
    )
    published_at = None
    published_by_user_id = None
    published_by = None
    if audit:
        raw_ts = audit.get("ts")
        published_at = raw_ts.isoformat() if hasattr(raw_ts, "isoformat") else (str(raw_ts) or None)
        published_by_user_id = str(audit.get("attempted_by") or "") or None
        if published_by_user_id:
            actor = fetch_one(
                conn,
                "SELECT display_name, username FROM users WHERE user_id = %s",
                (published_by_user_id,),
            )
            published_by = (
                str((actor or {}).get("display_name") or (actor or {}).get("username") or "")
                or None
            )

    test_record: dict[str, Any] | None = None
    from app.services import managed_workflow, skill_reference_scope_service as references
    details = []
    if managed_workflow.definition(row) is not None:
        approval = references.meta(row).get('workspace_review_approval') or {}
        if approval.get('version_id') == version_id and approval.get('run_id'):
            details = [dict(run_id=approval['run_id'], ended_at=approval['trial_ended_at'])]
            published_at = approval['approved_at']
            published_by_user_id = approval['approver_user_id']
    else:
        try:
            matched = match_workflow_v2_proof_runs(conn, skill_id=skill_id, version_id=version_id,
                workflow_definition=definition, owner_user_id=owner)
            details = matched.get('matched_details') or []
        except Exception:  # noqa: BLE001 - a receipt must not fail on a probe
            details = []
    if details:
        # Several runs can jointly cover mutually exclusive write branches; the
        # newest is the one named, and "real" wins over "sample" because a real
        # send is the stronger statement about what happened.
        modes = {
            str(item.get("external_write_test_mode") or "")
            for item in details
            if item.get("external_write_test_mode")
        }
        test_record = {
            "run_id": str(details[0].get("run_id") or ""),
            "ended_at": details[0].get("ended_at"),
            "run_count": len(details),
            "external_write_test_mode": (
                "real" if "real" in modes else ("sample" if "sample" in modes else None)
            ),
        }

    return {
        "schema_version": PUBLISH_RESULT_SCHEMA_VERSION,
        "skill_id": skill_id,
        "version_id": version_id,
        "version_label": str(row.get("version_label") or ""),
        "workflow_name": str(row.get("skill_name") or ""),
        "is_published": bool(row.get("is_published")),
        "published_at": published_at,
        "published_by": published_by,
        "published_by_user_id": published_by_user_id,
        "release_note": (str(row.get("release_note") or "") or None),
        "test_record": test_record,
        "dependencies": _project_dependencies(frozen) if frozen else None,
        "dependencies_frozen": bool(frozen),
        "has_external_writes": bool(workflow_v2_write_node_ids(definition)),
        **_cards_publish_display(conn, row, definition, (test_record or {}).get("run_id")),
    }


def _cards_publish_display(conn, row, definition, proof_run_id):
    from app.services.workflow_cards_service import workflow_cards_display_snapshot
    display = workflow_cards_display_snapshot(dict(row, compiled_dsl=definition), conn=conn)
    if not display:
        return {}
    warnings = []
    if proof_run_id:
        run = fetch_one(conn, "SELECT warnings_json FROM general_runs WHERE run_id=%s", (proof_run_id,)) or {}
        warnings = loads_json(run.get('warnings_json'), []) or []
    return dict(workflow_cards_display_snapshot=display, test_run_id=proof_run_id,
                warnings=[w for w in warnings if isinstance(w, str)][:50])


def _project_dependencies(frozen: dict[str, Any]) -> dict[str, Any]:
    """Counts only. "本版本使用的资源" is a reassurance, not an inventory."""

    knowledge = frozen.get("knowledge_scopes")
    knowledge = knowledge if isinstance(knowledge, dict) else {}
    document_ids: set[str] = set()
    for entry in knowledge.values():
        if not isinstance(entry, dict):
            continue
        for doc_id in entry.get("resolved_doc_ids") or []:
            document_ids.add(str(doc_id))

    skills = frozen.get("skills")
    skills = skills if isinstance(skills, dict) else {}
    external = frozen.get("external_operations")
    external = external if isinstance(external, dict) else {}
    connection_ids = {
        str((entry or {}).get("connection_id") or "")
        for entry in external.values()
        if isinstance(entry, dict) and entry.get("connection_id")
    }
    model_routes = frozen.get("model_routes")
    model_routes = model_routes if isinstance(model_routes, dict) else {}

    return {
        "knowledge_document_count": len(document_ids),
        "capability_count": len(skills),
        "capability_versions_locked": bool(skills),
        "external_connection_count": len(connection_ids),
        "external_operation_count": len(external),
        "model_route_count": len(model_routes),
    }
