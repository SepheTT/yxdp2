from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from app.core.config import get_settings


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def dumps_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def loads_json(value: Optional[str], default: Any) -> Any:
    if value is None:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def _schema_sql() -> str:
    return """
CREATE TABLE IF NOT EXISTS files (
  file_id TEXT PRIMARY KEY,
  original_name TEXT NOT NULL,
  stored_path TEXT NOT NULL,
  file_sha256 TEXT NOT NULL,
  file_size_bytes INTEGER NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS skills (
  skill_id TEXT PRIMARY KEY,
  skill_name TEXT NOT NULL,
  skill_code TEXT NOT NULL UNIQUE,
  skill_category TEXT NOT NULL,
  applicable_review_type TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft',
  updated_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS skill_versions (
  skill_version_id TEXT PRIMARY KEY,
  skill_id TEXT NOT NULL,
  version_label TEXT NOT NULL,
  clinical_intent TEXT,
  logic_notes TEXT,
  contraindication_notes TEXT,
  input_schema_json TEXT,
  output_schema_json TEXT,
  rule_templates_json TEXT,
  risk_mapping_rules_json TEXT,
  compiled_dsl_json TEXT,
  validation_result TEXT,
  validation_messages_json TEXT,
  is_published INTEGER NOT NULL DEFAULT 0,
  release_note TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(skill_id) REFERENCES skills(skill_id)
);

CREATE INDEX IF NOT EXISTS idx_skill_versions_skill_id ON skill_versions(skill_id);

CREATE TABLE IF NOT EXISTS kb_documents (
  doc_id TEXT PRIMARY KEY,
  doc_title TEXT NOT NULL,
  doc_type TEXT NOT NULL,
  version_label TEXT,
  effective_date TEXT,
  source_file_id TEXT,
  upload_status TEXT NOT NULL,
  parse_status TEXT NOT NULL,
  index_status TEXT NOT NULL,
  total_pages INTEGER,
  ocr_pages INTEGER,
  parse_failed_pages INTEGER,
  quality_score REAL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(source_file_id) REFERENCES files(file_id)
);

CREATE TABLE IF NOT EXISTS kb_chunks (
  kb_chunk_id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL,
  chunk_order INTEGER NOT NULL,
  page_no INTEGER,
  paragraph_id TEXT,
  chunk_text TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(doc_id) REFERENCES kb_documents(doc_id)
);

CREATE VIRTUAL TABLE IF NOT EXISTS kb_chunks_fts USING fts5(
  kb_chunk_id UNINDEXED,
  doc_id UNINDEXED,
  chunk_text
);

CREATE TABLE IF NOT EXISTS skill_kb_bindings (
  binding_id TEXT PRIMARY KEY,
  skill_id TEXT NOT NULL,
  doc_id TEXT NOT NULL,
  binding_scope TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(skill_id, doc_id),
  FOREIGN KEY(skill_id) REFERENCES skills(skill_id),
  FOREIGN KEY(doc_id) REFERENCES kb_documents(doc_id)
);

CREATE TABLE IF NOT EXISTS review_cases (
  case_id TEXT PRIMARY KEY,
  case_name TEXT NOT NULL,
  patient_id_masked TEXT NOT NULL,
  source_type TEXT,
  visit_date TEXT,
  patient_context_json TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_case_files (
  case_file_id TEXT PRIMARY KEY,
  case_id TEXT NOT NULL,
  file_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(case_id) REFERENCES review_cases(case_id),
  FOREIGN KEY(file_id) REFERENCES files(file_id)
);

CREATE TABLE IF NOT EXISTS review_runs (
  run_id TEXT PRIMARY KEY,
  case_id TEXT NOT NULL,
  review_types_json TEXT NOT NULL,
  status TEXT NOT NULL,
  final_outcome TEXT NOT NULL DEFAULT 'normal',
  runtime_options_json TEXT,
  overall_risk_level TEXT,
  overall_summary TEXT,
  error_text TEXT,
  started_at TEXT,
  ended_at TEXT,
  duration_ms INTEGER,
  created_at TEXT NOT NULL,
  FOREIGN KEY(case_id) REFERENCES review_cases(case_id)
);

CREATE TABLE IF NOT EXISTS findings (
  finding_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  finding_type TEXT NOT NULL,
  risk_level TEXT,
  trigger_conditions_json TEXT,
  reasoning_path TEXT,
  recommendation TEXT,
  confidence_score REAL,
  blocked INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  FOREIGN KEY(run_id) REFERENCES review_runs(run_id)
);

CREATE TABLE IF NOT EXISTS evidence_links (
  evidence_id TEXT PRIMARY KEY,
  finding_id TEXT NOT NULL,
  doc_title TEXT,
  doc_version TEXT,
  page_no INTEGER,
  paragraph_id TEXT,
  quote_text TEXT,
  source_scope TEXT,
  retrieval_score REAL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(finding_id) REFERENCES findings(finding_id)
);

CREATE TABLE IF NOT EXISTS audit_runs (
  audit_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  skill_version_bundle_json TEXT NOT NULL,
  kb_snapshot_id TEXT NOT NULL,
  model_name TEXT NOT NULL,
  model_version TEXT,
  prompt_hash TEXT,
  retrieval_trace_json TEXT,
  final_report_hash TEXT,
  insufficient_judgement_count INTEGER NOT NULL DEFAULT 0,
  evidence_link_rate REAL,
  error_type TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(run_id) REFERENCES review_runs(run_id)
);

CREATE TABLE IF NOT EXISTS sandbox_runs (
  sandbox_run_id TEXT PRIMARY KEY,
  skill_version_id TEXT NOT NULL,
  test_file_id TEXT NOT NULL,
  kb_snapshot_id TEXT,
  run_mode TEXT NOT NULL,
  passed INTEGER NOT NULL,
  response_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(skill_version_id) REFERENCES skill_versions(skill_version_id),
  FOREIGN KEY(test_file_id) REFERENCES files(file_id)
);

CREATE INDEX IF NOT EXISTS idx_review_runs_created_at ON review_runs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_findings_run_id ON findings(run_id);
CREATE INDEX IF NOT EXISTS idx_evidence_links_finding_id ON evidence_links(finding_id);
CREATE INDEX IF NOT EXISTS idx_audit_runs_run_id ON audit_runs(run_id);
CREATE INDEX IF NOT EXISTS idx_sandbox_runs_skill_version_id ON sandbox_runs(skill_version_id);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_doc_id ON kb_chunks(doc_id);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_doc_order ON kb_chunks(doc_id, chunk_order);
"""


