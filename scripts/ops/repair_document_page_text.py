#!/usr/bin/env python3
"""核对并修复同一 PDF 的指定物理页正文。

    python scripts/ops/repair_document_page_text.py --scan --selection 疑页.csv > scan.jsonl
    python scripts/ops/repair_document_page_text.py --candidates --selection scan.jsonl --output-dir review
    python scripts/ops/repair_document_page_text.py --read-whole-page --manifest review/manifest.json --doc-id ID --page-no N --whole-page-receipts FIRST.json SECOND.json --output-dir audit
    python scripts/ops/repair_document_page_text.py --confirm --manifest review/manifest.json --doc-id ID --reviewer 姓名
    python scripts/ops/repair_document_page_text.py --execute --manifest review/manifest.json
    python scripts/ops/repair_document_page_text.py --verify --manifest review/manifest.json
    python scripts/ops/repair_document_page_text.py --rollback --manifest review/manifest.json

CSV 用 doc_id 和 pages（或丢失页），多页用逗号或顿号分隔，页号从 1 开始。
候选包逐页保留彩色原图、当前正文、候选、完整差异和关键字符差异。单列已有活跃补录。
候选默认用 RapidOCR，可信原生文字层可用 --candidates --native-text 导出核对。
逐页看原图后编辑 manifest.json，移除该份暂缓的页，给保留页填写 confirmed_text 和 mode。
source 选 rapidocr_candidate_verified（对照 OCR）、pdf_native_text（对照原生文字层）
或 manual_transcription（原图人工转写）。有完整候选时，人工转写须与候选正文不同。
补缺段选 insert，填缺段紧邻的两处原文 before_anchor、after_anchor。表图同页时还需在
bbox 中填写原图上已核对的 [x0,y0,x1,y1]（以整页为基准，每轴 0 到 1000）。仅当正文基本丢失且
逐项核对整页后选 replace，设置 whole_page_reviewed 和 near_total_loss_confirmed 为 true。
逐一核对 metadata.json 的旧正文块。确认正文能逐字找回的旧块可留空或填 preserved。
核实为 OCR 错误或图像边缘杂字的旧块，在 replace_old_blocks 填 ocr_error_confirmed
或 image_margin_confirmed，并在 reason 记录依据。
无法核对阅读顺序、完整性或表图边界的页暂缓。候选和渲染字段随原包保留。
--confirm 只读核对原包和数据库，将所选文档的核对人、文本哈希和确认哈希写回本地清单。
核对稿先用 v2 候选包，逐页执行 --prepare-checked-text --manifest PATH --doc-id ID --page-no N
--checked-qwen-receipt QWEN.json --whole-page-ocr RAPIDOCR.json，写出 checked-text-r2.json 和待裁裁图。
在回执的 adjudications 为每项未决文字差异填写 id、text、reviewer、basis（同页 OCR 行或人工定位的 bbox）。
用 line_adjudications 处置漏行（id、text、reviewer、basis 含原 OCR 行，action 为 covered、insert 或 dismiss；
covered、insert 的 offset 是裁定差异后、增补前正文的字符位置，dismiss 留空字面并填写 reason）。
清单的 coverage、body_blocks 可留空列表，由签署入口自动分区；replace_old_blocks 保留空列表。
如需手工填写去向，须同时核对 coverage 与 body_blocks。用 --confirm-checked-text 一次签署。
整页裁定的 page_proof.path 和依据的 crop 使用稳定相对来源名（原始绝对路径在签署时取来源文件名）。
核对稿准备和签署均读取指定的回执文件，不发起模型或 OCR 请求。
v2 整页模式使用两份独立的整页原图转写和 RapidOCR 行，输出逐点核对 JSON 与原图裁块。
--whole-page-receipts 重放回执。--whole-page-ocr 可重放同一原图的 RapidOCR 回执，
否则调用内部 OCR adapter。实时采集默认依次使用 Qwen4-35B-A3B-NoThinking 和 qwen3.6-35b-a3b，
可用 --whole-page-models FIRST SECOND 指定两个模型。覆盖通过后，--reviewer 签署已填写去向的单页草稿。
同时加 --round-trip 会执行修复、读回验证、撤回并核对原活动投影；命令结束后修复已撤回。
--execute、--verify、--rollback 使用清单中已确认的文档。发布失败即停，同一清单可续跑。
遇到已回退的文档时执行也会停止。复查后可另建后续批次清单，保留原清单供核验。
执行和回退状态从数据库读取。保留该份清单以核验或退回发布前的一对活动版本。

容器部署时，把同一版本的脚本和清单复制进后端容器，用其现有数据库、文件存储及 OCR
adapter 配置运行。把候选包留在持久化的受限目录。

    docker exec -w /app -e PYTHONPATH=/app <backend-container> python /tmp/repair_document_page_text.py --help
"""
from __future__ import annotations

import argparse
import base64
import csv
import difflib
import fcntl
import hashlib
import hmac
import ipaddress
import json
import os
import re
import sys
import tempfile
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx

_HERE = Path(__file__).resolve()
if len(_HERE.parents) > 2:
    _BACKEND = _HERE.parents[2] / "backend"
    if _BACKEND.is_dir():
        sys.path.insert(0, str(_BACKEND))

MANIFEST_SCHEMA = "document-page-text-repair/v1"
ADAPTER_PATH = "/internal/page-text-candidate"
ADAPTER_DEV_TOKEN = "PAGE_TEXT_REPAIR_ADAPTER_TOKEN"
ACTIVE_SUPPLEMENT = "page_repair_active_supplement"
IDENTITY_KEYS = ("doc_id", "file_id", "source_sha256", "parse_run_id", "projection_id", "ir_hash")
INTERNAL_NETWORKS = tuple(map(ipaddress.ip_network, (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
)))
DOC_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
CRITICAL = re.compile(
    r"(?P<数字>[\d０-９]+(?:[.．,，][\d０-９]+)*)"
    r"|(?P<单位>(?<![a-z])(?:mmhg|mcg|mg|[μµu]g|kg|ml|mmol|mol|cm|mm|iu|g|l)(?![a-z])"
    r"|毫克|微克|克|千克|毫升|升|秒|分钟|小时|天|日|周|月|岁|次|毫摩尔)"
    r"|(?P<否定>\b(?:no|not|never|without|except)\b|不|无|未|非|禁|勿|避免|除外)"
    r"|(?P<符号>[≤≥<>＜＞=≠±＋+−－—~～%％‰×÷·/／^-])",
    re.IGNORECASE,
)


class RunError(Exception):
    """The operator can correct the input or inspect the named document."""


def _read_json(text):
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise RunError("json_duplicate_field")
            result[key] = value
        return result

    def invalid_constant(_value):
        raise RunError("invalid_json_number")

    try:
        return json.loads(text, object_pairs_hook=unique_object, parse_constant=invalid_constant)
    except (UnicodeError, ValueError) as exc:
        raise RunError("invalid_json") from exc


