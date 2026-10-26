from __future__ import annotations

from dataclasses import dataclass
import hashlib
import logging
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_all, fetch_one, loads_json
from app.core.storage import resolve_legacy_stored_path
from app.services.kb_service import list_skill_bindings
from app.services.skill_package_service import get_skill_package, list_skill_package_files


RESOURCE_SCHEMA_VERSION = "skill-resources/v1"
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SkillResourcesError(ValueError):
    code: str

    def __str__(self) -> str:
        return self.code


def _action(
    state: str,
    *,
    reason_code: str | None = None,
    message: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"state": state}
    if reason_code:
        payload["reason_code"] = reason_code
    if message:
        payload["message"] = message
    return payload


def _group(
    kind: str,
    *,
    state: str,
    items: list[dict[str, Any]],
    actions: dict[str, dict[str, Any]],
    reason_code: str | None = None,
    message: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": kind,
        "state": state,
        "count": len(items),
        "actions": actions,
        "items": items,
    }
    if reason_code:
        payload["reason_code"] = reason_code
    if message:
        payload["message"] = message
    return payload


def _load_skill(conn: Any, skill_id: str) -> dict[str, Any]:
    skill = fetch_one(
        conn,
        """
        SELECT skill_id, skill_name, owner_user_id, updated_by, visibility_scope, department_id
        FROM skills
        WHERE skill_id = %s
        """,
        (skill_id,),
    )
    if not skill:
        raise SkillResourcesError("skill_not_found")
    return skill


def _assert_skill_visible(
    skill: dict[str, Any],
    *,
    viewer_user_id: str,
    role: str,
    is_department_head: bool,
    department: str | None,
) -> None:
    if role == "admin":
        return
    owner = skill.get("owner_user_id") or skill.get("updated_by") or "system"
    if owner == viewer_user_id:
        return
    visibility = str(skill.get("visibility_scope") or "user")
    if visibility in {"shared", "system"}:
        return
    if (
        is_department_head
        and department
        and skill.get("department_id")
        and department == skill.get("department_id")
    ):
        return
    raise SkillResourcesError("skill_not_found")


def _load_best_version(conn: Any, skill_id: str) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """
        SELECT skill_version_id, version_label, is_published, package_id, compiled_dsl_json,
               reasoning_schema_json, launch_contract_json, runtime_adapter, bundle_root_path
        FROM skill_versions
        WHERE skill_id = %s
        ORDER BY is_published DESC, created_at DESC
        LIMIT 1
        """,
        (skill_id,),
    )



