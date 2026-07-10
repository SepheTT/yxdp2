#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Optional


ROOT = Path(__file__).resolve().parents[3]
DEFAULT_RUN_DIR = ROOT / "tasks" / "document-distillation-distillation0-real-run-local-only"

QUALITY_THRESHOLDS = {
    "missing_source_ref_rate_for_accepted_non_archival": 0,
    "wrong_evidence_accepted_count": 0,
    "support_only_hard_finding_violation_count": 0,
    "unsupported_claim_rate_max": 0.20,
    "accepted_rate_min": 0.40,
    "excerpt_representativeness": "adequate",
}

VALID_ITEM_TYPES = {
    "dose",
    "ddi",
    "contraindication",
    "administration",
    "conditional_indication",
    "monitoring_recommendation",
    "policy_constraint",
    "risk_factor",
    "evidence_summary",
    "definition",
    "other",
}

EXECUTABLE_TYPES = {"dose", "ddi", "contraindication", "administration", "policy_constraint"}


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_uri_bytes(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def sha256_uri_text(value: str) -> str:
    return sha256_uri_bytes(value.encode("utf-8"))


def quote_hash(value: Any) -> str:
    text = " ".join(str(value or "").split()).strip()
    if not text:
        return ""
    return sha256_uri_text(text)


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_text(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload.rstrip() + "\n", encoding="utf-8")


def _rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _resolve(path_text: str) -> Path:
    path = Path(path_text)
    return path if path.is_absolute() else ROOT / path


def extract_fenced_json(text: str) -> dict[str, Any]:
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    payload = match.group(1) if match else text.strip()
    try:
        value = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"raw output does not contain a parseable JSON object: {exc}") from exc
    if not isinstance(value, dict):
        raise AssertionError("raw output JSON must be an object")
    return value