def _json(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def emit(event, value):
    print(_json({"event": event, **value}), flush=True)


def _doc_id(value):
    if not isinstance(value, str) or not DOC_ID.fullmatch(value):
        raise RunError("invalid_doc_id")
    return value


def _page_numbers(value):
    if isinstance(value, str):
        pieces = re.split(r"[\s、,，;；]+", value.strip())
        if any(not re.fullmatch(r"[0-9]{1,9}", piece) for piece in pieces):
            raise RunError("invalid_page_numbers")
        value = [int(piece) for piece in pieces]
    if not isinstance(value, list) or not value or any(type(page) is not int or page < 1 for page in value):
        raise RunError("invalid_page_numbers")
    return sorted(set(value))


def _identity(value):
    if not isinstance(value, dict) or set(value) != set(IDENTITY_KEYS):
        raise RunError("invalid_document_identity")
    if any(not isinstance(part, str) or not part.strip() for part in value.values()):
        raise RunError("invalid_document_identity")
    _doc_id(value["doc_id"])
    return value


def read_selection(path):
    result = {}
    with path.open(encoding="utf-8-sig", newline="") as source:
        if path.suffix.lower() == ".csv":
            reader = csv.DictReader(source)
            columns = reader.fieldnames or []
            page_fields = set(columns) & {"pages", "丢失页"}
            if columns.count("doc_id") != 1 or len(page_fields) != 1 or len(columns) != len(set(columns)):
                raise RunError("invalid_selection_csv_header")
            page_field = next(iter(page_fields))
            rows = ({"doc_id": row["doc_id"], "pages": row[page_field]} for row in reader)
        else:
            rows = (_read_json(line) for line in source if line.strip())
        for row in rows:
            if not isinstance(row, dict):
                raise RunError("invalid_selection_record")
            if row.get("event") == "summary":
                continue
            doc_id = _doc_id(row.get("doc_id"))
            pages = _page_numbers(row.get("pages"))
            identity = _identity(row["identity"]) if row.get("identity") is not None else None
            if identity and identity["doc_id"] != doc_id:
                raise RunError("selection_identity_conflict")
            status, reason = row.get("status"), row.get("reason")
            if row.get("event") == "scan" and status == "skipped":
                entry = {"doc_id": doc_id, "pages": pages, "status": status, "reason": reason}
            elif row.get("event") == "scan" and (status != "eligible" or identity is None):
                raise RunError("invalid_frozen_scan")
            else:
                entry = {"doc_id": doc_id, "pages": pages, "identity": identity}
                if "historical_risk" in row:
                    if type(row["historical_risk"]) is not bool:
                        raise RunError("invalid_selection_historical_risk")
                    entry["historical_risk"] = row["historical_risk"]
                if "base_projection_hash" in row:
                    projection_hash = row["base_projection_hash"]
                    if not identity or not isinstance(projection_hash, str) or not re.fullmatch(
                        r"sha256:[0-9a-f]{64}", projection_hash,
                    ):
                        raise RunError("invalid_frozen_scan")
                    entry["base_projection_hash"] = projection_hash
            if doc_id in result:
                previous = result[doc_id]
                if any(previous.get(key) != entry.get(key) for key in (
                    "identity", "status", "reason", "base_projection_hash", "historical_risk",
                )):
                    raise RunError(f"selection_identity_conflict:{doc_id}")
                previous["pages"] = sorted(set(previous["pages"]) | set(pages))
            else:
                result[doc_id] = entry
    if not result:
        raise RunError("empty_selection")
    return list(result.values())


def read_manifest(data):
    manifest = _read_json(data)
    if not isinstance(manifest, dict) or manifest.get("schema") != MANIFEST_SCHEMA:
        raise RunError("invalid_manifest_schema")
    documents = manifest.get("documents")
    if not isinstance(documents, list):
        raise RunError("invalid_manifest_documents")
    seen = set()
    for approval in documents:
        if not isinstance(approval, dict):
            raise RunError("invalid_manifest_document")
        doc_id = _identity(approval.get("identity"))["doc_id"]
        if doc_id in seen:
            raise RunError(f"duplicate_manifest_document:{doc_id}")
        seen.add(doc_id)
        pages = approval.get("pages")
        if not isinstance(pages, list) or not pages or not all(isinstance(page, dict) for page in pages):
            raise RunError(f"invalid_manifest_pages:{doc_id}")
        if len(_page_numbers([page.get("page_no") for page in pages])) != len(pages):
            raise RunError(f"duplicate_manifest_page:{doc_id}")
    return manifest


def approved_documents(manifest, service):
    approved = []
    for approval in manifest["documents"]:
        digest = approval.get("confirmation_hash")
        if digest in (None, ""):
            continue
        doc_id = approval["identity"]["doc_id"]
        if not isinstance(digest, str) or not hmac.compare_digest(
            digest.encode("utf-8"), service.confirmation_hash(approval).encode("utf-8")
        ):
            raise RunError(f"invalid_confirmation_hash:{doc_id}")
        approved.append(approval)
    if not approved:
        raise RunError("no_confirmed_documents")
    return approved


@contextmanager
def read_connection(get_conn, *, repeatable=True):
    with get_conn() as conn:
        isolation = "REPEATABLE READ" if repeatable else "READ COMMITTED"
        conn.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation} READ ONLY")
        yield conn


def scan_selection(selection, get_conn, service, *, v2=False):
    for selected in selection:
        doc_id, pages = selected["doc_id"], selected["pages"]
        if selected.get("status") == "skipped":
            yield selected
            continue
        try:
            with read_connection(get_conn) as conn:
                outcome = service.scan_document(conn, doc_id, v2=True) if v2 else service.scan_document(conn, doc_id)
            if outcome["status"] == "eligible":
                if selected.get("identity") and outcome["identity"] != selected["identity"]:
                    raise RunError("frozen_document_identity_changed")
                if v2 and selected.get("base_projection_hash") and (
                    outcome.get("base_projection_hash") != selected["base_projection_hash"]
                ):
                    raise RunError("frozen_document_projection_changed")
                if pages[-1] > outcome["page_count"]:
                    raise RunError("page_out_of_range")
                if "historical_risk" in selected:
                    outcome["historical_risk"] = selected["historical_risk"]
            yield {"doc_id": doc_id, "pages": pages, **outcome}
        except service.PageTextRepairError as exc:
            yield {"doc_id": doc_id, "pages": pages, "status": "skipped", "reason": exc.code}
        except RunError as exc:
            yield {"doc_id": doc_id, "pages": pages, "status": "skipped", "reason": str(exc)}


def adapter_endpoint(base, *, override):
    try:
        url = urlsplit(base)
        host = url.hostname
        url.port  # reject a malformed or out-of-range port before opening a connection
    except ValueError as exc:
        raise RunError("invalid_adapter_url") from exc
    if (url.scheme not in {"http", "https"} or not host or url.username is not None
            or url.password is not None or url.query or url.fragment):
        raise RunError("invalid_adapter_url")
    if host == "localhost" or (host == "ocr-adapter" and not override):
        internal = True
    else:
        try:
            address = ipaddress.ip_address(host)
        except ValueError as exc:
            raise RunError("adapter_url_must_be_internal") from exc
        internal = address.is_loopback or any(address in network for network in INTERNAL_NETWORKS)
    if not internal:
        raise RunError("adapter_url_must_be_internal")
    paths = {"", "/", ADAPTER_PATH} if override else {"/api/paas/v4", "/api/paas/v4/"}
    if url.path not in paths:
        raise RunError("invalid_adapter_url_path")
    return urlunsplit((url.scheme, url.netloc, ADAPTER_PATH, "", ""))


def adapter_connection(settings, override):
    if override:
        endpoint = adapter_endpoint(override, override=True)
        token = os.environ.get(ADAPTER_DEV_TOKEN, "").strip()
        if not token:
            raise RunError(f"adapter_override_token_required:{ADAPTER_DEV_TOKEN}")
    else:
        endpoint = adapter_endpoint(settings.vlm_ocr_api_base, override=False)
        token = settings.vlm_ocr_internal_token
        if not token:
            raise RunError("adapter_internal_token_missing")
    return endpoint, token