def _exact_file_group(conn: Any, skill_id: str, version: dict[str, Any], *,
                      viewer_user_id: str, can_read_content: bool, is_admin: bool) -> dict[str, Any]:
    # Published directories are immutable snapshots. Never substitute today's package.
    from app.services.skill_snapshot_service import get_version_snapshot
    manifest = get_version_snapshot(skill_id, version["skill_version_id"])
    root = str((manifest or {}).get("bundle_root_path") or "")
    entries = (manifest or {}).get("bundle_files", [])
    if not manifest and (version.get("is_published") or version.get("snapshot_digest")):
        return _group("package_file", state="blocked", items=[], actions={},
                      reason_code="snapshot_missing", message="该历史版本没有保存能力文件。")
    if not manifest:
        # An unpublished package retains its existing package ACL.
        package_id = version.get("package_id")
        package = get_skill_package(conn, package_id, owner_user_id=viewer_user_id,
                                    is_admin=is_admin, include_system=True) if package_id else None
        if package_id and not package:
            return _group("package_file", state="blocked", items=[], actions={},
                          reason_code="package_not_visible", message="你没有查看该版本文件的权限。")
        root = str(version.get("bundle_root_path") or (package or {}).get("bundle_root_path") or "")
        entries, _ = _bundle_file_items_from_root(root, resource_prefix="version", include_hash=True)
    asset_meta = (loads_json(version.get('authoring_meta_json'), {}) or {}).get('bundle_assets')
    origins = {}
    if asset_meta is not None:
        from app.services.authoring_bundle_asset_service import verify_result_bundle
        from app.services.skill_snapshot_service import verify_bundle_assets_snapshot
        try:
            if manifest:
                verify_bundle_assets_snapshot(skill_id, version['skill_version_id'], manifest, asset_meta)
            else:
                verify_result_bundle(resolve_legacy_stored_path(root).resolve(), asset_meta)
            origins = {f['path']: f for f in asset_meta['result_files']}
        except (ValueError, OSError, KeyError, TypeError):
            return _group('package_file', state='blocked', items=[], actions={},
                          reason_code='bundle_integrity_mismatch', message='该版本文件与保存清单不一致。')
    items = []
    resolved = resolve_legacy_stored_path(root).resolve() if root else None
    text_extensions = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".tsv", ".py", ".js", ".ts", ".html", ".css", ".sh", ".sql"}
    for entry in entries:
        rel = str(entry.get("path") or "")
        if not rel:
            continue
        path = (resolved / rel).resolve() if resolved else None
        safe = bool(path and resolved and path.is_relative_to(resolved) and path.is_file())
        content = None
        if safe and can_read_content and path.suffix.lower() in text_extensions and path.stat().st_size <= 512_000:
            try:
                content = path.read_bytes().decode("utf-8", errors="strict")
                if "\x00" in content:
                    content = None
            except (OSError, UnicodeError):
                pass  # Binary/unknown files remain manifest-only.
        origin = origins.get(rel, {})
        items.append({"resource_id": f"{version['skill_version_id']}:{rel}", "path": rel,
                      "filename": Path(rel).name, "size_bytes": entry.get("size_bytes", entry.get("size", 0)),
                      "sha256": entry.get("sha256"), "content": content,
                      "source": "snapshot_bundle" if manifest else "version_bundle",
                      "source_kind": origin.get("source_kind"),
                      **({"source_file_id": origin['source_file_id']} if can_read_content and origin.get('source_file_id') else {}),
                      "actions": {"preview": _action("ready" if content is not None else "disabled")}})
    return _group("package_file", state="ready" if items else "empty", items=items, actions={},
                  message=None if can_read_content else "仅创建者和管理员可查看文件正文。")

def _bundle_file_items_from_root(
    bundle_root_path: str,
    *,
    resource_prefix: str,
    include_hash: bool = False,
) -> tuple[list[dict[str, Any]], str | None]:
    raw_root = str(bundle_root_path or "").strip()
    if not raw_root:
        return [], "package_missing"
    root = resolve_legacy_stored_path(raw_root)
    if not root.exists() or not root.is_dir():
        return [], "bundle_missing"

    items: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part.startswith(".") or part == "__pycache__" for part in rel_parts):
            continue
        rel_path = Path(*rel_parts).as_posix()
        parent = Path(rel_path).parent.as_posix()
        items.append(
            {
                "resource_id": f"{resource_prefix}:{rel_path}",
                "path": rel_path,
                "filename": path.name,
                "directory": "root" if parent == "." else parent,
                "size_bytes": path.stat().st_size,
                **({"sha256": hashlib.sha256(path.read_bytes()).hexdigest()} if include_hash else {}),
                "extension": path.suffix.lstrip(".").lower(),
                "source": "bundle",
                "actions": {
                    "read": _action("ready"),
                    "preview": _action("ready"),
                    "edit": _action("disabled", reason_code="read_only_resource"),
                },
            }
        )
    return items, None


def _redacted_item(index: int) -> dict[str, Any]:
    return {"resource_id": f"restricted-{index}", "actions": {
        name: _action("disabled", reason_code="permission_denied")
        for name in ("read", "preview")
    }}


