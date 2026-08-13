from __future__ import annotations

import hashlib
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


NATIVE_DOCUMENT_PACKET_SCHEMA = "native_document_packet/v1"


def sha256_uri(value: bytes | str) -> str:
    data = value if isinstance(value, bytes) else value.encode("utf-8")
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _stable_id(prefix: str, value: str) -> str:
    return f"{prefix}_{hashlib.sha256(value.encode('utf-8')).hexdigest()[:24]}"


def _literal_text(value: Any) -> str:
    return str(value or "").replace("\r\n", "\n").replace("\r", "\n")


class NativePartition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    partition_index: int = 1
    label: str = "document"
    text_hash: str


class NativeUnit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit_id: str
    structural_path: str
    parent_path: str | None = None
    kind: Literal[
        "heading",
        "paragraph",
        "list",
        "list_item",
        "table",
        "table_cell",
        "block_quote",
        "code_block",
        "rule",
        "note",
        "asset_ref",
    ]
    logical_partition: int = 1
    order_index: int
    text: str = ""
    text_hash: str
    emits_text: bool = False
    serialized_char_start: int | None = None
    serialized_char_end: int | None = None
    child_paths: list[str] = Field(default_factory=list)
    list_marker: Literal["ordered", "unordered", "task"] | None = None
    list_start: int | None = None
    marker_label: str | None = None
    checked: bool | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class NativeGridSlot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slot: Literal["origin", "covered"]
    cell_path: str | None = None
    origin_cell_path: str | None = None
    rowspan: int | None = None
    colspan: int | None = None