def request_candidate(client, endpoint, token, png, *, red_channel, include_lines=False):
    def incomplete(reason):
        return {"status": "incomplete", "reason": reason}

    params = {"red_channel": str(red_channel).lower()}
    if include_lines:
        params["include_lines"] = "true"
    try:
        response = client.post(
            endpoint, content=png, params=params,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "image/png"},
        )
    except httpx.TimeoutException:
        return incomplete("adapter_timeout")
    except httpx.HTTPError:
        return incomplete("adapter_unavailable")
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if isinstance(payload, dict):
        reason = payload.get("reason")
        if (payload.get("status") == "incomplete" and isinstance(reason, str)
                and re.fullmatch(r"[a-z0-9_]{1,64}", reason)):
            return incomplete(reason)
        text = payload.get("text")
        version = payload.get("engine_version")
        if (response.status_code == 200 and payload.get("status") == "complete"
                and isinstance(text, str) and text.strip() and isinstance(version, str) and version.strip()):
            result = {"status": "complete", "text": text, "engine_version": version}
            if include_lines:
                from app.services.document_page_repair_review import box_valid

                lines = payload.get("lines")
                if isinstance(lines, list):
                    result["lines"] = [row for row in lines if isinstance(row, dict)
                                       and box_valid(row.get("bbox")) and isinstance(row.get("text"), str)]
            return result
    return incomplete(f"adapter_http_{response.status_code}" if response.status_code != 200 else "invalid_adapter_response")


def critical_diff(before, after):
    def tokens(text):
        return [
            {"type": match.lastgroup, "text": match.group(), "line": line_number}
            for line_number, line in enumerate(text.splitlines(), 1)
            for match in CRITICAL.finditer(line)
        ]

    left, right = tokens(before), tokens(after)
    matcher = difflib.SequenceMatcher(
        a=[token["text"] for token in left], b=[token["text"] for token in right], autojunk=False
    )
    return [
        {"change": change, "current": left[i:j], "candidate": right[m:n]}
        for change, i, j, m, n in matcher.get_opcodes() if change != "equal"
    ]


def _write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _page_folder(root, doc_id, page):
    return root / _doc_id(doc_id) / f"page-{page:04d}"


def export_page(root, scan, page, get_conn, service, recognize, *, red_channel, native_text=False):
    doc_id, identity = scan["doc_id"], scan["identity"]
    with read_connection(get_conn) as conn:
        current_page = service.load_review_page(conn, identity, page)
    render, png = service.render_page_for_review(current_page["source_path"], page, identity["source_sha256"])
    current_text = current_page["current_text"]
    if native_text:
        candidate_source = "pdf_native_text"
        candidate = service.native_text_for_review(current_page["source_path"], page, identity["source_sha256"])
        candidate_config = {}
    else:
        candidate_source = "rapidocr_candidate_verified"
        candidate = recognize(png)
        candidate_config = {"ocr_config": {"red_channel": red_channel}}
    candidate_text = candidate.get("text", "")
    version = candidate.get("engine_version")
    folder = _page_folder(root, doc_id, page)
    folder.mkdir(parents=True)
    (folder / "original.png").write_bytes(png)
    (folder / "current.txt").write_text(current_text, encoding="utf-8")
    (folder / "candidate.txt").write_text(candidate_text, encoding="utf-8")
    diff = ""
    changes = []
    if candidate["status"] == "complete":
        lines = difflib.unified_diff(
            current_text.splitlines(keepends=True), candidate_text.splitlines(keepends=True),
            fromfile="current.txt", tofile="candidate.txt",
        )
        diff = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)
        changes = critical_diff(current_text, candidate_text)
    (folder / "diff.txt").write_text(diff, encoding="utf-8")
    _write_json(folder / "critical-diff.json", {"candidate_status": candidate["status"], "changes": changes})
    old_body_blocks = current_page.get("old_body_blocks", [])
    draft = {
        "page_no": page, "mode": None, "source": None, "engine_version": version,
        "render": render, **candidate_config,
        "candidate_text": candidate_text, "candidate_sha256": service.text_sha256(candidate_text),
        "confirmed_text": None, "confirmed_sha256": None, "confirmed_by": None,
        "before_anchor": "", "after_anchor": "", "whole_page_reviewed": False,
        "near_total_loss_confirmed": False,
        "replace_old_blocks": [
            {"block_id": block["block_id"], "block_sha256": block["block_sha256"], "disposition": "", "reason": ""}
            for block in old_body_blocks
        ],
    }
    receipt = {key: value for key, value in candidate.items() if key != "text"}
    _write_json(folder / "metadata.json", {
        "identity": identity, "page_no": page, "render": render,
        "current_sha256": service.text_sha256(current_text),
        "candidate_sha256": draft["candidate_sha256"], **candidate_config,
        "candidate_source": candidate_source, "candidate": receipt, "old_body_blocks": old_body_blocks,
    })
    return draft, {"source": candidate_source, **receipt}


def _mask_native(png, lines):
    import io

    from PIL import Image, ImageDraw

    with Image.open(io.BytesIO(png)) as original:
        image = original.convert("RGB")
    draw = ImageDraw.Draw(image)
    for row in lines:
        x0, y0, x1, y1 = row["bbox"]
        draw.rectangle([int(image.width * x0 / 1000), int(image.height * y0 / 1000),
                        int(image.width * x1 / 1000 + 1), int(image.height * y1 / 1000 + 1)], fill="white")
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _v2_candidate(pdf, page_no, source_sha256, recognize, service):
    from app.services.document_page_repair_review import native_lines, overlaps

    native = native_lines(pdf, page_no)
    lines = [dict(row, provenance="pdf_native_text") for row in native["lines"]]
    if native["mode"] == "native":
        return native, lines, None
    if recognize is None:
        return native, lines, {"status": "incomplete", "reason": "ocr_unavailable"}
    # Keep the existing OCR render separate from the image readers' render.
    _, png = service._render_page(pdf, page_no, source_sha256)
    ocr = recognize(_mask_native(png, lines) if lines else png)
    ocr_lines = [dict(row, provenance="rapidocr_candidate_verified") for row in ocr.get("lines", [])
                 if not any(overlaps(row["bbox"], other["bbox"]) for other in lines)]
    if not lines:
        return native, ocr_lines, ocr
    if not ocr_lines:
        return native, lines, ocr
    if native["gutter"] is None:
        combined = sorted([*lines, *ocr_lines], key=lambda row: (row["bbox"][1], row["bbox"][0]))
    else:
        gutter = native["gutter"]
        for row in ocr_lines:
            x0, _, x1, _ = row["bbox"]
            row["column"] = "left" if x1 <= gutter else "right" if x0 >= gutter else "spanning"
        combined = sorted([*lines, *ocr_lines], key=lambda row: (
            {"spanning": 0, "left": 1, "right": 2}[row["column"]], row["bbox"][1], row["bbox"][0]))
    return native, combined, ocr


