"""Seal and reload the locally validated whole-page proof."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import tempfile

from app.services.document_distillation_scope import canonical_hash, canonical_json, sha256_uri

VERSION = "page_image_session/v1"


def _root():
    from app.core.config import get_settings

    return (get_settings().storage_root / "page-repair-review").resolve()


def _signature(body):
    from app.services.knowledge_source_projection_service import _receipt_seal_secret

    return hmac.new(_receipt_seal_secret(), VERSION.encode() + b"\0" + canonical_json(body).encode(),
                    hashlib.sha256).hexdigest()


def _save_record(body):
    record = {**body, "seal": _signature(body)}
    digest = canonical_hash(record)
    root = _root() / "records"
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    path = root / f"{digest[7:]}.json"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root) as staged:
        staged.write(canonical_json(record))
        staged.flush()
        os.fchmod(staged.fileno(), 0o400)
        os.fsync(staged.fileno())
        try:
            os.link(staged.name, path)
        except FileExistsError:
            if path.read_text(encoding="utf-8") != canonical_json(record):
                from app.services.document_page_repair_review import ReviewError

                raise ReviewError("page_repair_reading_record_changed")
    return digest


def _load_record(digest):
    from app.services.document_page_repair_review import HASH, ReviewError

    if not isinstance(digest, str) or not HASH.fullmatch(digest):
        raise ReviewError("page_repair_reading_record_required")
    try:
        path = _root() / "records" / f"{digest[7:]}.json"
        if path.is_symlink():
            raise ValueError
        record = json.loads(path.read_bytes())
        if canonical_hash(record) != digest:
            raise ValueError
        seal = record.pop("seal")
        if (not isinstance(seal, str) or not hmac.compare_digest(seal, _signature(record))
                or record["version"] != VERSION or sha256_uri(record["raw_output"]) != record["output_sha256"]):
            raise ValueError
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ReviewError("page_repair_reading_record_changed") from exc
    return record
