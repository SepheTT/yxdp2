#!/usr/bin/env python3
"""Build the PPI-Single agent skill SQLite knowledge base.

The source of truth is the existing distilled JSON assets under the legacy
PPI table-batch method package. This script only copies distilled facts and
their cited source snippets into a compact read-only SQLite database for the
agentic skill tools.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable


SCRIPT_PATH = Path(__file__).resolve()
SKILL_DIR = SCRIPT_PATH.parent.parent
REPO_ROOT = SKILL_DIR.parents[2]
DICT_DIR = (
    REPO_ROOT
    / "backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries"
)
DEFAULT_OUTPUT = SKILL_DIR / "references/ppi_distilled_kb.sqlite"


def _load_json(name: str) -> dict[str, Any]:
    path = DICT_DIR / name
    return json.loads(path.read_text(encoding="utf-8"))


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _entry_id(entry: dict[str, Any], *keys: str, fallback: str) -> str:
    for key in keys:
        value = entry.get(key)
        if value:
            return str(value)
    return fallback


def _source_refs(entry: dict[str, Any]) -> Iterable[dict[str, Any]]:
    refs = entry.get("source_refs")
    if isinstance(refs, list):
        for ref in refs:
            if isinstance(ref, dict):
                yield ref


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA journal_mode = DELETE;

        DROP TABLE IF EXISTS metadata;
        DROP TABLE IF EXISTS drug_aliases;
        DROP TABLE IF EXISTS indication_concepts;
        DROP TABLE IF EXISTS conditional_indications;
        DROP TABLE IF EXISTS negative_boundaries;
        DROP TABLE IF EXISTS dose_regimens;
        DROP TABLE IF EXISTS ddi_interactions;
        DROP TABLE IF EXISTS administration_constraints;
        DROP TABLE IF EXISTS evidence_refs;

        CREATE TABLE metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE drug_aliases (
            alias TEXT PRIMARY KEY,
            canonical_name TEXT NOT NULL,
            entry_id TEXT NOT NULL,
            class_id TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );

        CREATE TABLE indication_concepts (
            concept_id TEXT PRIMARY KEY,
            keywords_json TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );

        CREATE TABLE conditional_indications (
            condition_id TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            indication_tag TEXT NOT NULL,
            rationale TEXT NOT NULL,
            required_signals_json TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );

        CREATE TABLE negative_boundaries (
            boundary_id TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            kind TEXT NOT NULL,
            guidance_note TEXT NOT NULL,
            trigger_logic_json TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );

        CREATE TABLE dose_regimens (
            regimen_id TEXT PRIMARY KEY,
            drug_name TEXT NOT NULL,
            indication_text TEXT NOT NULL,
            indication_tags_json TEXT NOT NULL,
            route TEXT NOT NULL,
            single_dose_min REAL,
            single_dose_max REAL,
            single_dose_text TEXT,
            dose_unit TEXT,
            frequency_text TEXT,
            frequency_normalized_json TEXT NOT NULL,
            duration_min_days INTEGER,
            duration_max_days INTEGER,
            duration_text TEXT,
            payload_json TEXT NOT NULL
        );

        CREATE TABLE ddi_interactions (
            interaction_id TEXT PRIMARY KEY,
            drug TEXT NOT NULL,
            aliases_json TEXT NOT NULL,
            anchor_ppis_json TEXT NOT NULL,
            applies_class_wide INTEGER NOT NULL,
            severity TEXT NOT NULL,
            mechanism TEXT NOT NULL,
            monitoring TEXT,
            ppi_management TEXT,
            payload_json TEXT NOT NULL
        );

        CREATE TABLE administration_constraints (
            constraint_id TEXT PRIMARY KEY,
            drug_name TEXT NOT NULL,
            required_route TEXT,
            route_scope_json TEXT NOT NULL,
            source_note TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );

        CREATE TABLE evidence_refs (
            ref_id TEXT PRIMARY KEY,
            owner_type TEXT NOT NULL,
            owner_id TEXT NOT NULL,
            doc_id TEXT,
            doc_title TEXT NOT NULL,
            page_no INTEGER,
            paragraph_id TEXT,
            section TEXT,
            quote_text TEXT NOT NULL,
            source_chunk_id TEXT,
            source_type TEXT,
            retrieval_score REAL,
            payload_json TEXT NOT NULL
        );

        CREATE INDEX idx_drug_aliases_canonical ON drug_aliases(canonical_name);
        CREATE INDEX idx_evidence_owner ON evidence_refs(owner_type, owner_id);
        CREATE INDEX idx_dose_drug ON dose_regimens(drug_name);
        CREATE INDEX idx_admin_drug ON administration_constraints(drug_name);
        """
    )