def _binding_groups(conn: Any, *, skill_id: str, viewer_user_id: str, role: str,
                    department: str | None, kb_flex_enabled: bool) -> list[dict[str, Any]]:
    from app.core.private_file_sources import exclude_private_source_channels
    from app.services.library_access_service import _build_kb_tier_visibility
    from app.services.object_access_policy import build_object_read_where

    rows = list_skill_bindings(conn, skill_id)
    is_admin = role == "admin"
    doc_sql, doc_params = _build_kb_tier_visibility(
        user_id=viewer_user_id, is_admin=is_admin, department=department, table_alias="d")
    file_sql, file_params = build_object_read_where(
        user_id=viewer_user_id, role=role, department=department, table_alias="f")
    # A Skill binding never grants access to its source. Keep the KB policy
    # and the backing-file gate used by file bindings at this read boundary.
    visible = {str(row["doc_id"]): row for row in fetch_all(conn, f"""
        SELECT d.doc_id, d.is_searchable
        FROM kb_documents d
        LEFT JOIN files f ON f.file_id = d.source_file_id
        WHERE d.doc_id = ANY(%s) AND {doc_sql}
          AND ((d.source_file_id IS NULL AND %s)
               OR (f.file_id IS NOT NULL AND f.lifecycle_status = 'active'
                   AND COALESCE(f.source_channel, '') <> 'sentinel'
                   AND {exclude_private_source_channels('f.source_channel')} AND {file_sql}))
        """, ([row["doc_id"] for row in rows], *doc_params, is_admin, *file_params))} if rows else {}
    bind_action = _action("ready" if is_admin and kb_flex_enabled else "disabled",
                          reason_code=None if is_admin and kb_flex_enabled else
                          "feature_disabled" if not kb_flex_enabled else "permission_denied")
    items: dict[str, list[dict[str, Any]]] = {"kb_document": [], "sample_file": []}
    for index, row in enumerate(rows):
        kind = "sample_file" if row.get("binding_role") == "sample" else "kb_document"
        access = visible.get(str(row.get("doc_id")))
        if access is None:
            items[kind].append(_redacted_item(index))
            continue
        readable = bool(row.get("enabled", True)) and (kind == "sample_file" or
                    bool(access.get("is_searchable")) and row.get("index_status") == "success")
        items[kind].append({
            "resource_id": str(row.get("doc_id") or ""), "binding_id": row.get("binding_id"),
            "file_id": row.get("source_file_id"), "title": row.get("doc_title") or row.get("doc_id"),
            "doc_type": row.get("doc_type"), "version_label": row.get("version_label"),
            "index_status": row.get("index_status"), "binding_role": row.get("binding_role") or "reference",
            "enabled": bool(row.get("enabled", True)),
            "actions": {
                "read": _action("ready" if readable else "blocked", reason_code=None if readable else
                                "binding_disabled" if not row.get("enabled", True) else "index_not_ready"),
                "preview": _action("ready" if row.get("source_file_id") else "blocked",
                                   reason_code=None if row.get("source_file_id") else "source_file_missing"),
                "bind": bind_action,
            },
        })
    return [_group(kind, state="ready" if values else "empty", items=values,
                   actions={"bind": bind_action,
                            "read": _action("ready" if any(v["actions"]["read"]["state"] == "ready" for v in values) else "disabled"),
                            "preview": _action("ready" if any(v.get("file_id") for v in values) else "disabled")},
                   message="各版本共用当前绑定；不代表历史版本的绑定快照。")
            for kind, values in items.items()]


def _visible_file_ids(conn: Any, file_ids: list[str], *, viewer_user_id: str,
                      role: str, department: str | None) -> set[str]:
    from app.core.private_file_sources import exclude_private_source_channels
    from app.services.object_access_policy import build_object_read_where

    file_sql, params = build_object_read_where(
        user_id=viewer_user_id, role=role, department=department, table_alias="f")
    return {row["file_id"] for row in fetch_all(conn, f"""
        SELECT f.file_id FROM files f WHERE f.file_id = ANY(%s)
          AND f.lifecycle_status = 'active'
          AND COALESCE(f.source_channel, '') <> 'sentinel'
          AND {exclude_private_source_channels('f.source_channel')} AND {file_sql}
        """, (file_ids, *params))} if file_ids else set()


