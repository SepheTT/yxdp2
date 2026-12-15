#!/usr/bin/env python3
"""核对并修复同一 PDF 的指定物理页正文。

    python scripts/ops/repair_document_page_text.py --scan --selection 疑页.csv > scan.jsonl
    python scripts/ops/repair_document_page_text.py --candidates --selection scan.jsonl --output-dir review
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
--execute、--verify、--rollback 使用清单中已确认的文档。发布失败即停，同一清单可续跑。
遇到已回退的文档时执行也会停止。复查后可另建后续批次清单，保留原清单供核验。
执行和回退状态从数据库读取。保留该份清单以核验或退回发布前的一对活动版本。

容器部署时，把同一版本的脚本和清单复制进后端容器，用其现有数据库、文件存储及 OCR
adapter 配置运行。把候选包留在持久化的受限目录。

    docker exec -w /app -e PYTHONPATH=/app <backend-container> python /tmp/repair_document_page_text.py --help
"""
from __future__ import annotations

import argparse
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
from contextlib import contextmanager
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
            if doc_id in result:
                previous = result[doc_id]
                if any(previous.get(key) != entry.get(key) for key in ("identity", "status", "reason")):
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


def scan_selection(selection, get_conn, service):
    for selected in selection:
        doc_id, pages = selected["doc_id"], selected["pages"]
        if selected.get("status") == "skipped":
            yield selected
            continue
        try:
            with read_connection(get_conn) as conn:
                outcome = service.scan_document(conn, doc_id)
            if outcome["status"] == "eligible":
                if selected.get("identity") and outcome["identity"] != selected["identity"]:
                    raise RunError("frozen_document_identity_changed")
                if pages[-1] > outcome["page_count"]:
                    raise RunError("page_out_of_range")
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


def request_candidate(client, endpoint, token, png, *, red_channel):
    def incomplete(reason):
        return {"status": "incomplete", "reason": reason}

    try:
        response = client.post(
            endpoint, content=png, params={"red_channel": str(red_channel).lower()},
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
            return {"status": "complete", "text": text, "engine_version": version}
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


def build_candidates(root, selection, get_conn, service, recognize, *, red_channel, native_text=False):
    root.mkdir(mode=0o700)
    documents = []
    counts = Counter()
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


def confirm_document(path, doc_id, reviewer, get_conn, service):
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
            _review_page(path.parent, approval["identity"], page, service)
            page["confirmed_by"] = reviewer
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


def run_approved(mode, manifest, get_conn, service):
    approvals = approved_documents(manifest, service)
    if mode == "rollback":
        approvals.reverse()
    successful = {
        "execute": {"activated", "already_activated"},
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_mutually_exclusive_group(required=True)
    for flag in ("scan", "candidates", "confirm", "execute", "verify", "rollback"):
        modes.add_argument(f"--{flag}", dest="mode", action="store_const", const=flag)
    parser.add_argument("--selection", type=Path, help="疑页 CSV 或 --scan 的 JSONL")
    parser.add_argument("--output-dir", type=Path, help="新建的候选包目录")
    parser.add_argument("--manifest", type=Path, help="候选包中的 manifest.json")
    parser.add_argument("--doc-id", help="此次核对完成的文档 ID")
    parser.add_argument("--reviewer", help="核对人")
    parser.add_argument("--color", action="store_true", help="用彩色图识别，默认从彩色原图取红通道识别")
    parser.add_argument("--native-text", action="store_true", help="提取可信原生文字层作为候选")
    parser.add_argument("--adapter-url", help=f"仅开发覆盖，认证使用 {ADAPTER_DEV_TOKEN}")
    args = parser.parse_args(argv)
    selection_mode = args.mode in {"scan", "candidates"}
    if selection_mode and (not args.selection or args.manifest):
        parser.error("--scan 和 --candidates 需要 --selection")
    if not selection_mode and (args.selection or not args.manifest):
        parser.error(f"--{args.mode} 需要 --manifest")
    if (args.mode == "candidates") != bool(args.output_dir):
        parser.error("只有 --candidates 需要 --output-dir")
    if args.mode != "candidates" and (args.color or args.adapter_url or args.native_text):
        parser.error("--color、--adapter-url 和 --native-text 用于 --candidates")
    if args.native_text and (args.color or args.adapter_url):
        parser.error("--native-text 提取原生文字层，--color 和 --adapter-url 用于 RapidOCR")
    if (args.mode == "confirm" and not (args.doc_id and args.reviewer)
            or args.mode != "confirm" and (args.doc_id or args.reviewer)):
        parser.error("只有 --confirm 需要 --doc-id 和 --reviewer")

    from app.core.config import get_settings
    from app.core.database import get_conn
    from app.services import document_page_text_repair_service as service

    try:
        if args.mode == "confirm":
            emit("confirm", confirm_document(args.manifest, args.doc_id, args.reviewer, get_conn, service))
        elif not selection_mode:
            return run_approved(args.mode, read_manifest(args.manifest.read_bytes()), get_conn, service)
        else:
            selection = read_selection(args.selection)
            if args.mode == "scan":
                counts = Counter()
                for outcome in scan_selection(selection, get_conn, service):
                    emit("scan", outcome)
                    counts[outcome["status"]] += 1
                    if outcome.get("reason") == ACTIVE_SUPPLEMENT:
                        counts["active_supplements"] += 1
            elif args.native_text:
                counts = build_candidates(
                    args.output_dir, selection, get_conn, service, None, red_channel=False, native_text=True,
                )
            else:
                settings = get_settings()
                endpoint, token = adapter_connection(settings, args.adapter_url)
                red_channel = not args.color
                with httpx.Client(timeout=settings.vlm_ocr_timeout_seconds, trust_env=False, follow_redirects=False) as client:
                    def recognize(png):
                        return request_candidate(client, endpoint, token, png, red_channel=red_channel)

                    counts = build_candidates(
                        args.output_dir, selection, get_conn, service, recognize, red_channel=red_channel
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