def _export_v2(root, scan, selected, get_conn, service, recognize):
    from app.services.document_distillation_scope import canonical_hash
    from app.services.document_page_repair_review import (
        RENDER_DPI, VERSION, compare_coverage, image_regions,
    )
    from app.services.text_supplement_contract import page_image_bbox

    identity = scan["identity"]
    pages = []
    with ExitStack() as stack, read_connection(get_conn) as conn:
        pdf = None
        for page_no in scan["pages"]:
            current = service.load_review_page(conn, identity, page_no, v2=True)
            if current["base_projection_hash"] != scan["base_projection_hash"]:
                raise RunError("frozen_document_projection_changed")
            if pdf is None:
                pdf = stack.enter_context(service._open_pdf(current["source_path"], identity["source_sha256"]))
            source_sha256 = identity["source_sha256"]
            render, png = service._render_page(pdf, page_no, source_sha256, dpi=RENDER_DPI)
            try:
                image_layout, _ = image_regions(png)
                native, lines, ocr = _v2_candidate(pdf, page_no, source_sha256, recognize, service)
            except (RuntimeError, ValueError) as exc:
                raise service.PageTextRepairError(getattr(exc, "code", "page_repair_candidate_unavailable")) from exc
            current_text = current["current_text"]
            candidate_text = "\n".join(row["text"] for row in lines)
            folder = _page_folder(root, identity["doc_id"], page_no)
            folder.mkdir(parents=True)
            (folder / "original.png").write_bytes(png)
            (folder / "current.txt").write_text(current_text, encoding="utf-8")
            (folder / "candidate.txt").write_text(candidate_text, encoding="utf-8")
            image_info = service._coordinates(render)
            current_lines = []
            unknown_current_order = False
            for key in ("blocks", "table_cells"):
                for item in current["current_units"][key]:
                    box, _ = page_image_bbox(item, image_info)
                    if box and item.get("text") and "\n" not in item["text"]:
                        order = item.get("page_order_index")
                        if type(order) is not int:
                            unknown_current_order = True
                            continue
                        current_lines.append({"bbox": box, "text": item["text"], "order": order,
                                              "column": item.get("column")})
            current_lines.sort(key=lambda row: row["order"])
            unknown_current_order |= len({row["order"] for row in current_lines}) != len(current_lines)
            # Missing coordinates and mixed/uncertain read order require the image queue.
            historical = selected.get("historical_risk", True)
            coverage_scan = compare_coverage(image_layout, lines, current_lines,
                                             historical_risk=historical or native["reading_order_ambiguous"]
                                             or unknown_current_order)
            risk = "near_total_loss" if candidate_text and len("".join(current_text.split())) * 100 <= (
                len("".join(candidate_text.split())) * 15) else "compare_text"
            draft = {
                "page_no": page_no, "mode": "replace", "source": "manual_transcription", "render": render,
                "candidate_text": candidate_text, "candidate_sha256": service.text_sha256(candidate_text),
                "confirmed_text": "", "confirmed_sha256": service.text_sha256(""), "confirmed_by": None,
                "image_layout": image_layout, "coverage": [], "body_blocks": [], "reading_record_sha256s": [],
                "agreement": None, "replace_old_blocks": [], "structure_operations": [],
            }
            _write_json(folder / "metadata.json", {
                "identity": identity, "page_no": page_no, "render": render,
                "base_projection_hash": current["base_projection_hash"], "current_sha256": service.text_sha256(current_text),
                "candidate_sha256": draft["candidate_sha256"], "image_layout_sha256": canonical_hash(image_layout),
                "current_units": current["current_units"], "current_evidence": current["current_evidence"],
                "old_body_blocks": current["old_body_blocks"], "table_cell_hashes": current["table_cell_hashes"],
                "protected_supplement_ids": current["protected_supplement_ids"],
                "machine_lines": lines, "native": native, "ocr": ocr, "coverage_scan": coverage_scan, "risk": risk,
            })
            _write_json(folder / "critical-diff.json", {"changes": critical_diff(current_text, candidate_text)})
            (folder / "diff.txt").write_text("\n".join(difflib.unified_diff(
                current_text.splitlines(), candidate_text.splitlines(), fromfile="current.txt", tofile="candidate.txt",
                lineterm="")), encoding="utf-8")
            pages.append(draft)
            emit("candidate", {"doc_id": identity["doc_id"], "page_no": page_no, "risk": risk,
                               "candidate_source": native["mode"], **coverage_scan})
    return {"approval_version": VERSION, "identity": identity, "base_projection_hash": scan["base_projection_hash"],
            "pages": pages, "confirmation_hash": None}


def build_candidates(root, selection, get_conn, service, recognize, *, red_channel, native_text=False, v2=False):
    root.mkdir(mode=0o700)
    documents = []
    counts = Counter()
    if v2:
        selected_by_doc = {entry["doc_id"]: entry for entry in selection}
        for scan in scan_selection(selection, get_conn, service, v2=True):
            emit("scan", scan)
            if scan["status"] != "eligible":
                counts["skipped_documents"] += 1
                continue
            try:
                approval = _export_v2(root, scan, selected_by_doc[scan["doc_id"]], get_conn, service, recognize)
            except (RunError, service.PageTextRepairError) as exc:
                counts["skipped_documents"] += 1
                emit("candidate_document", {"doc_id": scan["doc_id"], "status": "skipped",
                                            "reason": getattr(exc, "code", str(exc))})
                continue
            documents.append(approval)
            counts["exported_pages"] += len(approval["pages"])
        _write_json(root / "manifest.json", {"schema": MANIFEST_SCHEMA, "documents": documents})
        return counts
    with (root / "skipped_active_supplements.jsonl").open("w", encoding="utf-8") as skipped:
        def record_skip(scan):
            counts["skipped_documents"] += 1
            if scan.get("reason") == ACTIVE_SUPPLEMENT:
                skipped.write(_json(scan) + "\n")
                counts["active_supplements"] += 1

        for scan in scan_selection(selection, get_conn, service):
            emit("scan", scan)
            if scan["status"] != "eligible":
                record_skip(scan)
                continue
            pages = []
            for page in scan["pages"]:
                try:
                    draft, candidate = export_page(
                        root, scan, page, get_conn, service, recognize, red_channel=red_channel, native_text=native_text,
                    )
                    pages.append(draft)
                    counts[candidate["status"] + "_pages"] += 1
                except service.PageTextRepairError as exc:
                    candidate = {"status": "incomplete", "reason": exc.code}
                    counts["incomplete_pages"] += 1
                emit("candidate", {"doc_id": scan["doc_id"], "page_no": page, **candidate})
                if candidate.get("reason") in {ACTIVE_SUPPLEMENT, "page_repair_active_pair_changed"}:
                    pages.clear()
                    notice = {**scan, "status": "skipped", "reason": candidate["reason"]}
                    emit("candidate_document", notice)
                    record_skip(notice)
                    break
            if pages:
                documents.append({"identity": scan["identity"], "pages": pages, "confirmation_hash": None})
    _write_json(root / "manifest.json", {"schema": MANIFEST_SCHEMA, "documents": documents})
    return counts