def _data_table_group(conn: Any, *, skill_id: str, viewer_user_id: str,
                      role: str, department: str | None) -> dict[str, Any]:
    rows = fetch_all(conn, """SELECT table_id, source_file_id, original_name, sheet_name, row_count
        FROM skill_data_tables WHERE skill_id = %s AND enabled = TRUE ORDER BY created_at ASC""", (skill_id,))
    visible = _visible_file_ids(conn, [row.get("source_file_id") for row in rows],
                               viewer_user_id=viewer_user_id, role=role, department=department)
    items = [{"resource_id": row["table_id"], "title": row.get("original_name"),
              "sheet_name": row.get("sheet_name"), "row_count": row.get("row_count"),
              "file_id": row["source_file_id"], "actions": {"read": _action("ready"), "preview": _action("ready")}}
             if row.get("source_file_id") in visible else _redacted_item(index)
             for index, row in enumerate(rows)]
    return _group("data_table", state="ready" if items else "empty", items=items, actions={},
                  message="各版本共用当前绑定；不代表历史版本的绑定快照。")


def _attached_file_group(conn: Any, *, version: dict[str, Any], viewer_user_id: str,
                         role: str, department: str | None) -> dict[str, Any]:
    meta = loads_json(version.get('authoring_meta_json'), {}) or {}
    rows = (meta.get('form_source') or {}).get('external_assets') or []
    visible = _visible_file_ids(conn, [row.get('file_id') for row in rows],
                               viewer_user_id=viewer_user_id, role=role, department=department)
    items = [{'resource_id': row['file_id'], 'file_id': row['file_id'], 'title': row.get('name'),
              'actions': {'read': _action('ready'), 'preview': _action('ready')}}
             if row.get('file_id') in visible else _redacted_item(index)
             for index, row in enumerate(rows)]
    return _group('attached_file', state='ready' if items else 'empty', items=items, actions={})


def _package_file_group(
    conn: Any,
    *,
    version: dict[str, Any] | None,
    viewer_user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    package_id = str((version or {}).get("package_id") or "").strip()
    if not package_id:
        bundle_items, bundle_error = _bundle_file_items_from_root(
            str((version or {}).get("bundle_root_path") or ""),
            resource_prefix=f"bundle:{(version or {}).get('skill_version_id') or 'version'}",
        )
        if bundle_error == "bundle_missing":
            return _group(
                "package_file",
                state="blocked",
                items=[],
                actions={
                    "read": _action("blocked", reason_code="bundle_missing"),
                    "preview": _action("blocked", reason_code="bundle_missing"),
                    "edit": _action("disabled", reason_code="read_only_resource"),
                },
                reason_code="bundle_missing",
                message="当前发布版本记录了 bundle 路径，但目录不存在。",
            )
        if bundle_items:
            return _group(
                "package_file",
                state="ready",
                items=bundle_items,
                actions={
                    "read": _action("ready"),
                    "preview": _action("ready"),
                    "edit": _action("disabled", reason_code="read_only_resource"),
                },
                message="来自当前发布版本 bundle 的只读资源文件。",
            )
        return _group(
            "package_file",
            state="empty",
            items=[],
            actions={
                "read": _action("ready"),
                "preview": _action("disabled", reason_code="package_missing"),
                "edit": _action("disabled", reason_code="read_only_resource"),
            },
            reason_code="package_missing",
        )

    package = get_skill_package(
        conn,
        package_id,
        owner_user_id=viewer_user_id,
        is_admin=is_admin,
        include_system=True,
    )
    if not package:
        return _group(
            "package_file",
            state="blocked",
            items=[],
            actions={
                "read": _action("blocked", reason_code="package_not_visible"),
                "preview": _action("blocked", reason_code="package_not_visible"),
                "edit": _action("disabled", reason_code="read_only_resource"),
            },
            reason_code="package_not_visible",
        )

    try:
        file_payload = list_skill_package_files(
            conn,
            package_id,
            owner_user_id=viewer_user_id,
            is_admin=is_admin,
            include_system=True,
        )
    except ValueError as exc:
        reason = str(exc)
        bundle_items, bundle_error = _bundle_file_items_from_root(
            str((version or {}).get("bundle_root_path") or ""),
            resource_prefix=f"bundle:{(version or {}).get('skill_version_id') or 'version'}",
        )
        if bundle_items:
            return _group(
                "package_file",
                state="ready",
                items=bundle_items,
                actions={
                    "read": _action("ready"),
                    "preview": _action("ready"),
                    "edit": _action("disabled", reason_code="read_only_resource"),
                },
                message=f"package 文件不可读（{reason}），已回退到当前发布版本 bundle。",
            )
        if reason == "package_bundle_missing" or bundle_error == "bundle_missing":
            return _group(
                "package_file",
                state="blocked",
                items=[],
                actions={
                    "read": _action("blocked", reason_code="bundle_missing"),
                    "preview": _action("blocked", reason_code="bundle_missing"),
                    "edit": _action("disabled", reason_code="read_only_resource"),
                },
                reason_code="bundle_missing",
                message="当前发布版本的 package 或 bundle 目录不存在。",
            )
        return _group(
            "package_file",
            state="blocked",
            items=[],
            actions={
                "read": _action("blocked", reason_code=reason),
                "preview": _action("blocked", reason_code=reason),
                "edit": _action("disabled", reason_code="read_only_resource"),
            },
            reason_code=reason,
        )

    items = [
        {
            "resource_id": f"{package_id}:{item.get('path')}",
            "package_id": package_id,
            "path": item.get("path"),
            "filename": item.get("filename"),
            "directory": item.get("directory"),
            "size_bytes": item.get("size_bytes"),
            "extension": item.get("extension"),
            "actions": {
                "read": _action("ready"),
                "preview": _action("ready"),
                "edit": _action("disabled", reason_code="read_only_resource"),
            },
        }
        for item in file_payload.get("files", [])
    ]
    return _group(
        "package_file",
        state="ready" if items else "empty",
        items=items,
        actions={
            "read": _action("ready"),
            "preview": _action(
                "ready" if items else "disabled",
                reason_code=None if items else "package_empty",
            ),
            "edit": _action("disabled", reason_code="read_only_resource"),
        },
    )


def _extract_rule_ids(value: Any) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            raw = node.get("rule_id")
            rule_id = str(raw or "").strip()
            if rule_id and rule_id not in seen:
                seen.add(rule_id)
                result.append(rule_id)
            for child in node.values():
                visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)

    visit(value)
    return result