def init_db() -> None:
    settings = get_settings()
    settings.storage_root.mkdir(parents=True, exist_ok=True)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    settings.parsed_dir.mkdir(parents=True, exist_ok=True)
    settings.reports_dir.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(settings.sqlite_path, timeout=30, check_same_thread=False) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(_schema_sql())
        # Lightweight forward-only migrations for existing local sqlite files.
        evidence_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(evidence_links)").fetchall()}
        if "source_scope" not in evidence_columns:
            conn.execute("ALTER TABLE evidence_links ADD COLUMN source_scope TEXT")
        conn.commit()


@contextmanager
def get_conn() -> Iterable[sqlite3.Connection]:
    settings = get_settings()
    conn = sqlite3.connect(settings.sqlite_path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
    finally:
        conn.close()


def fetch_all(conn: sqlite3.Connection, query: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def fetch_one(conn: sqlite3.Connection, query: str, params: tuple[Any, ...] = ()) -> Optional[dict[str, Any]]:
    row = conn.execute(query, params).fetchone()
    return dict(row) if row is not None else None


def execute(conn: sqlite3.Connection, query: str, params: tuple[Any, ...] = ()) -> None:
    conn.execute(query, params)


def executemany(conn: sqlite3.Connection, query: str, params: list[tuple[Any, ...]]) -> None:
    conn.executemany(query, params)