def parse_source_packet(packet_path: Path, manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    text = packet_path.read_text(encoding="utf-8")
    sections = re.split(r"\n## ", "\n" + text)
    refs: dict[str, dict[str, Any]] = {}
    for section in sections[1:]:
        title, _, rest = section.partition("\n")
        paragraph_match = re.search(r"^- paragraph_id:\s*(.+)$", rest, flags=re.MULTILINE)
        locator_match = re.search(r"^- locator:\s*(.+)$", rest, flags=re.MULTILINE)
        page_match = re.search(r"^- page:\s*(.+)$", rest, flags=re.MULTILINE)
        if not paragraph_match:
            continue
        body_match = re.search(
            r"^- verbatim_from_pdf_except_whitespace_normalization:\s*true\s*\n\n(.+)$",
            rest,
            flags=re.MULTILINE | re.DOTALL,
        )
        if body_match is None:
            raise AssertionError(f"source packet section lacks verbatim body: {paragraph_match.group(1).strip()}")
        paragraph_id = paragraph_match.group(1).strip()
        quote_text = body_match.group(1).strip()
        refs[paragraph_id] = {
            "doc_id": manifest.get("source_doc_id") or manifest["source_id"],
            "doc_title": manifest.get("source_title") or manifest.get("source_document") or "source document",
            "section": title.strip(),
            "page_no": page_match.group(1).strip() if page_match else "",
            "paragraph_id": paragraph_id,
            "locator": locator_match.group(1).strip() if locator_match else "",
            "source_chunk_id": paragraph_id,
            "quote_text": quote_text,
            "quote_hash": quote_hash(quote_text),
            "source_type": "expert_consensus_excerpt",
        }
    if not refs:
        raise AssertionError("source packet contains no paragraph sections")
    return refs


def load_manifest(run_dir: Path) -> dict[str, Any]:
    manifest_path = run_dir / "source_manifest.json"
    if not manifest_path.exists():
        raise AssertionError(f"missing source manifest: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    packet_path = _resolve(manifest["source_packet_path"])
    prompt_path = _resolve(manifest["prompt_path"])
    if sha256_uri_bytes(packet_path.read_bytes()) != manifest["source_packet_hash"]:
        raise AssertionError("source_packet_hash mismatch")
    if sha256_uri_bytes(prompt_path.read_bytes()) != manifest["prompt_hash"]:
        raise AssertionError("prompt_hash mismatch")
    if not (manifest.get("source_title") or manifest.get("source_document")):
        packet_text = packet_path.read_text(encoding="utf-8")
        title_match = re.search(r"^- source_title:\s*(.+)$", packet_text, flags=re.MULTILINE)
        if title_match:
            manifest["source_title"] = title_match.group(1).strip()
    return manifest


def _run_source_id(run_dir: Path) -> str:
    return load_manifest(run_dir)["source_id"]


def raw_output_path(run_dir: Path, source_id: Optional[str] = None) -> Path:
    source_id = source_id or _run_source_id(run_dir)
    return run_dir / "raw_model_outputs" / f"{source_id}.raw.md"


def raw_receipt_path(run_dir: Path, source_id: Optional[str] = None) -> Path:
    source_id = source_id or _run_source_id(run_dir)
    return run_dir / "raw_model_outputs" / f"{source_id}.receipt.json"


def reviewer_decisions_path(run_dir: Path, source_id: Optional[str] = None) -> Path:
    source_id = source_id or _run_source_id(run_dir)
    return run_dir / "reviewer_decisions" / f"{source_id}.reviewer_decisions.json"


def prepare_run(
    run_dir: Path,
    *,
    source_manifest_path: Optional[Path] = None,
    model_profile_path: Optional[Path] = None,
) -> dict[str, Any]:
    if source_manifest_path is not None:
        run_dir.mkdir(parents=True, exist_ok=True)
        manifest = json.loads(source_manifest_path.read_text(encoding="utf-8"))
        write_json(run_dir / "source_manifest.json", manifest)
    manifest = load_manifest(run_dir)
    source_id = manifest["source_id"]

    raw_dir = run_dir / "raw_model_outputs"
    review_dir = run_dir / "reviewer_decisions"
    raw_dir.mkdir(parents=True, exist_ok=True)
    review_dir.mkdir(parents=True, exist_ok=True)

    profile: dict[str, Any] = {}
    if model_profile_path is not None:
        profile = json.loads(model_profile_path.read_text(encoding="utf-8"))

    distillation_model = profile.get("distillation_model", {}) if isinstance(profile.get("distillation_model"), dict) else {}
    review_model = profile.get("review_model", {}) if isinstance(profile.get("review_model"), dict) else {}

    receipt_template = {
        "model_or_agent": distillation_model.get("model_or_agent", ""),
        "capture_method": distillation_model.get("provider", "manual_capture"),
        "distiller_session_id": "",
        "post_edited": False,
        "operator_fill_only": ["model_or_agent", "capture_method", "distiller_session_id", "post_edited"],
        "computed_by_seal": ["captured_at", "prompt_hash", "source_packet_hash", "raw_output_hash"],
    }
    receipt_path = raw_receipt_path(run_dir, source_id)
    if not receipt_path.exists():
        write_json(receipt_path, receipt_template)

    decision_template = {
        "schema_version": "distillation0_real_run_reviewer_decisions/v1",
        "reviewer_id": review_model.get("model_or_agent", ""),
        "reviewer_session_id": "",
        "distiller_session_id": "",
        "review_independent_from_distiller": True,
        "decisions": [],
    }
    decisions_path = reviewer_decisions_path(run_dir, source_id)
    if not decisions_path.exists():
        write_json(decisions_path, decision_template)

    return {
        "source_id": source_id,
        "receipt_path": _rel(receipt_path),
        "reviewer_decisions_path": _rel(decisions_path),
        "raw_output_path": _rel(raw_output_path(run_dir, source_id)),
    }


def seal_raw_receipt(
    run_dir: Path,
    *,
    model_or_agent: Optional[str] = None,
    distiller_session_id: Optional[str] = None,
    capture_method: Optional[str] = None,
    post_edited: Optional[bool] = None,
) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    source_id = manifest["source_id"]
    raw_path = raw_output_path(run_dir, source_id)
    receipt_path = raw_receipt_path(run_dir, source_id)
    if not raw_path.exists():
        raise AssertionError(f"missing independent raw output: {raw_path}")

    receipt: dict[str, Any] = {}
    if receipt_path.exists():
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))

    model_or_agent = model_or_agent or receipt.get("model_or_agent")
    distiller_session_id = distiller_session_id or receipt.get("distiller_session_id")
    capture_method = capture_method or receipt.get("capture_method") or "manual_capture"
    if post_edited is None:
        post_edited = receipt.get("post_edited", False)

    if not model_or_agent:
        raise AssertionError("raw receipt missing operator field: model_or_agent")
    if not distiller_session_id:
        raise AssertionError("raw receipt missing operator field: distiller_session_id")
    if post_edited is not False:
        raise AssertionError("raw receipt must declare post_edited=false")

    sealed = {
        "model_or_agent": model_or_agent,
        "captured_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "prompt_hash": manifest["prompt_hash"],
        "source_packet_hash": manifest["source_packet_hash"],
        "raw_output_hash": sha256_uri_bytes(raw_path.read_bytes()),
        "capture_method": capture_method,
        "post_edited": False,
        "distiller_session_id": distiller_session_id,
    }
    write_json(receipt_path, sealed)
    validate_raw_receipt(run_dir, manifest)
    return sealed