def _review_page(root, identity, page, service):
    folder = _page_folder(root, identity["doc_id"], page["page_no"])
    if not folder.is_dir():
        raise RunError("review_package_page_missing")
    meta = _read_json((folder / "metadata.json").read_bytes())
    render = page.get("render")
    original = "sha256:" + hashlib.sha256((folder / "original.png").read_bytes()).hexdigest()
    current = (folder / "current.txt").read_bytes().decode("utf-8")
    if (not isinstance(meta, dict) or not isinstance(render, dict) or meta.get("identity") != identity
            or meta.get("page_no") != page["page_no"] or meta.get("render") != render
            or render.get("image_sha256") != original or meta.get("current_sha256") != service.text_sha256(current)):
        raise RunError("review_package_content_changed")
    confirmed = page.get("confirmed_text")
    source = page.get("source")
    if not isinstance(confirmed, str) or not confirmed.strip() or page.get("mode") not in ("insert", "replace"):
        raise RunError("confirmed_text_and_mode_required")
    if source not in ("rapidocr_candidate_verified", "pdf_native_text", "manual_transcription"):
        raise RunError("explicit_confirmed_source_required")
    candidate = (folder / "candidate.txt").read_bytes().decode("utf-8")
    candidate_sha256 = service.text_sha256(candidate)
    candidate_source = meta.get("candidate_source")
    receipt = meta.get("candidate")
    if candidate_source is None and "ocr" in meta:
        # Earlier review packages were RapidOCR only.
        candidate_source, receipt = "rapidocr_candidate_verified", meta["ocr"]
    expected_status = "complete" if candidate else "incomplete"
    if (candidate_source not in ("rapidocr_candidate_verified", "pdf_native_text")
            or not isinstance(receipt, dict) or receipt.get("status") != expected_status
            or (source != "manual_transcription" and (source != candidate_source or not candidate))
            or page.get("candidate_text") != candidate or meta.get("candidate_sha256") != candidate_sha256
            or page.get("engine_version") != receipt.get("engine_version")
            or page.get("ocr_config") != meta.get("ocr_config")):
        raise RunError("review_package_candidate_changed_or_incomplete")
    decisions = page.pop("replace_old_blocks", [])
    if not isinstance(decisions, list) or not all(isinstance(item, dict) for item in decisions):
        raise RunError("invalid_replace_old_blocks")
    decisions = [item for item in decisions if item.get("disposition")]
    if decisions:
        if page["mode"] != "replace":
            raise RunError("old_block_decisions_require_replace")
        original_blocks = {block["block_id"]: block["block_sha256"] for block in meta.get("old_body_blocks", [])}
        if any(not isinstance(item.get("block_id"), str) or item["block_id"] not in original_blocks
               or original_blocks[item["block_id"]] != item.get("block_sha256") for item in decisions):
            raise RunError("review_package_old_block_changed")
        page["replace_old_blocks"] = decisions
    page.update(candidate_source=candidate_source, candidate_sha256=candidate_sha256,
                confirmed_sha256=service.text_sha256(confirmed))


def _review_v2_page(root, approval, page, service):
    from app.services.document_distillation_scope import canonical_hash

    identity = approval["identity"]
    folder = _page_folder(root, identity["doc_id"], page["page_no"])
    meta = _read_json((folder / "metadata.json").read_bytes())
    candidate = (folder / "candidate.txt").read_text(encoding="utf-8")
    if (meta.get("identity") != identity or meta.get("page_no") != page["page_no"]
            or meta.get("render") != page.get("render")
            or meta.get("base_projection_hash") != approval["base_projection_hash"]
            or meta.get("image_layout_sha256") != canonical_hash(page.get("image_layout"))
            or meta.get("candidate_sha256") != service.text_sha256(candidate)
            or page.get("candidate_text") != candidate or page.get("candidate_sha256") != meta["candidate_sha256"]
            or meta["render"]["image_sha256"] != "sha256:" + hashlib.sha256(
                (folder / "original.png").read_bytes()).hexdigest()
            or meta.get("current_sha256") != service.text_sha256(
                (folder / "current.txt").read_text(encoding="utf-8"))):
        raise RunError("review_package_content_changed")
    if not isinstance(page.get("confirmed_text"), str):
        raise RunError("confirmed_text_and_mode_required")
    page["confirmed_sha256"] = service.text_sha256(page["confirmed_text"])