def _insert_evidence(
    conn: sqlite3.Connection,
    owner_type: str,
    owner_id: str,
    refs: Iterable[dict[str, Any]],
) -> None:
    for idx, ref in enumerate(refs, start=1):
        quote = str(ref.get("quote_text") or "").strip()
        title = str(ref.get("doc_title") or "").strip()
        if not quote or not title:
            continue
        ref_id = f"{owner_type}:{owner_id}:{idx}"
        conn.execute(
            """
            INSERT OR REPLACE INTO evidence_refs (
                ref_id, owner_type, owner_id, doc_id, doc_title, page_no,
                paragraph_id, section, quote_text, source_chunk_id, source_type,
                retrieval_score, payload_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ref_id,
                owner_type,
                owner_id,
                ref.get("doc_id"),
                title,
                ref.get("page_no"),
                ref.get("paragraph_id"),
                ref.get("section"),
                quote,
                ref.get("source_chunk_id"),
                ref.get("source_type"),
                ref.get("retrieval_score"),
                _json(ref),
            ),
        )


def _insert_metadata(conn: sqlite3.Connection) -> None:
    conn.executemany(
        "INSERT INTO metadata(key, value) VALUES (?, ?)",
        [
            ("schema_version", "ppi_distilled_kb_v1"),
            ("source_package", "ppi_table_batch_v1/source/clinical_dictionaries"),
            ("source_scope", "drug labels, guidelines, and curated distilled dictionaries"),
        ],
    )


def _insert_drugs(conn: sqlite3.Connection, data: dict[str, Any]) -> None:
    for entry in data.get("entries", []):
        canonical = entry.get("canonical_name")
        entry_id = entry.get("entry_id") or canonical
        class_id = entry.get("class_id") or "PPI"
        aliases = set(entry.get("aliases") or [])
        aliases.update(entry.get("brand_names") or [])
        aliases.add(canonical)
        for alias in sorted(a for a in aliases if a):
            conn.execute(
                """
                INSERT OR REPLACE INTO drug_aliases(
                    alias, canonical_name, entry_id, class_id, payload_json
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (alias, canonical, entry_id, class_id, _json(entry)),
            )


def _insert_indication_concepts(conn: sqlite3.Connection, data: dict[str, Any]) -> None:
    for concept_id, payload in (data.get("concepts") or {}).items():
        conn.execute(
            """
            INSERT INTO indication_concepts(concept_id, keywords_json, payload_json)
            VALUES (?, ?, ?)
            """,
            (concept_id, _json(payload.get("keywords") or []), _json(payload)),
        )


def _insert_conditional_indications(conn: sqlite3.Connection, data: dict[str, Any]) -> None:
    for entry in data.get("entries", []):
        condition_id = _entry_id(entry, "condition_id", fallback="conditional_unknown")
        conn.execute(
            """
            INSERT OR REPLACE INTO conditional_indications(
                condition_id, display_name, indication_tag, rationale,
                required_signals_json, payload_json
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                condition_id,
                entry.get("display_name") or condition_id,
                entry.get("indication_tag") or condition_id,
                entry.get("rationale") or "",
                _json(entry.get("required_signals") or []),
                _json(entry),
            ),
        )
        _insert_evidence(conn, "conditional_indication", condition_id, _source_refs(entry))


def _insert_negative_boundaries(conn: sqlite3.Connection, data: dict[str, Any]) -> None:
    for entry in data.get("entries", []):
        boundary_id = _entry_id(entry, "boundary_id", fallback="negative_boundary_unknown")
        conn.execute(
            """
            INSERT OR REPLACE INTO negative_boundaries(
                boundary_id, display_name, kind, guidance_note,
                trigger_logic_json, payload_json
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                boundary_id,
                entry.get("display_name") or boundary_id,
                entry.get("kind") or "",
                entry.get("guidance_note") or "",
                _json(entry.get("trigger_logic") or {}),
                _json(entry),
            ),
        )
        _insert_evidence(conn, "negative_boundary", boundary_id, _source_refs(entry))


def _insert_dose_regimens(conn: sqlite3.Connection, data: dict[str, Any]) -> None:
    for entry in data.get("entries", []):
        regimen_id = _entry_id(entry, "regimen_id", fallback="dose_regimen_unknown")
        drug = entry.get("drug") or {}
        single_dose = entry.get("single_dose") or {}
        frequency = entry.get("frequency") or {}
        duration = entry.get("duration") or {}
        conn.execute(
            """
            INSERT OR REPLACE INTO dose_regimens(
                regimen_id, drug_name, indication_text, indication_tags_json,
                route, single_dose_min, single_dose_max, single_dose_text, dose_unit,
                frequency_text, frequency_normalized_json, duration_min_days,
                duration_max_days, duration_text, payload_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                regimen_id,
                drug.get("canonical_name") or "",
                entry.get("indication_text") or "",
                _json(entry.get("indication_tags") or []),
                entry.get("route") or "",
                single_dose.get("min"),
                single_dose.get("max"),
                single_dose.get("text"),
                single_dose.get("unit"),
                frequency.get("text"),
                _json(frequency.get("normalized") or []),
                duration.get("min_days"),
                duration.get("max_days"),
                duration.get("text"),
                _json(entry),
            ),
        )
        _insert_evidence(conn, "dose_regimen", regimen_id, _source_refs(entry))


def _insert_ddi(conn: sqlite3.Connection, data: dict[str, Any]) -> None:
    for idx, entry in enumerate(data.get("interacting_drugs", []), start=1):
        interaction_id = _entry_id(entry, "interaction_id", fallback=f"ddi_{idx}_{entry.get('drug')}")
        conn.execute(
            """
            INSERT OR REPLACE INTO ddi_interactions(
                interaction_id, drug, aliases_json, anchor_ppis_json,
                applies_class_wide, severity, mechanism, monitoring,
                ppi_management, payload_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                interaction_id,
                entry.get("drug") or "",
                _json(entry.get("aliases") or []),
                _json(entry.get("anchor_ppis") or []),
                1 if entry.get("applies_class_wide") else 0,
                entry.get("severity") or "",
                entry.get("mechanism") or "",
                entry.get("monitoring"),
                entry.get("ppi_management"),
                _json(entry),
            ),
        )
        _insert_evidence(conn, "ddi_interaction", interaction_id, _source_refs(entry))


def _insert_administration_constraints(conn: sqlite3.Connection, data: dict[str, Any]) -> None:
    for entry in data.get("entries", []):
        constraint_id = _entry_id(entry, "constraint_id", fallback="admin_constraint_unknown")
        drug = entry.get("drug") or {}
        conn.execute(
            """
            INSERT OR REPLACE INTO administration_constraints(
                constraint_id, drug_name, required_route, route_scope_json,
                source_note, payload_json
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                constraint_id,
                drug.get("canonical_name") or "",
                entry.get("required_route"),
                _json(entry.get("route_scope") or []),
                entry.get("source_note") or "",
                _json(entry),
            ),
        )
        _insert_evidence(conn, "administration_constraint", constraint_id, _source_refs(entry))


def build(output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()

    conn = sqlite3.connect(str(output))
    try:
        _create_schema(conn)
        _insert_metadata(conn)
        _insert_drugs(conn, _load_json("drug_master.json"))
        _insert_indication_concepts(conn, _load_json("indication_concepts.json"))
        _insert_conditional_indications(conn, _load_json("conditional_indications.json"))
        _insert_negative_boundaries(conn, _load_json("negative_boundaries.json"))
        _insert_dose_regimens(conn, _load_json("dose_regimens.json"))
        _insert_ddi(conn, _load_json("ddi_catalog.json"))
        _insert_administration_constraints(conn, _load_json("administration_constraints.json"))
        conn.commit()
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    build(args.output)
    print(json.dumps({"ok": True, "output": str(args.output)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
