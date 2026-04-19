"""Phase 4: persist chart_qc authoring bundle for skill 482b7035 (病历质控new).

Creates a new skill_version carrying forward the previously published version's
content, and lets create_skill_version.fill_missing populate section_schema_json
/ facts_contract_json / report_template_json / authoring_meta_json from the
chart_qc preset triple. Then publishes the new version so the runtime no longer
depends on the resolve_skill_authoring_bundle fill_missing fallback path.

Run from backend working dir with .venv active:
    python -m scripts.phase4_persist_chart_qc_authoring
"""

from __future__ import annotations

from app.core.database import fetch_one, get_conn, loads_json
from app.services.skill_service import create_skill_version, publish_version


SKILL_ID = "482b7035-5378-4600-af97-27fb12f5aba6"
RELEASE_NOTE = "Phase 4: persist chart_qc authoring snapshot (section_schema/facts_contract/report_template/authoring_meta)"


def _load_current_published(conn) -> dict:
    row = fetch_one(
        conn,
        """
        SELECT skill_version_id, clinical_intent, logic_notes, contraindication_notes,
               input_schema_json, output_schema_json, skill_config_json,
               rule_templates_json, risk_mapping_rules_json,
               runtime_mode, execution_protocol, agent_policy_json,
               runtime_adapter, runtime_bundle_json, launch_contract_json,
               entry_shell_policy, output_object_types_json, package_id
        FROM skill_versions
        WHERE skill_id = %s AND is_published = 1
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (SKILL_ID,),
    )
    if not row:
        raise RuntimeError(f"no published version found for skill {SKILL_ID}")
    return dict(row)


def _published_version_already_persisted(conn, version_id: str) -> bool:
    row = fetch_one(
        conn,
        """
        SELECT (section_schema_json IS NOT NULL) AS has_section,
               (facts_contract_json IS NOT NULL) AS has_facts,
               (report_template_json IS NOT NULL) AS has_report,
               (authoring_meta_json IS NOT NULL) AS has_meta,
               authoring_meta_json
        FROM skill_versions
        WHERE skill_id = %s AND skill_version_id = %s
        """,
        (SKILL_ID, version_id),
    )
    if not row:
        return False
    if not all(row.get(key) for key in ("has_section", "has_facts", "has_report", "has_meta")):
        return False
    meta = loads_json(row.get("authoring_meta_json"), {}) or {}
    preset_refs = meta.get("preset_refs") or {}
    required = {
        "section_schema_id": "inpatient_cn_base_v1",
        "facts_contract_id": "chart_qc_inpatient_v1",
        "report_template_id": "chart_qc_inpatient_v1",
    }
    return all(preset_refs.get(key) == expected for key, expected in required.items())


def _build_carry_forward_payload(prev: dict) -> dict:
    payload: dict = {
        "clinical_intent": prev.get("clinical_intent"),
        "logic_notes": prev.get("logic_notes"),
        "contraindication_notes": prev.get("contraindication_notes"),
        "input_schema": loads_json(prev.get("input_schema_json"), {}) or {},
        "output_schema": loads_json(prev.get("output_schema_json"), {}) or {},
        "skill_config": loads_json(prev.get("skill_config_json"), {}) or {},
        "rule_templates": loads_json(prev.get("rule_templates_json"), []) or [],
        "risk_mapping_rules": loads_json(prev.get("risk_mapping_rules_json"), []) or [],
        "runtime_mode": prev.get("runtime_mode") or "default",
        "execution_protocol": prev.get("execution_protocol") or "code_block_v1",
        "entry_shell_policy": prev.get("entry_shell_policy"),
    }
    agent_policy = loads_json(prev.get("agent_policy_json"), None)
    if isinstance(agent_policy, dict):
        payload["agent_policy"] = agent_policy
    runtime_adapter = prev.get("runtime_adapter")
    if runtime_adapter:
        payload["runtime_adapter"] = runtime_adapter
    runtime_bundle = loads_json(prev.get("runtime_bundle_json"), None)
    if isinstance(runtime_bundle, dict):
        payload["runtime_bundle"] = runtime_bundle
    launch_contract = loads_json(prev.get("launch_contract_json"), None)
    if isinstance(launch_contract, dict):
        payload["launch_contract"] = launch_contract
    output_object_types = loads_json(prev.get("output_object_types_json"), None)
    if output_object_types is not None:
        payload["output_object_types"] = output_object_types
    if prev.get("package_id"):
        payload["package_id"] = prev.get("package_id")
    return payload


def _verify(conn, version_id: str) -> None:
    row = fetch_one(
        conn,
        """
        SELECT is_published,
               (section_schema_json IS NOT NULL) AS has_section,
               (facts_contract_json IS NOT NULL) AS has_facts,
               (report_template_json IS NOT NULL) AS has_report,
               (authoring_meta_json IS NOT NULL) AS has_meta,
               authoring_meta_json
        FROM skill_versions
        WHERE skill_id = %s AND skill_version_id = %s
        """,
        (SKILL_ID, version_id),
    )
    if not row:
        raise RuntimeError("new version row missing after publish")
    if int(row.get("is_published") or 0) != 1:
        raise RuntimeError("new version not marked published")
    for key in ("has_section", "has_facts", "has_report", "has_meta"):
        if not row.get(key):
            raise RuntimeError(f"{key} still NULL on new version")
    meta = loads_json(row.get("authoring_meta_json"), {}) or {}
    preset_refs = meta.get("preset_refs") or {}
    required = {"section_schema_id", "facts_contract_id", "report_template_id"}
    missing = [k for k in required if not preset_refs.get(k)]
    if missing:
        raise RuntimeError(f"authoring_meta.preset_refs missing keys: {missing}")
    print(f"[ok] new_version_id={version_id}")
    print(f"     preset_refs={preset_refs}")
    print(f"     resolved_sources={meta.get('resolved_sources')}")
    print(f"     compat_mode={meta.get('compat_mode')}")


def main() -> int:
    with get_conn() as conn:
        prev = _load_current_published(conn)
        print(f"[info] carrying forward from version {prev['skill_version_id']}")
        if _published_version_already_persisted(conn, str(prev["skill_version_id"])):
            print("[ok] published version already carries persisted chart_qc authoring; nothing to do")
            return 0
        payload = _build_carry_forward_payload(prev)
        new_version_id = create_skill_version(conn, SKILL_ID, payload)
        print(f"[info] created draft version {new_version_id}")
        warnings = publish_version(conn, SKILL_ID, new_version_id, RELEASE_NOTE)
        if warnings:
            for warn in warnings:
                print(f"[warn] {warn}")
        _verify(conn, new_version_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