def confirm_document(path, doc_id, reviewer, get_conn, service, *, prepare_page=None, prepare_document=None):
    doc_id = _doc_id(doc_id)
    reviewer = reviewer.strip()
    if not reviewer:
        raise RunError("reviewer_required")
    # Lock against another --confirm in this package; keep the lock on the directory across atomic replacement.
    parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(parent_fd, fcntl.LOCK_EX)
        original = path.read_bytes()
        manifest = read_manifest(original)
        approval = next((doc for doc in manifest["documents"] if doc["identity"]["doc_id"] == doc_id), None)
        if approval is None:
            raise RunError("document_not_in_manifest")
        if approval.get("confirmation_hash"):
            raise RunError("document_already_confirmed")
        for page in approval["pages"]:
            if approval.get("approval_version") == "page_text_repair/v2":
                if prepare_document is None and _has_checked_text(path.parent, doc_id, page):
                    raise RunError("page_repair_checked_text_mode_required")
                _review_v2_page(path.parent, approval, page, service)
            else:
                _review_page(path.parent, approval["identity"], page, service)
            page["confirmed_by"] = reviewer
        if prepare_document is not None:
            outcome = prepare_document(approval)
            if outcome is not None:
                return outcome
        if prepare_page is not None:
            for page in approval["pages"]:
                prepare_page(approval, page)
        approval["confirmation_hash"] = service.confirmation_hash(approval)
        with read_connection(get_conn) as conn:
            outcome = service.preflight_document(conn, approval)
        if outcome.get("status") != "ready":
            raise RunError("document_preflight_not_ready")
        if path.read_bytes() != original:
            raise RunError("manifest_changed_during_confirmation")
        fd, name = tempfile.mkstemp(prefix=".manifest-", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                output.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(name, path)
            os.fsync(parent_fd)
        finally:
            Path(name).unlink(missing_ok=True)
        return {"doc_id": doc_id, "status": "confirmed", "pages": [page["page_no"] for page in approval["pages"]],
                "confirmation_hash": approval["confirmation_hash"]}
    finally:
        os.close(parent_fd)


def _has_checked_text(root, doc_id, page):
    from app.services.document_page_repair_checked_text import METHOD

    return (page.get("evidence_method") == METHOD or "checked_text" in page
            or any((_page_folder(root, doc_id, page["page_no"]) / name).exists()
                   for name in ("checked-text.json", "checked-text-r2.json")))


def _prepare_checked_text(args, get_conn, service):
    from io import BytesIO

    from PIL import Image

    from app.services.document_page_repair_checked_text import check_image, prepare_evidence
    from app.services.document_page_repair_review import ReviewError, _image_bounds

    manifest = read_manifest(args.manifest.read_bytes())
    approval = next((doc for doc in manifest["documents"] if doc["identity"]["doc_id"] == args.doc_id), None)
    if approval is None or approval.get("approval_version") != "page_text_repair/v2" or approval.get("confirmation_hash"):
        raise RunError("page_repair_checked_text_unconfirmed_v2_required")
    page = next((row for row in approval["pages"] if row["page_no"] == args.page_no), None)
    if page is None:
        raise RunError("page_repair_page_unavailable")
    folder = _page_folder(args.manifest.parent, args.doc_id, args.page_no)
    receipt = folder / "checked-text-r2.json"
    if "checked_text" in page or receipt.exists():
        raise RunError("page_repair_checked_text_already_prepared")
    _review_v2_page(args.manifest.parent, approval, page, service)
    original = folder / "original.png"
    png = original.read_bytes()
    try:
        check_image(png, page)
        with read_connection(get_conn) as conn:
            current = service.load_review_page(conn, approval["identity"], args.page_no, v2=True,
                                               checked_render=page["render"])
        if current["base_projection_hash"] != approval["base_projection_hash"]:
            raise RunError("frozen_document_projection_changed")
        evidence = {"qwen": _read_json(args.checked_qwen_receipt.read_bytes()),
                    "rapidocr": _read_json(args.whole_page_ocr.read_bytes()),
                    "old_units": current["checked_old_units"], "line_adjudications": []}
        differences, omissions, defaults = prepare_evidence({**page, "checked_text": evidence})
    except ReviewError as exc:
        raise RunError(exc.code) from exc
    evidence.update(differences=differences, omissions=omissions, adjudications=defaults)
    queue = []
    with Image.open(BytesIO(png)) as image:
        for item in [*differences, *omissions]:
            crop = None
            if item["bbox"] is not None:
                x0, y0, x1, y1 = item["bbox"]
                context = [max(0, x0 - 8), max(0, y0 - 5), min(1000, x1 + 8), min(1000, y1 + 5)]
                crop = folder / f"checked-r2-{item['id']}.png"
                image.crop(_image_bounds(image, context)).save(crop)
            queue.append({**item, "doc_id": args.doc_id, "page_no": args.page_no,
                          "crop": str(crop.resolve()) if crop else None, "original": str(original.resolve())})
    _write_json(folder / "adjudication-needed-r2.json", queue)
    with receipt.open("x", encoding="utf-8") as output:
        output.write(_json(evidence) + "\n")
    pending = len(differences) - len(defaults)
    return {"page_no": args.page_no, "differences": len(differences), "voted": len(defaults),
            "pending": pending, "missing_lines": len(omissions), "manual": pending + len(omissions),
            "status": "NEED_ADJUDICATION" if pending or omissions else "READY_FOR_DESTINATIONS"}


def _stabilize_checked_sources(evidence):
    def source_name(record, field):
        if isinstance(record, dict) and isinstance(record.get(field), str) and Path(record[field]).is_absolute():
            record[field] = Path(record[field]).name

    source_name(evidence.get("page_proof"), "path")
    for group in ("adjudications", "page_adjudications", "line_adjudications"):
        rows = evidence.get(group)
        if not isinstance(rows, list):
            continue
        for row in rows:
            basis = row.get("basis") if isinstance(row, dict) else None
            if isinstance(basis, list):
                for reference in basis:
                    source_name(reference, "crop")


def _confirm_checked_text(args, get_conn, service):
    from app.services.document_page_repair_checked_text import METHOD, SpliceReviewError, check_image, text_layout
    from app.services.document_page_repair_review import ReviewError, review_task
    from app.services.document_page_repair_whole_page import seal_approval, validate_checked_draft

    originals = {}

    def prepare(approval):
        if approval.get("approval_version") != "page_text_repair/v2":
            raise RunError("page_repair_checked_text_unconfirmed_v2_required")
        try:
            for page in approval["pages"]:
                folder = _page_folder(args.manifest.parent, args.doc_id, page["page_no"])
                page["evidence_method"] = METHOD
                page["checked_text"] = _read_json((folder / "checked-text-r2.json").read_bytes())
                _stabilize_checked_sources(page["checked_text"])
                png = (folder / "original.png").read_bytes()
                check_image(png, page)
                if page.get("coverage") != [] or page.get("body_blocks") != []:
                    try:
                        page["image_layout"] = text_layout(page)
                    except (AttributeError, KeyError, TypeError) as exc:
                        raise ReviewError("page_repair_image_coverage_incomplete") from exc
                    validate_checked_draft(page, png)
                originals[page["page_no"]] = png
            with read_connection(get_conn) as conn:
                service.freeze_checked_slices(conn, approval)
            for page in approval["pages"]:
                validate_checked_draft(page, originals[page["page_no"]])
            if service.checked_write_count(approval) == 0:
                return {"doc_id": args.doc_id, "status": "no_writes", "write_count": 0}
        except SpliceReviewError as exc:
            emit("checked_splice_rejected", {"page_no": page["page_no"], "findings": exc.findings})
            raise

    def seal(approval, page):
        task = review_task(approval["identity"], page["page_no"], page["image_layout"])
        page.update(seal_approval(task, page, approval=approval, png=originals[page["page_no"]]))

    try:
        return confirm_document(args.manifest, args.doc_id, args.reviewer, get_conn, service,
                                prepare_document=prepare, prepare_page=seal)
    except ReviewError as exc:
        raise RunError(exc.code) from exc


def run_approved(mode, manifest, get_conn, service):
    approvals = approved_documents(manifest, service)
    if mode == "rollback":
        approvals.reverse()
    successful = {
        "execute": {"activated", "already_activated", "no_writes"},
        "verify": {"verified", "already_rolled_back"},
        "rollback": {"rolled_back", "already_rolled_back", "not_activated"},
    }[mode]
    operation = getattr(service, f"{mode}_document")
    counts = Counter(unsigned_documents=len(manifest["documents"]) - len(approvals))
    failed = False
    for approval in approvals:
        doc_id = approval["identity"]["doc_id"]
        try:
            connection = read_connection(get_conn, repeatable=False) if mode == "verify" else get_conn()
            with connection as conn:
                outcome = operation(conn, approval)
        except service.PageTextRepairError as exc:
            outcome = {"status": "failed", "code": exc.code}
        except Exception as exc:
            outcome = {"status": "failed", "code": type(exc).__name__}
        emit(mode, {"doc_id": doc_id, **outcome})
        status = outcome.get("status", "unknown")
        counts[status] += 1
        if status not in successful:
            failed = True
            if mode != "verify":
                break
    emit("summary", {"mode": mode, "counts": counts, "failed": failed})
    return int(failed)


def run_round_trip(path, confirmation, get_conn, service):
    manifest = read_manifest(path.read_bytes())
    doc_id = confirmation["doc_id"]
    approval = next((doc for doc in manifest["documents"] if doc["identity"]["doc_id"] == doc_id), None)
    if (approval is None or approval.get("confirmation_hash") != confirmation["confirmation_hash"]
            or service.confirmation_hash(approval) != confirmation["confirmation_hash"]):
        raise RunError("manifest_changed_after_confirmation")
    old_pair = service._approval_pair(approval["identity"])

    def original_readback():
        with read_connection(get_conn) as conn:
            if service._pair(service._document(conn, doc_id)) != old_pair:
                raise RunError("page_repair_active_pair_changed")
            return service._readback(conn, doc_id, old_pair)[2]

    baseline = original_readback()
    activated = False
    try:
        with get_conn() as conn:
            executed = service.execute_document(conn, approval)
        emit("execute", {"doc_id": doc_id, **executed})
        activated = executed["status"] in {"activated", "already_activated"}
        if not activated:
            raise RunError("page_repair_round_trip_activation_failed")
        with read_connection(get_conn) as conn:
            verified = service.verify_document(conn, approval)
        emit("verify", {"doc_id": doc_id, **verified})
        if verified["status"] != "verified":
            raise RunError("page_repair_round_trip_readback_failed")
    finally:
        with get_conn() as conn:
            reverted = service.rollback_document(conn, approval)
        emit("rollback", {"doc_id": doc_id, **reverted})
        exact_receipt_equal = original_readback() == baseline
        emit("rollback_readback", {"doc_id": doc_id, "exact_receipt_equal": exact_receipt_equal})
        valid_status = reverted["status"] in {"rolled_back", "already_rolled_back"}
        if not exact_receipt_equal or not (valid_status or not activated and reverted["status"] == "not_activated"):
            raise RunError("page_repair_round_trip_rollback_unverified")


WHOLE_PAGE_MODELS = ("Qwen4-35B-A3B-NoThinking", "qwen3.6-35b-a3b")
WHOLE_PAGE_PROMPT = (
    "只看所附原图，逐字转写整张物理页。先左栏后右栏，保留所有标题、正文、页眉、页脚、"
    "水印可读字、数字、单位、上下标和否定词。表格使用 Markdown，逐格保留行列和脚注。"
    "看不清写【?】。不要猜测、解释或回报坐标。"
)


def _whole_page_live_readings(models, render, png, get_conn):
    from app.core.forbidden_models import ForbiddenModelError, is_forbidden_api_base, is_forbidden_model
    from app.llm.client import _chat_completions_url
    from app.services.document_distillation_scope import sha256_uri
    from app.services.llm_registry_service import ProviderNotConfigured, resolve_provider_for_exact_task_route

    if len({model.casefold() for model in models}) != 2 or any(is_forbidden_model(model) for model in models):
        raise RunError("page_repair_whole_page_independent_models_required")
    try:
        with read_connection(get_conn) as conn:
            provider = resolve_provider_for_exact_task_route(conn, task_name="general_task")
    except ForbiddenModelError as exc:
        raise RunError("page_repair_whole_page_forbidden_provider") from exc
    except ProviderNotConfigured as exc:
        raise RunError("page_repair_whole_page_provider_unconfigured") from exc
    if is_forbidden_api_base(provider.api_base):
        raise RunError("page_repair_whole_page_forbidden_provider")
    endpoint = _chat_completions_url(provider.api_base)
    image = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    message = {"role": "user", "content": [{"type": "image_url", "image_url": {"url": image}},
                                         {"type": "text", "text": WHOLE_PAGE_PROMPT}]}
    records = []
    headers = {"Authorization": "Bearer " + provider.api_key}
    with httpx.Client(headers=headers, timeout=httpx.Timeout(150, connect=12), follow_redirects=False) as client:
        for model in models:
            try:
                response = client.post(endpoint, json={"model": model, "messages": [message],
                                                      "temperature": 0, "max_tokens": 9000})
                response.raise_for_status()
                data = response.json()
                choice = data["choices"][0]
                if is_forbidden_model(data["model"]):
                    raise ValueError
                records.append({
                    "operation": "read", "requested_model": model, "prompt_sha256": sha256_uri(WHOLE_PAGE_PROMPT),
                    **{key: render[key] for key in ("source_sha256", "image_sha256", "page_no")},
                    "responses": [{"part": "page", "viewport": [0, 0, 1000, 1000],
                                   "input_image_sha256": render["image_sha256"], "http_status": response.status_code,
                                   "returned_model": data["model"], "request_id": data["id"],
                                   "finish_reason": choice["finish_reason"], "output": choice["message"]["content"],
                                   "usage": data.get("usage")}],
                })
            except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
                raise RunError("page_repair_whole_page_reader_failed") from exc
    return records


def _read_whole_page(args, get_conn, service, get_settings):
    from io import BytesIO

    from PIL import Image

    from app.services.document_distillation_scope import canonical_hash
    from app.services.document_page_repair_review import (
        VERSION, ReviewError, _image_bounds, image_regions, review_task,
    )
    from app.services.document_page_repair_whole_page import (
        analyze, preserved_table_boxes, seal_approval, validate_reader_receipts,
    )

    manifest = read_manifest(args.manifest.read_bytes())
    approval = next((doc for doc in manifest["documents"] if doc["identity"]["doc_id"] == args.doc_id), None)
    if approval is None or approval.get("approval_version") != VERSION:
        raise RunError("page_repair_whole_page_v2_manifest_required")
    page = next((row for row in approval["pages"] if row["page_no"] == args.page_no), None)
    if page is None or (args.reviewer and (len(approval["pages"]) != 1 or approval.get("confirmation_hash"))):
        raise RunError("page_repair_whole_page_unconfirmed_single_page_required")
    if _has_checked_text(args.manifest.parent, args.doc_id, page):
        raise RunError("page_repair_checked_text_mode_required")
    _review_v2_page(args.manifest.parent, approval, page, service)
    folder = _page_folder(args.manifest.parent, args.doc_id, args.page_no)
    png = (folder / "original.png").read_bytes()
    metadata = _read_json((folder / "metadata.json").read_bytes())
    layout, _ = image_regions(png)
    if layout != page["image_layout"] or layout["image_sha256"] != page["render"]["image_sha256"]:
        raise RunError("page_repair_image_layout_changed")
    args.output_dir.mkdir(parents=True, mode=0o700)
    render = page["render"]
    try:
        if args.whole_page_receipts:
            records = [_read_json(path.read_bytes()) for path in args.whole_page_receipts]
        else:
            records = _whole_page_live_readings(args.whole_page_models or WHOLE_PAGE_MODELS, render, png, get_conn)
        first, second = validate_reader_receipts(records, render)
        for phase, record in zip(("first", "second"), records):
            _write_json(args.output_dir / f"{phase}.json", record)
        if args.whole_page_ocr:
            ocr = _read_json(args.whole_page_ocr.read_bytes())
        else:
            settings = get_settings()
            endpoint, token = adapter_connection(settings, args.adapter_url)
            with httpx.Client(timeout=settings.vlm_ocr_timeout_seconds, trust_env=False, follow_redirects=False) as client:
                ocr = request_candidate(client, endpoint, token, png, red_channel=False, include_lines=True)
            ocr["render"] = render
        if ocr.get("status") != "complete" or ocr.get("render") != render:
            raise RunError("page_repair_whole_page_ocr_receipt_invalid")
        _write_json(args.output_dir / "rapidocr.json", ocr)
        table_boxes = preserved_table_boxes(metadata.get("current_units", {}), first, second)
        result = analyze(layout, ocr.get("lines"), first, second, png=png, protected_table_boxes=table_boxes)
        result.update(render=render, reader_sha256s=[canonical_hash(record) for record in records],
                      rapidocr_sha256=canonical_hash(ocr))
        manual = [point for point in result["points"] if point["reasons"]]
        with Image.open(BytesIO(png)) as original:
            for index, point in enumerate(manual, 1):
                filename = f"review-{index:03d}.png"
                x0, y0, x1, y1 = point["bbox"]
                context = [max(0, x0 - 8), max(0, y0 - 5), min(1000, x1 + 8), min(1000, y1 + 5)]
                original.crop(_image_bounds(original, context)).save(args.output_dir / filename)
                point["crop"] = filename
        _write_json(args.output_dir / "coverage.json", result)
        summary = {"page_no": args.page_no, "auto": len(result["points"]) - len(manual), "manual": len(manual),
                   "status": "needs_manual_review" if manual else "coverage_proven"}
        if args.reviewer and not manual:
            task = review_task(approval["identity"], page["page_no"], layout)
            frozen = canonical_hash({**page, "confirmed_by": args.reviewer.strip()})

            def attach_proof(locked_approval, locked_page):
                if (locked_approval["identity"] != approval["identity"]
                        or locked_approval["base_projection_hash"] != approval["base_projection_hash"]
                        or canonical_hash(locked_page) != frozen):
                    raise RunError("manifest_changed_during_confirmation")
                locked_page.update(seal_approval(task, locked_page, records, approval=locked_approval,
                                                 png=png, ocr_lines=ocr["lines"], protected_table_boxes=table_boxes))

            summary["confirmation"] = confirm_document(args.manifest, args.doc_id, args.reviewer,
                                                        get_conn, service, prepare_page=attach_proof)
            summary["status"] = "confirmed"
    except ReviewError as exc:
        raise RunError(exc.code) from exc
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_mutually_exclusive_group(required=True)
    for flag in ("scan", "candidates", "read-whole-page", "prepare-checked-text", "confirm-checked-text",
                 "confirm", "execute", "verify", "rollback"):
        modes.add_argument(f"--{flag}", dest="mode", action="store_const", const=flag)
    parser.add_argument("--selection", type=Path, help="疑页 CSV 或 --scan 的 JSONL")
    parser.add_argument("--output-dir", type=Path, help="新建的候选包目录")
    parser.add_argument("--manifest", type=Path, help="候选包中的 manifest.json")
    parser.add_argument("--doc-id", help="此次核对完成的文档 ID")
    parser.add_argument("--reviewer", help="核对人")
    parser.add_argument("--color", action="store_true", help="用彩色图识别，默认从彩色原图取红通道识别")
    parser.add_argument("--v2", action="store_true", help="按原图区域和独立读数核对整页")
    parser.add_argument("--native-text", action="store_true", help="提取可信原生文字层作为候选")
    parser.add_argument("--adapter-url", help=f"仅开发覆盖，认证使用 {ADAPTER_DEV_TOKEN}")
    parser.add_argument("--page-no", type=int, help="读图核对的物理页")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--whole-page-receipts", nargs=2, type=Path, metavar=("FIRST", "SECOND"),
                        help="重放两份独立的整页读图封存回执")
    inputs.add_argument("--whole-page-models", nargs=2, metavar=("FIRST", "SECOND"),
                        help="分别采集两份独立的整页转写")
    parser.add_argument("--whole-page-ocr", type=Path, help="重放同一原图的 RapidOCR 行回执")
    parser.add_argument("--checked-qwen-receipt", type=Path, help="核对稿用同一原图的 Qwen4 免费模型回执")
    parser.add_argument("--round-trip", action="store_true", help="签署后执行、验证、撤回，并核对撤回读回")
    args = parser.parse_args(argv)
    selection_mode = args.mode in {"scan", "candidates"}
    if args.v2 and not selection_mode:
        parser.error("--v2 用于 --scan 和 --candidates，审批和执行从回执识别版本")
    if selection_mode and (not args.selection or args.manifest):
        parser.error("--scan 和 --candidates 需要 --selection")
    if not selection_mode and (args.selection or not args.manifest):
        parser.error(f"--{args.mode} 需要 --manifest")
    if args.round_trip and (args.mode != "read-whole-page" or not args.reviewer):
        parser.error("--round-trip 需要 --read-whole-page 和 --reviewer")
    if args.mode == "read-whole-page":
        if not args.doc_id or not args.page_no or args.page_no < 1:
            parser.error("整页核对需要 --doc-id 和 --page-no")
        if args.reviewer and (args.whole_page_receipts or args.whole_page_ocr or args.adapter_url):
            parser.error("签署整页草稿需要当次采集的独立模型回执与已配置的内部 OCR 服务")
        if args.whole_page_ocr and args.adapter_url:
            parser.error("整页核对每次只使用一个 RapidOCR 来源")
    elif args.mode == "prepare-checked-text":
        if not (args.doc_id and args.page_no and args.page_no > 0 and args.checked_qwen_receipt
                and args.whole_page_ocr) or args.whole_page_receipts or args.whole_page_models:
            parser.error("准备核对稿需要文档、页号、Qwen4 回执及 RapidOCR 行回执")
    elif args.whole_page_receipts or args.whole_page_models or args.whole_page_ocr or args.page_no is not None:
        parser.error("整页读图参数需要 --read-whole-page 或 --prepare-checked-text")
    if args.checked_qwen_receipt and args.mode != "prepare-checked-text":
        parser.error("--checked-qwen-receipt 用于 --prepare-checked-text")
    if (args.mode in {"candidates", "read-whole-page"}) != bool(args.output_dir):
        parser.error("--candidates 和 --read-whole-page 需要 --output-dir")
    if args.mode != "candidates" and (args.color or args.native_text):
        parser.error("--color 和 --native-text 用于 --candidates")
    if args.mode not in {"candidates", "read-whole-page"} and args.adapter_url:
        parser.error("--adapter-url 用于 --candidates 和 --read-whole-page")
    if args.native_text and (args.color or args.adapter_url):
        parser.error("--native-text 提取原生文字层，--color 和 --adapter-url 用于 RapidOCR")
    confirm_modes = {"confirm", "confirm-checked-text"}
    if (args.mode in confirm_modes and not (args.doc_id and args.reviewer)
            or args.mode not in {*confirm_modes, "read-whole-page"} and args.reviewer
            or args.mode not in {*confirm_modes, "read-whole-page", "prepare-checked-text"} and args.doc_id):
        parser.error("确认需要 --doc-id 和 --reviewer")

    from app.core.config import get_settings
    from app.core.database import get_conn
    from app.services import document_page_text_repair_service as service

    try:
        if args.mode == "confirm":
            emit("confirm", confirm_document(args.manifest, args.doc_id, args.reviewer, get_conn, service))
        elif args.mode == "prepare-checked-text":
            emit("prepare_checked_text", _prepare_checked_text(args, get_conn, service))
        elif args.mode == "confirm-checked-text":
            emit("confirm_checked_text", _confirm_checked_text(args, get_conn, service))
        elif args.mode == "read-whole-page":
            result = _read_whole_page(args, get_conn, service, get_settings)
            emit("read_whole_page", result)
            if args.round_trip:
                if result["status"] != "confirmed":
                    raise RunError("page_repair_whole_page_needs_adjudication")
                run_round_trip(args.manifest, result["confirmation"], get_conn, service)
        elif not selection_mode:
            return run_approved(args.mode, read_manifest(args.manifest.read_bytes()), get_conn, service)
        else:
            selection = read_selection(args.selection)
            if args.mode == "scan":
                counts = Counter()
                for outcome in scan_selection(selection, get_conn, service, v2=args.v2):
                    emit("scan", outcome)
                    counts[outcome["status"]] += 1
                    if outcome.get("reason") == ACTIVE_SUPPLEMENT:
                        counts["active_supplements"] += 1
            elif args.native_text:
                counts = build_candidates(
                    args.output_dir, selection, get_conn, service, None, red_channel=False, native_text=True, v2=args.v2,
                )
            else:
                settings = get_settings()
                endpoint, token = adapter_connection(settings, args.adapter_url)
                red_channel = not args.color
                with httpx.Client(timeout=settings.vlm_ocr_timeout_seconds, trust_env=False, follow_redirects=False) as client:
                    def recognize(png):
                        return request_candidate(client, endpoint, token, png, red_channel=red_channel, include_lines=args.v2)

                    counts = build_candidates(
                        args.output_dir, selection, get_conn, service, recognize, red_channel=red_channel, v2=args.v2,
                    )
            emit("summary", {"mode": args.mode, "counts": counts})
    except (RunError, service.PageTextRepairError) as exc:
        emit("error", {"mode": args.mode, "code": getattr(exc, "code", str(exc))})
        return 1
    except (OSError, UnicodeError, csv.Error) as exc:
        emit("error", {"mode": args.mode, "code": type(exc).__name__})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