class NativeCell(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cell_path: str
    child_block_paths: list[str] = Field(default_factory=list)


class NativeTable(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_path: str
    logical_partition: int = 1
    header_rows: int = 0
    kind: Literal["data", "layout"] = "data"
    structure_status: Literal["structured", "needs_human_review", "parse_failed"] = "structured"
    grid: list[list[NativeGridSlot]] = Field(default_factory=list)
    cells: list[NativeCell] = Field(default_factory=list)


class NativeNote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note_path: str
    unit_id: str
    note_id: str
    kind: Literal["footnote", "endnote"]


class NativeAsset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: str
    sha256: str
    media_type: str
    byte_length: int
    origin_part: str


class NativeDocumentPacket(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["native_document_packet/v1"] = NATIVE_DOCUMENT_PACKET_SCHEMA
    parser_backend: str
    source_file_sha256: str
    source_format: str
    page_semantics: Literal["logical_partition"] = "logical_partition"
    partitions: list[NativePartition]
    units: list[NativeUnit]
    tables: list[NativeTable] = Field(default_factory=list)
    notes: list[NativeNote] = Field(default_factory=list)
    assets: list[NativeAsset] = Field(default_factory=list)
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    serialized_text: str


def _inline_text(items: Any) -> tuple[str, dict[str, list[Any]]]:
    parts: list[str] = []
    metadata: dict[str, list[Any]] = {"links": [], "note_refs": [], "asset_refs": []}
    for inline in list(items or []):
        kind = str(getattr(inline, "kind", "") or "")
        if kind == "text":
            parts.append(_literal_text(getattr(inline, "text", "")))
        elif kind == "link":
            visible, nested = _inline_text(getattr(inline, "content", None))
            parts.append(visible)
            target = getattr(inline, "target", None)
            if target is not None:
                metadata["links"].append(
                    {"kind": str(getattr(target, "kind", "")), "value": str(getattr(target, "value", ""))}
                )
            for key, values in nested.items():
                metadata[key].extend(values)
        elif kind == "image":
            parts.append(_literal_text(getattr(inline, "alt", "")))
            source = getattr(inline, "source", None)
            metadata["asset_refs"].append(
                {
                    "kind": str(getattr(source, "kind", "") or "unavailable"),
                    "asset_id": getattr(source, "asset_id", None),
                    "url": str(getattr(source, "url", "") or ""),
                }
            )
        elif kind == "note_ref":
            metadata["note_refs"].append(str(getattr(inline, "note_id", "") or ""))
        elif kind == "line_break":
            parts.append("\n")
        # anchors are deliberately zero-width.
    return "".join(parts), {key: value for key, value in metadata.items() if value}


class _PacketBuilder:
    def __init__(self, *, parser_version: str, source_bytes: bytes, source_format: str) -> None:
        self.parser_version = parser_version
        self.source_bytes = source_bytes
        self.source_file_sha256 = sha256_uri(source_bytes)
        self.source_format = source_format
        self.units: list[dict[str, Any]] = []
        self.tables: list[dict[str, Any]] = []
        self.notes: list[dict[str, Any]] = []
        self.assets: list[dict[str, Any]] = []
        self.warnings: list[dict[str, Any]] = []
        self.output = ""

    def _add_unit(
        self,
        *,
        path: str,
        parent_path: str | None,
        kind: str,
        text: str = "",
        emits_text: bool = False,
        child_paths: list[str] | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        unit = {
            # Structural paths repeat across files (for example every document
            # has ``/blocks/0``).  Bind the ID to the immutable source hash so
            # two documents can never project the same canonical block ID.
            "unit_id": _stable_id("nunit", f"{self.source_file_sha256}|{path}"),
            "structural_path": path,
            "parent_path": parent_path,
            "kind": kind,
            "logical_partition": 1,
            "order_index": len(self.units) + 1,
            "text": _literal_text(text),
            "text_hash": sha256_uri(_literal_text(text)),
            "emits_text": bool(emits_text and text),
            "serialized_char_start": None,
            "serialized_char_end": None,
            "child_paths": list(child_paths or []),
            "list_marker": None,
            "list_start": None,
            "marker_label": None,
            "checked": None,
            "metadata": {},
        }
        unit.update(extra)
        self.units.append(unit)
        return unit

    def _emit(self, unit: dict[str, Any], text: str, separator: str) -> None:
        if not text:
            return
        if self.output:
            self.output += separator
        start = len(self.output)
        self.output += text
        unit["serialized_char_start"] = start
        unit["serialized_char_end"] = len(self.output)

    def _block_text(self, block: Any) -> str:
        kind = str(getattr(block, "kind", "") or "")
        if kind in {"heading", "paragraph"}:
            return _inline_text(getattr(block, "content", None))[0]
        if kind == "code_block":
            return _literal_text(getattr(block, "text", ""))
        if kind == "block_quote":
            return "\n".join(filter(None, (self._block_text(item) for item in list(getattr(block, "blocks", None) or []))))
        if kind == "list":
            list_value = getattr(block, "list", None)
            return "\n".join(
                self._list_item_text(list_value, item, index)
                for index, item in enumerate(list(getattr(list_value, "items", None) or []))
            )
        if kind == "table":
            return self._table_text(getattr(block, "table", None))
        return ""

    def _list_prefix(self, list_value: Any, item: Any, index: int) -> str:
        checked = getattr(item, "checked", None)
        if checked is not None:
            return "- [x]" if checked else "- [ ]"
        marker_label = _literal_text(getattr(item, "marker_label", "")).strip()
        if marker_label:
            return marker_label
        marker = str(getattr(list_value, "marker", "bullet") or "bullet")
        if marker == "bullet":
            return "-"
        return f"{int(getattr(list_value, 'start', 1) or 1) + index}."

    def _list_item_text(self, list_value: Any, item: Any, index: int) -> str:
        body = "\n".join(filter(None, (self._block_text(block) for block in list(getattr(item, "blocks", None) or []))))
        prefix = self._list_prefix(list_value, item, index)
        return f"{prefix} {body}".rstrip()

    def _table_text(self, table: Any) -> str:
        rows: list[str] = []
        for row in list(getattr(table, "grid", None) or []):
            values: list[str] = []
            for slot in list(row or []):
                if str(getattr(slot, "kind", "")) != "origin":
                    values.append("")
                    continue
                cell = getattr(slot, "cell", None)
                values.append(
                    "\n".join(filter(None, (self._block_text(block) for block in list(getattr(cell, "blocks", None) or []))))
                )
            rows.append("\t".join(values).rstrip("\t"))
        return "\n".join(rows)

    def _walk_blocks(self, blocks: Any, *, parent_path: str, owned: bool, separator: str) -> None:
        for index, block in enumerate(list(blocks or [])):
            self._walk_block(block, path=f"{parent_path}/{index}", parent_path=parent_path, owned=owned, separator=separator)

    def _walk_block(self, block: Any, *, path: str, parent_path: str, owned: bool, separator: str) -> None:
        kind = str(getattr(block, "kind", "") or "")
        if kind in {"heading", "paragraph"}:
            text, metadata = _inline_text(getattr(block, "content", None))
            unit = self._add_unit(
                path=path,
                parent_path=parent_path,
                kind=kind,
                text=text,
                emits_text=not owned,
                metadata={
                    **metadata,
                    **({"level": int(getattr(block, "level", 0) or 0)} if kind == "heading" else {}),
                    **({"anchor": str(getattr(block, "anchor", ""))} if getattr(block, "anchor", None) else {}),
                },
            )
            if not owned:
                self._emit(unit, text, separator)
            return
        if kind == "code_block":
            text = _literal_text(getattr(block, "text", ""))
            unit = self._add_unit(
                path=path,
                parent_path=parent_path,
                kind=kind,
                text=text,
                emits_text=not owned,
                metadata={"lang": str(getattr(block, "lang", "") or "")},
            )
            if not owned:
                self._emit(unit, text, separator)
            return
        if kind == "list":
            list_value = getattr(block, "list", None)
            items = list(getattr(list_value, "items", None) or [])
            child_paths = [f"{path}/items/{index}" for index in range(len(items))]
            marker = str(getattr(list_value, "marker", "bullet") or "bullet")
            self._add_unit(path=path, parent_path=parent_path, kind="list", child_paths=child_paths)
            for index, item in enumerate(items):
                item_path = child_paths[index]
                text = self._list_item_text(list_value, item, index)
                checked = getattr(item, "checked", None)
                unit = self._add_unit(
                    path=item_path,
                    parent_path=path,
                    kind="list_item",
                    text=text,
                    emits_text=not owned,
                    child_paths=[f"{item_path}/blocks/{block_index}" for block_index, _ in enumerate(list(getattr(item, "blocks", None) or []))],
                    list_marker="task" if checked is not None else "unordered" if marker == "bullet" else "ordered",
                    list_start=int(getattr(list_value, "start", 1) or 1),
                    marker_label=str(getattr(item, "marker_label", "") or "") or None,
                    checked=checked,
                )
                if not owned:
                    self._emit(unit, text, separator if index == 0 else "\n")
                self._walk_blocks(
                    getattr(item, "blocks", None),
                    parent_path=f"{item_path}/blocks",
                    owned=True,
                    separator="\n",
                )
            return
        if kind == "table":
            self._walk_table(getattr(block, "table", None), path=path, parent_path=parent_path, owned=owned, separator=separator)
            return
        if kind == "block_quote":
            children = list(getattr(block, "blocks", None) or [])
            self._add_unit(
                path=path,
                parent_path=parent_path,
                kind="block_quote",
                child_paths=[f"{path}/blocks/{index}" for index in range(len(children))],
            )
            self._walk_blocks(children, parent_path=f"{path}/blocks", owned=owned, separator=separator)
            return
        self._add_unit(path=path, parent_path=parent_path, kind="rule", text="", emits_text=False)
        self.warnings.append(
            {
                "code": "unsupported_block_kind",
                "structural_path": path,
                "source_kind": kind or "unknown",
            }
        )

    def _walk_table(self, table: Any, *, path: str, parent_path: str, owned: bool, separator: str) -> None:
        grid = list(getattr(table, "grid", None) or [])
        origin_paths: dict[tuple[int, int], str] = {}
        packet_grid: list[list[dict[str, Any]]] = []
        packet_cells: list[dict[str, Any]] = []
        self._add_unit(path=path, parent_path=parent_path, kind="table")
        for row_index, row in enumerate(grid):
            packet_row: list[dict[str, Any]] = []
            for column_index, slot in enumerate(list(row or [])):
                if str(getattr(slot, "kind", "")) == "covered":
                    origin = (int(getattr(slot, "origin_row", 0) or 0), int(getattr(slot, "origin_col", 0) or 0))
                    packet_row.append({"slot": "covered", "origin_cell_path": origin_paths.get(origin) or f"{path}/cells/{origin[0]}/{origin[1]}"})
                    continue
                cell = getattr(slot, "cell", None)
                cell_path = f"{path}/cells/{row_index}/{column_index}"
                origin_paths[(row_index, column_index)] = cell_path
                children = list(getattr(cell, "blocks", None) or [])
                text = "\n".join(filter(None, (self._block_text(block) for block in children)))
                unit = self._add_unit(
                    path=cell_path,
                    parent_path=path,
                    kind="table_cell",
                    text=text,
                    emits_text=not owned,
                    child_paths=[f"{cell_path}/blocks/{index}" for index in range(len(children))],
                    metadata={"row_index": row_index, "column_index": column_index},
                )
                if not owned:
                    cell_separator = separator if row_index == 0 and column_index == 0 else "\n" if column_index == 0 else "\t"
                    self._emit(unit, text, cell_separator)
                self._walk_blocks(children, parent_path=f"{cell_path}/blocks", owned=True, separator="\n")
                packet_cells.append({"cell_path": cell_path, "child_block_paths": unit["child_paths"]})
                packet_row.append(
                    {
                        "slot": "origin",
                        "cell_path": cell_path,
                        "rowspan": int(getattr(cell, "row_span", 1) or 1),
                        "colspan": int(getattr(cell, "col_span", 1) or 1),
                    }
                )
            packet_grid.append(packet_row)
        self.tables.append(
            {
                "table_path": path,
                "logical_partition": 1,
                "header_rows": int(getattr(table, "header_rows", 0) or 0),
                "kind": str(getattr(table, "kind", "data") or "data"),
                "structure_status": "structured",
                "grid": packet_grid,
                "cells": packet_cells,
            }
        )

    def build(self, document: Any) -> NativeDocumentPacket:
        self._walk_blocks(getattr(document, "blocks", None), parent_path="/blocks", owned=False, separator="\n\n")
        for index, note in enumerate(list(getattr(document, "notes", None) or [])):
            path = f"/notes/{index}"
            children = list(getattr(note, "blocks", None) or [])
            text = "\n".join(filter(None, (self._block_text(block) for block in children)))
            unit = self._add_unit(
                path=path,
                parent_path="/notes",
                kind="note",
                text=text,
                emits_text=True,
                child_paths=[f"{path}/blocks/{block_index}" for block_index in range(len(children))],
                metadata={"note_id": str(getattr(note, "id", "") or "")},
            )
            self._emit(unit, text, "\n\n[Note]\n")
            self._walk_blocks(children, parent_path=f"{path}/blocks", owned=True, separator="\n")
            self.notes.append(
                {
                    "note_path": path,
                    "unit_id": unit["unit_id"],
                    "note_id": str(getattr(note, "id", "") or ""),
                    "kind": str(getattr(note, "kind", "footnote") or "footnote"),
                }
            )
        for asset in list(getattr(document, "assets", None) or []):
            data = bytes(getattr(asset, "data", b"") or b"")
            asset_id = int(getattr(asset, "id", len(self.assets)) or 0)
            self.assets.append(
                {
                    "asset_id": f"asset:{asset_id}",
                    "sha256": sha256_uri(data),
                    "media_type": str(getattr(asset, "media_type", "application/octet-stream") or "application/octet-stream"),
                    "byte_length": len(data),
                    "origin_part": str(getattr(asset, "origin_part", "") or ""),
                }
            )
        return NativeDocumentPacket.model_validate(
            {
                "parser_backend": f"anydoc/{self.parser_version}",
                "source_file_sha256": sha256_uri(self.source_bytes),
                "source_format": self.source_format,
                "partitions": [{"partition_index": 1, "label": "document", "text_hash": sha256_uri(self.output)}],
                "units": self.units,
                "tables": self.tables,
                "notes": self.notes,
                "assets": self.assets,
                "warnings": self.warnings,
                "serialized_text": self.output,
            }
        )


def build_native_document_packet(
    document: Any,
    *,
    parser_version: str,
    source_bytes: bytes,
    source_format: str,
) -> NativeDocumentPacket:
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", parser_version):
        raise ValueError("parser_version must be an explicit numeric release")
    return _PacketBuilder(
        parser_version=parser_version,
        source_bytes=source_bytes,
        source_format=source_format,
    ).build(document)