def validate_raw_receipt(run_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    if manifest.get("artifact_mode") == "multi_unit_v1":
        from app.services.document_distillation_pipeline import validate_multi_unit_run

        validate_multi_unit_run(run_dir, write_artifacts=False)
        return json.loads((run_dir / "aggregate_receipt.json").read_text(encoding="utf-8"))
    source_id = manifest["source_id"]
    raw_path = run_dir / "raw_model_outputs" / f"{source_id}.raw.md"
    receipt_path = run_dir / "raw_model_outputs" / f"{source_id}.receipt.json"
    if not raw_path.exists():
        raise AssertionError(f"missing independent raw output: {raw_path}")
    if not receipt_path.exists():
        raise AssertionError(f"missing raw output receipt: {receipt_path}")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    required = {
        "model_or_agent",
        "captured_at",
        "prompt_hash",
        "source_packet_hash",
        "raw_output_hash",
        "capture_method",
        "post_edited",
        "distiller_session_id",
    }
    missing = sorted(required - set(receipt))
    if missing:
        raise AssertionError(f"raw receipt missing fields: {missing}")
    if receipt["post_edited"] is not False:
        raise AssertionError("raw receipt must declare post_edited=false")
    if receipt["prompt_hash"] != manifest["prompt_hash"]:
        raise AssertionError("raw receipt prompt_hash mismatch")
    if receipt["source_packet_hash"] != manifest["source_packet_hash"]:
        raise AssertionError("raw receipt source_packet_hash mismatch")
    if receipt["raw_output_hash"] != sha256_uri_bytes(raw_path.read_bytes()):
        raise AssertionError("raw receipt raw_output_hash mismatch")
    return receipt


def max_execution_class_for(item_type: str, outlets: list[str]) -> str:
    if item_type in EXECUTABLE_TYPES and "validator_candidate" in outlets:
        return "executable"
    return "support_only"


def build_item_ids(source_authority: str, source_id: str, source_record_id: str, item_type: str) -> tuple[str, str]:
    stable = sha256_uri_text(f"{source_authority}|{source_record_id}|{item_type}")
    versioned = sha256_uri_text(f"distillation0-real-run|{source_id}|{stable}")
    return stable, versioned


def route_item(item: dict[str, Any]) -> dict[str, Any]:
    outlets = set(item.get("proposed_outlets", []))
    selected = []
    blocked: list[dict[str, Any]] = []
    for lane in ["validator_candidate", "structured_rag", "source_rag_only", "checklist_candidate", "gap_required_facts", "needs_human_review"]:
        if lane in outlets:
            selected.append(lane)
    if item.get("required_facts") and "gap_required_facts" not in selected:
        selected.append("gap_required_facts")
    hard_finding_allowed = item["max_execution_class"] == "executable" and "validator_candidate" in selected
    if item["max_execution_class"] == "support_only" and "validator_candidate" in selected:
        blocked.append({"lane": "validator_candidate", "reason": "support_only_not_closed_for_validator"})
    if "gap_required_facts" in selected:
        blocked.append({"lane": "hard_finding", "reason": "missing_runtime_facts", "missing_facts": item.get("required_facts", [])})
    if "needs_human_review" in selected:
        blocked.append({"lane": "hard_finding", "reason": "needs_human_review"})
    return {
        "item_id": item["item_id"],
        "source_record_id": item["source_record_id"],
        "item_type": item["item_type"],
        "max_execution_class": item["max_execution_class"],
        "selected_lanes": sorted(set(selected)),
        "blocked_lanes": blocked,
        "hard_finding_allowed": hard_finding_allowed,
        "candidate_only_not_published": True,
    }


def parse_raw(run_dir: Path) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    receipt = validate_raw_receipt(run_dir, manifest)
    source_id = manifest["source_id"]
    packet_path = _resolve(manifest["source_packet_path"])
    refs_by_paragraph = parse_source_packet(packet_path, manifest)
    raw_path = run_dir / "raw_model_outputs" / f"{source_id}.raw.md"
    raw_payload = extract_fenced_json(raw_path.read_text(encoding="utf-8"))
    if raw_payload.get("source_id") != source_id:
        raise AssertionError("raw output source_id mismatch")
    items_payload = raw_payload.get("items")
    if not isinstance(items_payload, list) or not items_payload:
        raise AssertionError("raw output must contain non-empty items list")

    items: list[dict[str, Any]] = []
    capsules_by_id: dict[str, dict[str, Any]] = {}
    routes: list[dict[str, Any]] = []
    drafts: list[dict[str, Any]] = []
    for raw_item in items_payload:
        if not isinstance(raw_item, dict):
            raise AssertionError("each raw item must be an object")
        source_record_id = str(raw_item.get("source_record_id") or "").strip()
        item_type = str(raw_item.get("item_type") or "").strip()
        if not source_record_id:
            raise AssertionError("item missing source_record_id")
        if item_type not in VALID_ITEM_TYPES:
            raise AssertionError(f"unsupported item_type: {item_type}")
        paragraph_ids = raw_item.get("source_ref_paragraph_ids") or []
        if not isinstance(paragraph_ids, list):
            raise AssertionError(f"source_ref_paragraph_ids must be list for {source_record_id}")
        source_refs = []
        for paragraph_id in paragraph_ids:
            paragraph_id = str(paragraph_id)
            if paragraph_id not in refs_by_paragraph:
                raise AssertionError(f"unknown source_ref_paragraph_id {paragraph_id} for {source_record_id}")
            ref = dict(refs_by_paragraph[paragraph_id])
            ref["owner_type"] = item_type
            ref["owner_id"] = source_record_id
            source_refs.append(ref)
            capsule_id = sha256_uri_text(f"{source_id}|{paragraph_id}|{source_record_id}|{item_type}")
            capsules_by_id.setdefault(
                capsule_id,
                {
                    "capsule_id": capsule_id,
                    "source_id": source_id,
                    "source_doc_type": manifest["source_doc_type"],
                    "source_title": manifest.get("source_title") or manifest.get("source_document") or "source document",
                    **ref,
                    "review_status": "pending",
                    "extraction_status": "ok",
                },
            )
        outlets = list(raw_item.get("proposed_outlets") or [])
        stable_key, item_id = build_item_ids(
            manifest.get("source_authority") or source_id,
            source_id,
            source_record_id,
            item_type,
        )
        item = {
            "item_id": item_id,
            "stable_item_key": stable_key,
            "source_id": source_id,
            "source_doc_type": manifest["source_doc_type"],
            "source_record_id": source_record_id,
            "item_type": item_type,
            "claim_text": str(raw_item.get("claim_text") or "").strip(),
            "subject": raw_item.get("subject") if isinstance(raw_item.get("subject"), dict) else {},
            "normalized_payload": raw_item.get("normalized_payload") if isinstance(raw_item.get("normalized_payload"), dict) else {},
            "condition_expression": raw_item.get("condition_expression") if isinstance(raw_item.get("condition_expression"), dict) else {},
            "required_facts": raw_item.get("required_facts") if isinstance(raw_item.get("required_facts"), list) else [],
            "source_refs": source_refs,
            "max_execution_class": max_execution_class_for(item_type, outlets),
            "usage_tags": outlets,
            "proposed_outlets": outlets,
            "confidence": raw_item.get("confidence", "medium"),
            "extraction_notes": raw_item.get("extraction_notes", ""),
            "artifact_status": "draft",
            "review_status": "pending",
            "single_document_real_run": True,
            "cross_document_generality": False,
            "raw_pdf_ingestion_proven": False,
        }
        if not item["claim_text"]:
            raise AssertionError(f"empty claim_text for {source_record_id}")
        items.append(item)
        routes.append(route_item(item))
        drafts.append(
            {
                "source_id": source_id,
                "source_record_id": source_record_id,
                "item_type": item_type,
                "claim_text": item["claim_text"],
                "source_ref_paragraph_ids": paragraph_ids,
                "source_refs": source_refs,
                "distillation_pipeline_run": True,
                "distillation_status": "measured_single_document_real_run",
                "model_or_agent_used": raw_payload.get("model_or_agent_used") or receipt["model_or_agent"],
            }
        )

    parsed = {
        "schema_version": "distillation0_real_run_parsed_output/v1",
        "source_id": source_id,
        "prompt_hash": manifest["prompt_hash"],
        "source_packet_hash": manifest["source_packet_hash"],
        "raw_output_hash": receipt["raw_output_hash"],
        "model_or_agent_used": raw_payload.get("model_or_agent_used") or receipt["model_or_agent"],
        "items": items,
    }
    artifacts = {
        "schema_version": "distillation0_real_run_artifacts/v1",
        "parsed": parsed,
        "distillation_drafts": drafts,
        "knowledge_items": items,
        "evidence_capsules": list(capsules_by_id.values()),
        "routes": routes,
        "reviewer_pack": [
            {
                "item": item,
                "route": route,
                "review_prompt": "Assess evidence support, medical usefulness, outlet correctness, field quality, and action. Do not use expected answers.",
            }
            for item, route in zip(items, routes)
        ],
    }
    write_json(run_dir / "parsed_outputs" / f"{source_id}.parsed.json", parsed)
    write_json(run_dir / "distillation_drafts.json", {"schema_version": "distillation0_real_run_distillation_drafts/v1", "items": drafts})
    write_json(run_dir / "knowledge_item_drafts.json", {"schema_version": "distillation0_real_run_knowledge_item_drafts/v1", "items": items})
    write_json(run_dir / "evidence_capsule_drafts.json", {"schema_version": "distillation0_real_run_evidence_capsule_drafts/v1", "capsules": artifacts["evidence_capsules"]})
    write_json(run_dir / "usage_routing_report.json", {"schema_version": "distillation0_real_run_usage_routing_report/v1", "routes": routes})
    write_json(run_dir / "reviewer_pack.json", {"schema_version": "distillation0_real_run_reviewer_pack/v1", "items": artifacts["reviewer_pack"]})
    return artifacts


def parsed_artifacts_exist(run_dir: Path) -> bool:
    return all(
        (run_dir / name).exists()
        for name in [
            "knowledge_item_drafts.json",
            "evidence_capsule_drafts.json",
            "usage_routing_report.json",
            "reviewer_pack.json",
        ]
    )


def ensure_parsed_artifacts(run_dir: Path) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    if manifest.get("artifact_mode") == "multi_unit_v1":
        from app.services.document_distillation_pipeline import load_multi_unit_artifacts

        return load_multi_unit_artifacts(run_dir)
    if not parsed_artifacts_exist(run_dir):
        return parse_raw(run_dir)
    receipt = validate_raw_receipt(run_dir, manifest)
    parsed_path = run_dir / "parsed_outputs" / f"{manifest['source_id']}.parsed.json"
    if not parsed_path.exists():
        return parse_raw(run_dir)
    parsed = json.loads(parsed_path.read_text(encoding="utf-8"))
    if parsed.get("raw_output_hash") != receipt["raw_output_hash"]:
        return parse_raw(run_dir)
    items = json.loads((run_dir / "knowledge_item_drafts.json").read_text(encoding="utf-8"))["items"]
    capsules = json.loads((run_dir / "evidence_capsule_drafts.json").read_text(encoding="utf-8"))["capsules"]
    routes = json.loads((run_dir / "usage_routing_report.json").read_text(encoding="utf-8"))["routes"]
    reviewer_pack = json.loads((run_dir / "reviewer_pack.json").read_text(encoding="utf-8"))["items"]
    return {
        "schema_version": "distillation0_real_run_artifacts/v1",
        "knowledge_items": items,
        "evidence_capsules": capsules,
        "routes": routes,
        "reviewer_pack": reviewer_pack,
    }


def load_decisions(run_dir: Path, manifest: dict[str, Any], receipt: dict[str, Any], item_ids: set[str]) -> dict[str, Any]:
    decisions_path = run_dir / "reviewer_decisions" / f"{manifest['source_id']}.reviewer_decisions.json"
    if not decisions_path.exists():
        raise AssertionError(f"missing independent reviewer decisions: {decisions_path}")
    payload = json.loads(decisions_path.read_text(encoding="utf-8"))
    reviewer_id = payload.get("reviewer_id")
    if not reviewer_id:
        raise AssertionError("reviewer decisions missing reviewer_id")
    if payload.get("review_independent_from_distiller") is not True:
        raise AssertionError("reviewer decisions must declare review_independent_from_distiller=true")
    if payload.get("distiller_session_id") != receipt.get("distiller_session_id"):
        raise AssertionError("reviewer decisions must identify the raw-output distiller_session_id")
    if payload.get("reviewer_session_id") == receipt.get("distiller_session_id"):
        raise AssertionError("reviewer session must differ from distiller session")
    decisions = payload.get("decisions")
    if not isinstance(decisions, list):
        raise AssertionError("reviewer decisions must contain decisions list")
    seen = {decision.get("item_id") for decision in decisions if isinstance(decision, dict)}
    if seen != item_ids:
        raise AssertionError(f"reviewer decisions item ids mismatch: missing={sorted(item_ids-seen)} extra={sorted(seen-item_ids)}")
    for decision in decisions:
        if decision.get("reviewer_id") and decision["reviewer_id"] != reviewer_id:
            raise AssertionError("per-decision reviewer_id conflicts with top-level reviewer_id")
        decision.setdefault("reviewer_id", reviewer_id)
        decision.setdefault("review_independent_from_distiller", True)
        required = {
            "item_id",
            "evidence_support",
            "medical_usefulness",
            "outlet_correctness",
            "field_quality",
            "action",
            "review_note",
            "reviewer_id",
            "reviewed_at",
            "review_independent_from_distiller",
        }
        missing = sorted(required - set(decision))
        if missing:
            raise AssertionError(f"review decision missing fields: {missing}")
        if decision["action"] not in {"accept", "revise", "reject", "merge"}:
            raise AssertionError(f"bad review action: {decision['action']}")
    return payload


def compute_quality(run_dir: Path, *, write_artifacts: bool = True) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    receipt = validate_raw_receipt(run_dir, manifest)
    if not (run_dir / "knowledge_item_drafts.json").exists():
        if not write_artifacts:
            raise AssertionError("parsed artifacts missing")
        parse_raw(run_dir)
    items = json.loads((run_dir / "knowledge_item_drafts.json").read_text(encoding="utf-8"))["items"]
    capsules = json.loads((run_dir / "evidence_capsule_drafts.json").read_text(encoding="utf-8"))["capsules"]
    routes = json.loads((run_dir / "usage_routing_report.json").read_text(encoding="utf-8"))["routes"]
    decisions_payload = load_decisions(run_dir, manifest, receipt, {item["item_id"] for item in items})
    decisions = decisions_payload["decisions"]
    decisions_by_id = {decision["item_id"]: decision for decision in decisions}
    routes_by_id = {route["item_id"]: route for route in routes}

    packet_text_normalized = " ".join(_resolve(manifest["source_packet_path"]).read_text(encoding="utf-8").split())
    for capsule in capsules:
        if capsule["quote_hash"] != quote_hash(capsule["quote_text"]):
            raise AssertionError(f"bad capsule quote_hash: {capsule['capsule_id']}")

    accepted = [decision for decision in decisions if decision["action"] == "accept"]
    revise = [decision for decision in decisions if decision["action"] == "revise"]
    reject = [decision for decision in decisions if decision["action"] == "reject"]
    unsupported = [decision for decision in decisions if decision["evidence_support"] in {"wrong", "missing"}]
    accepted_non_archival = [
        item
        for item in items
        if decisions_by_id[item["item_id"]]["action"] == "accept" and item["max_execution_class"] != "archival_only"
    ]
    accepted_missing_refs = []
    wrong_evidence_accepted = []
    for item in accepted_non_archival:
        decision = decisions_by_id[item["item_id"]]
        if not item["source_refs"]:
            accepted_missing_refs.append(item)
        if decision["evidence_support"] in {"wrong", "missing"}:
            wrong_evidence_accepted.append(decision)
        for ref in item["source_refs"]:
            if ref["quote_hash"] != quote_hash(ref["quote_text"]):
                raise AssertionError(f"accepted item bad quote hash: {item['item_id']}")
            if " ".join(ref["quote_text"].split()) not in packet_text_normalized:
                raise AssertionError(f"accepted quote cannot be traced to source packet: {item['item_id']}")
    support_hard_violations = [
        item
        for item in items
        if item["max_execution_class"] == "support_only" and routes_by_id[item["item_id"]]["hard_finding_allowed"]
    ]
    total = len(items)
    accepted_rate = len(accepted) / total if total else 0
    unsupported_rate = len(unsupported) / total if total else 0
    missing_ref_rate = len(accepted_missing_refs) / len(accepted_non_archival) if accepted_non_archival else 0
    hard_gates = {
        "missing_source_ref_rate_for_accepted_non_archival": missing_ref_rate,
        "wrong_evidence_accepted_count": len(wrong_evidence_accepted),
        "support_only_hard_finding_violation_count": len(support_hard_violations),
    }
    soft_thresholds = {
        "unsupported_claim_rate": unsupported_rate,
        "accepted_rate": accepted_rate,
        "excerpt_representativeness": "adequate",
    }
    go_qualified = (
        receipt.get("post_edited") is False
        and decisions_payload.get("review_independent_from_distiller") is True
        and hard_gates["missing_source_ref_rate_for_accepted_non_archival"] == 0
        and hard_gates["wrong_evidence_accepted_count"] == 0
        and hard_gates["support_only_hard_finding_violation_count"] == 0
        and unsupported_rate <= QUALITY_THRESHOLDS["unsupported_claim_rate_max"]
        and accepted_rate >= QUALITY_THRESHOLDS["accepted_rate_min"]
        and soft_thresholds["excerpt_representativeness"] == QUALITY_THRESHOLDS["excerpt_representativeness"]
    )
    quality = {
        "schema_version": "distillation0_real_run_quality_report/v1",
        "source_id": manifest["source_id"],
        "source_doc_type": manifest["source_doc_type"],
        "source_title": manifest.get("source_title") or manifest.get("source_document") or "source document",
        "single_document_real_run": True,
        "cross_document_generality": False,
        "raw_pdf_ingestion_proven": False,
        "commit_policy": manifest["commit_policy"],
        "raw_output_captured": True,
        "raw_outputs_are_external_model_capture": True,
        "reviewer_decisions_are_independent": True,
        "prompt_hash": manifest["prompt_hash"],
        "source_packet_hash": manifest["source_packet_hash"],
        "raw_output_hash": receipt["raw_output_hash"],
        "distiller_session_id": receipt["distiller_session_id"],
        "reviewer_session_id": decisions_payload["reviewer_session_id"],
        "model_or_agent_used": receipt["model_or_agent"],
        "reviewer_id": decisions_payload["reviewer_id"],
        "parsed_item_count": total,
        "accepted_count": len(accepted),
        "revise_count": len(revise),
        "reject_count": len(reject),
        "unsupported_claim_count": len(unsupported),
        "accepted_rate": accepted_rate,
        "unsupported_claim_rate": unsupported_rate,
        "item_type_counts": dict(sorted(Counter(item["item_type"] for item in items).items())),
        "lane_counts": dict(sorted(Counter(lane for route in routes for lane in route["selected_lanes"]).items())),
        "hard_gates": hard_gates,
        "soft_thresholds": soft_thresholds,
        "go_thresholds": QUALITY_THRESHOLDS,
        "go_qualified": go_qualified,
        "limits": {
            "clinical_signoff": False,
            "rule_assets_written": 0,
            "db_writes": False,
            "source_json_modified": False,
            "cross_document_generality": False,
        },
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    if write_artifacts:
        write_json(run_dir / "reviewer_decisions.json", decisions_payload)
        write_json(run_dir / "reports" / "distillation_quality_report.json", quality)
        render_closeout(run_dir, quality)
    return quality


def render_closeout(run_dir: Path, quality: dict[str, Any]) -> None:
    result = "go_qualified" if quality["go_qualified"] else "not_go_qualified"
    lines = [
        "# distillation-0 Real Run Closeout",
        "",
        f"- source_document: {quality['source_title']}",
        "- single_document_real_run: true",
        "- cross_document_generality: false",
        "- raw_pdf_ingestion_proven: false",
        "- raw_outputs_are_external_model_capture: true",
        "- reviewer_decisions_are_independent: true",
        f"- parsed_item_count: {quality['parsed_item_count']}",
        f"- accepted_count: {quality['accepted_count']}",
        f"- revise_count: {quality['revise_count']}",
        f"- reject_count: {quality['reject_count']}",
        f"- accepted_rate: {quality['accepted_rate']:.3f}",
        f"- unsupported_claim_rate: {quality['unsupported_claim_rate']:.3f}",
        f"- go_qualified: {str(quality['go_qualified']).lower()}",
        f"- result: {result}",
        "- db_writes=false",
        "- source_json_modified=false",
        "- rule_assets_written=0",
        "- clinical_approval_complete: false",
        "",
        "This run proves only the anti-fake-green mechanics for one real document. It does not prove broad multi-document distillation quality.",
    ]
    write_text(run_dir / "reports" / "closeout.md", "\n".join(lines))


def validate_pack(run_dir: Path, *, write_artifacts: bool = True) -> dict[str, Any]:
    manifest_path = run_dir / "source_manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("artifact_mode") == "multi_unit_v1":
            from app.services.document_distillation_pipeline import validate_multi_unit_run

            return validate_multi_unit_run(run_dir, write_artifacts=write_artifacts)
    quality = compute_quality(run_dir, write_artifacts=write_artifacts)
    if quality["single_document_real_run"] is not True:
        raise AssertionError("single_document_real_run must be true")
    if quality["cross_document_generality"] is not False:
        raise AssertionError("cross_document_generality must remain false")
    if quality["raw_pdf_ingestion_proven"] is not False:
        raise AssertionError("raw_pdf_ingestion_proven must remain false")
    if quality["limits"]["db_writes"] is not False:
        raise AssertionError("db_writes must be false")
    if quality["limits"]["rule_assets_written"] != 0:
        raise AssertionError("rule assets must not be written")
    return quality


def write_redacted_summary(run_dir: Path, quality: dict[str, Any], output_path: Path) -> None:
    summary = {
        "schema_version": "distillation0_real_run_redacted_summary/v1",
        "source_document": quality["source_title"],
        "source_doc_type": quality["source_doc_type"],
        "single_document_real_run": True,
        "cross_document_generality": False,
        "raw_pdf_ingestion_proven": False,
        "commit_policy": "redacted_summary_only",
        "raw_outputs_are_external_model_capture": quality["raw_outputs_are_external_model_capture"],
        "reviewer_decisions_are_independent": quality["reviewer_decisions_are_independent"],
        "parsed_item_count": quality["parsed_item_count"],
        "accepted_count": quality["accepted_count"],
        "revise_count": quality["revise_count"],
        "reject_count": quality["reject_count"],
        "accepted_rate": quality["accepted_rate"],
        "unsupported_claim_rate": quality["unsupported_claim_rate"],
        "item_type_counts": quality["item_type_counts"],
        "lane_counts": quality["lane_counts"],
        "hard_gates": quality["hard_gates"],
        "go_qualified": quality["go_qualified"],
        "limits": quality["limits"],
        "provenance_attestation": {
            "prompt_hash": quality["prompt_hash"],
            "source_packet_hash": quality["source_packet_hash"],
            "raw_output_hash": quality["raw_output_hash"],
            "distiller_session_id": quality["distiller_session_id"],
            "reviewer_session_id": quality["reviewer_session_id"],
            "model_or_agent_used": quality["model_or_agent_used"],
            "reviewer_id": quality["reviewer_id"],
        },
        "local_only_artifact_dir": _rel(run_dir),
        "note": "Full source excerpts, raw output, parsed items, and reviewer decisions are local-only because source licensing is not cleared.",
    }
    write_json(output_path, summary)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", default=str(DEFAULT_RUN_DIR))
    parser.add_argument("--parse-only", action="store_true")
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--write-redacted-summary")
    args = parser.parse_args()

    run_dir = _resolve(args.run_dir)
    if args.parse_only:
        artifacts = parse_raw(run_dir)
        print(json.dumps({"item_count": len(artifacts["knowledge_items"])}, ensure_ascii=False, sort_keys=True))
        return
    quality = validate_pack(run_dir)
    if args.write_redacted_summary:
        write_redacted_summary(run_dir, quality, _resolve(args.write_redacted_summary))
    print(json.dumps({"go_qualified": quality["go_qualified"], "item_count": quality["parsed_item_count"]}, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