def _rule_asset_group(conn: Any, *, version: dict[str, Any] | None) -> dict[str, Any]:
    compiled_dsl = loads_json((version or {}).get("compiled_dsl_json"), {})
    reasoning_schema = loads_json((version or {}).get("reasoning_schema_json"), {})
    rule_ids = _extract_rule_ids(compiled_dsl) or _extract_rule_ids(reasoning_schema)
    if not rule_ids:
        return _group(
            "rule_asset",
            state="empty",
            items=[],
            actions={
                "read": _action("ready"),
                "edit": _action("disabled", reason_code="read_only_resource"),
            },
        )

    rows = fetch_all(
        conn,
        """
        SELECT ra.rule_id, ra.collection_id, ra.rule_code, ra.rule_name, ra.capability_type,
               ra.scope, ra.severity, ra.rule_card_json, ra.status, rc.collection_name
        FROM rule_assets ra
        LEFT JOIN rule_collections rc ON rc.collection_id = ra.collection_id
        WHERE ra.rule_id = ANY(%s)
        ORDER BY rc.collection_name ASC, ra.rule_code ASC, ra.rule_name ASC
        """,
        (rule_ids,),
    )
    found_ids = {str(row.get("rule_id") or "") for row in rows}
    missing_ids = [rule_id for rule_id in rule_ids if rule_id not in found_ids]
    items = [
        {
            "resource_id": row.get("rule_id"),
            "rule_id": row.get("rule_id"),
            "collection_id": row.get("collection_id"),
            "collection_name": row.get("collection_name"),
            "rule_code": row.get("rule_code"),
            "rule_name": row.get("rule_name"),
            "capability_type": row.get("capability_type"),
            "scope": row.get("scope"),
            "severity": row.get("severity"),
            "status": row.get("status"),
            "rule_card_json": loads_json(row.get("rule_card_json"), {}),
            "actions": {
                "read": _action(
                    "ready" if row.get("status") == "published" else "blocked",
                    reason_code=None if row.get("status") == "published" else "rule_not_published",
                ),
                "preview": _action(
                    "ready" if row.get("status") == "published" else "blocked",
                    reason_code=None if row.get("status") == "published" else "rule_not_published",
                ),
                "edit": _action("disabled", reason_code="read_only_resource"),
            },
        }
        for row in rows
    ]
    state = "ready" if items and not missing_ids else ("blocked" if missing_ids else "empty")
    return _group(
        "rule_asset",
        state=state,
        items=items,
        actions={
            "read": _action(
                "ready" if not missing_ids else "blocked",
                reason_code=None if not missing_ids else "rule_asset_missing",
            ),
            "preview": _action(
                "ready" if items and not missing_ids else "blocked",
                reason_code=None if items and not missing_ids else "rule_asset_missing",
            ),
            "edit": _action("disabled", reason_code="read_only_resource"),
        },
        reason_code="rule_asset_missing" if missing_ids else None,
        message=f"missing rule assets: {', '.join(missing_ids)}" if missing_ids else None,
    )


