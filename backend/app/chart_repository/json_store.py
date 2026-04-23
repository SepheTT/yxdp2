from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from app.chart_repository.schema import SCHEMA_VERSION, ensure_schema_version


class ChartAssetsJsonStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    @classmethod
    def for_storage_file(cls, *, storage_root: Path, storage_file_id: str) -> "ChartAssetsJsonStore":
        return cls(Path(storage_root) / "chart_assets" / storage_file_id)

    def write_bundle(
        self,
        *,
        source_file: dict[str, Any],
        pages: Iterable[dict[str, Any]],
        documents: Iterable[dict[str, Any]],
        sections: Iterable[dict[str, Any]],
        subtype_audits: Iterable[dict[str, Any]],
    ) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self._write_json(self.root / "source_file.json", ensure_schema_version(source_file))
        for page in pages:
            page_id = str(page.get("pdf_page_id") or "")
            self._write_json(self.root / "pages" / f"{page_id}.json", ensure_schema_version(page))
        for document in documents:
            document_id = str(document.get("chart_document_id") or "")
            payload = ensure_schema_version(document)
            payload.pop("subtype_audit", None)
            self._write_json(self.root / "documents" / f"{document_id}.json", payload)
        for section in sections:
            section_id = str(section.get("chart_section_id") or "")
            self._write_json(self.root / "sections" / f"{section_id}.json", ensure_schema_version(section))
        for audit in subtype_audits:
            document_id = str(audit.get("chart_document_id") or "")
            self._write_json(
                self.root / "subtype_audit" / f"{document_id}.json",
                ensure_schema_version(audit),
            )

    def load_json(self, relative_path: str) -> dict[str, Any]:
        path = self.root / relative_path
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(f"unsupported schema_version for {path}")
        return payload

    def _write_json(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