def get_skill_resources(
    conn: Any,
    skill_id: str,
    *,
    viewer_user_id: str,
    role: str,
    is_department_head: bool = False,
    department: str | None = None,
    version_id: str | None = None,
) -> dict[str, Any]:
    skill = _load_skill(conn, skill_id)
    install_only = False
    try:
        _assert_skill_visible(
            skill, viewer_user_id=viewer_user_id, role=role,
            is_department_head=is_department_head, department=department,
        )
    except SkillResourcesError:
        from app.services.skill_access_policy import installed_published_version_id
        installed_id = installed_published_version_id(conn, skill_id, user_id=viewer_user_id) if role == 'member' else None
        if not installed_id or (version_id is not None and version_id != installed_id):
            raise SkillResourcesError("skill_not_found")
        version_id = installed_id
        install_only = True
    version = _load_best_version(conn, skill_id) if version_id is None else fetch_one(
        conn, "SELECT * FROM skill_versions WHERE skill_id = %s AND skill_version_id = %s", (skill_id, version_id))
    if version_id is not None and not version:
        raise SkillResourcesError("skill_version_not_found")
    if install_only and (not version or not version.get("is_published")):
        raise SkillResourcesError("skill_version_not_found")
    settings = get_settings()
    is_admin = role == "admin"
    bindings, samples = _binding_groups(
        conn, skill_id=skill_id, viewer_user_id=viewer_user_id, role=role, department=department,
        kb_flex_enabled=bool(getattr(settings, "feature_kb_flex_binding", False)))
    groups = [
        bindings,
        (_package_file_group(conn, version=version, viewer_user_id=viewer_user_id, is_admin=is_admin)
         if version_id is None else _exact_file_group(conn, skill_id, version,
             viewer_user_id=viewer_user_id, is_admin=is_admin,
             can_read_content=is_admin or (skill.get("updated_by") or skill.get("owner_user_id")) == viewer_user_id)),
        (_group("rule_asset", state="empty", items=[], actions={}, message="仅创建者和管理员可查看规则配置。")
         if install_only else _rule_asset_group(conn, version=version)),
    ]
    if version_id is None:
        # Preserve the prompt editor's existing three-group response.
        bindings['items'].extend(samples['items'])
        bindings['count'] = len(bindings['items'])
        bindings['state'] = 'ready' if bindings['items'] else 'empty'
        for name in ('read', 'preview'):
            bindings['actions'][name] = _action('ready' if any(
                item['actions'][name]['state'] == 'ready' for item in bindings['items']) else 'disabled')
    else:
        groups.extend([samples, _data_table_group(
            conn, skill_id=skill_id, viewer_user_id=viewer_user_id, role=role, department=department),
            _attached_file_group(conn, version=version, viewer_user_id=viewer_user_id, role=role, department=department)])
    logger.info(
        "skill_resources_loaded",
        extra={
            "skill_id": skill_id,
            "viewer_role": role,
            "has_version": bool(version),
            "group_states": {group["kind"]: group["state"] for group in groups},
        },
    )
    return {
        "schema_version": RESOURCE_SCHEMA_VERSION,
        "skill_id": skill_id,
        "version": {
            "skill_version_id": (version or {}).get("skill_version_id"),
            "version_label": (version or {}).get("version_label"),
            "is_published": bool((version or {}).get("is_published", False)) if version else False,
        },
        "groups": groups,
    }
