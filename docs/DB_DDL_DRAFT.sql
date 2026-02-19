-- Pharmacy Review MVP - PostgreSQL DDL Draft
-- Updated: 2026-02-19
-- Notes:
-- 1) Uses pgvector extension for embedding storage
-- 2) Keeps auditability first (version, trace, reproducibility)

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS vector;

-- =========================
-- 1) Skill & Versioning
-- =========================

CREATE TABLE IF NOT EXISTS skills (
  skill_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  skill_code TEXT UNIQUE NOT NULL,
  skill_name TEXT NOT NULL,
  skill_category TEXT NOT NULL CHECK (skill_category IN ('disease', 'drug')),
  review_type TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'archived')),
  created_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS skill_versions (
  skill_version_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  skill_id UUID NOT NULL REFERENCES skills(skill_id) ON DELETE CASCADE,
  version_label TEXT NOT NULL,
  clinical_intent TEXT,
  logic_notes TEXT,
  contraindication_notes TEXT,
  input_schema JSONB,
  output_schema JSONB,
  rule_templates JSONB,
  risk_mapping_rules JSONB,
  compiled_dsl JSONB,
  validation_result TEXT CHECK (validation_result IN ('pass', 'warn', 'error')),
  validation_messages JSONB,
  is_published BOOLEAN NOT NULL DEFAULT FALSE,
  published_by TEXT,
  published_at TIMESTAMPTZ,
  created_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (skill_id, version_label)
);

-- =========================
-- 2) Knowledge Base Docs
-- =========================

CREATE TABLE IF NOT EXISTS kb_documents (
  doc_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  doc_title TEXT NOT NULL,
  doc_type TEXT NOT NULL CHECK (doc_type IN ('guideline', 'paper', 'consensus', 'other')),
  version_label TEXT,
  effective_date DATE,
  source_file_path TEXT,
  upload_status TEXT NOT NULL DEFAULT 'uploaded' CHECK (upload_status IN ('uploaded', 'failed')),
  parse_status TEXT NOT NULL DEFAULT 'pending' CHECK (parse_status IN ('pending', 'running', 'success', 'failed')),
  index_status TEXT NOT NULL DEFAULT 'pending' CHECK (index_status IN ('pending', 'running', 'success', 'failed')),
  total_pages INT,
  ocr_pages INT,
  parse_failed_pages INT,
  quality_score NUMERIC(5,2),
  created_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS skill_kb_bindings (
  binding_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  skill_id UUID NOT NULL REFERENCES skills(skill_id) ON DELETE CASCADE,
  doc_id UUID NOT NULL REFERENCES kb_documents(doc_id) ON DELETE CASCADE,
  binding_scope TEXT NOT NULL DEFAULT 'specific_skill' CHECK (binding_scope IN ('specific_skill', 'global')),
  created_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (skill_id, doc_id)
);

-- =========================
-- 3) Parsed Chunks & Index Metadata
-- =========================

CREATE TABLE IF NOT EXISTS doc_chunks (
  chunk_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  doc_id UUID NOT NULL REFERENCES kb_documents(doc_id) ON DELETE CASCADE,
  page_no INT,
  paragraph_id TEXT,
  section_path TEXT,
  chunk_text TEXT NOT NULL,
  chunk_tsv tsvector,
  embedding vector(1024), -- adjust dimension to real embedding model
  parser_engine TEXT,
  parser_meta JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_doc_chunks_doc_id ON doc_chunks(doc_id);
CREATE INDEX IF NOT EXISTS idx_doc_chunks_page_para ON doc_chunks(doc_id, page_no, paragraph_id);
CREATE INDEX IF NOT EXISTS idx_doc_chunks_tsv ON doc_chunks USING GIN(chunk_tsv);
-- Vector ANN index (choose one based on scale)
CREATE INDEX IF NOT EXISTS idx_doc_chunks_embedding_ivfflat
  ON doc_chunks USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);

-- =========================
-- 4) Review Cases & Runs
-- =========================

CREATE TABLE IF NOT EXISTS review_cases (
  case_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  case_name TEXT NOT NULL,
  patient_id_masked TEXT NOT NULL,
  source_type TEXT CHECK (source_type IN ('outpatient', 'inpatient', 'other')),
  visit_date DATE,
  created_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS review_case_files (
  case_file_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  case_id UUID NOT NULL REFERENCES review_cases(case_id) ON DELETE CASCADE,
  file_path TEXT NOT NULL,
  file_sha256 TEXT,
  file_size_bytes BIGINT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS review_runs (
  run_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  case_id UUID NOT NULL REFERENCES review_cases(case_id) ON DELETE CASCADE,
  review_types TEXT[] NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'success', 'failed', 'blocked')),
  final_outcome TEXT NOT NULL DEFAULT 'normal' CHECK (final_outcome IN ('normal', 'insufficient_info')),
  runtime_options JSONB,
  overall_risk_level TEXT CHECK (overall_risk_level IN ('high', 'medium', 'low')),
  overall_summary TEXT,
  started_at TIMESTAMPTZ,
  ended_at TIMESTAMPTZ,
  duration_ms BIGINT,
  created_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- review_types naming convention (application-level enum):
-- - stroke_medication_review
-- - pneumonia_medication_review
-- - ppi_medication_review
-- - antibiotic_medication_review

-- =========================
-- 5) Findings & Evidence
-- =========================

CREATE TABLE IF NOT EXISTS findings (
  finding_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  run_id UUID NOT NULL REFERENCES review_runs(run_id) ON DELETE CASCADE,
  finding_type TEXT NOT NULL CHECK (finding_type IN ('reasonable', 'unreasonable', 'to_verify', 'insufficient_info')),
  risk_level TEXT CHECK (risk_level IN ('high', 'medium', 'low')),
  trigger_conditions JSONB,
  reasoning_path TEXT,
  recommendation TEXT,
  confidence_score NUMERIC(5,4),
  blocked BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS evidence_links (
  evidence_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  finding_id UUID NOT NULL REFERENCES findings(finding_id) ON DELETE CASCADE,
  doc_id UUID NOT NULL REFERENCES kb_documents(doc_id),
  doc_version_label TEXT,
  chunk_id UUID REFERENCES doc_chunks(chunk_id),
  page_no INT,
  paragraph_id TEXT,
  quote_text TEXT,
  retrieval_score NUMERIC(8,6),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_evidence_links_finding_id ON evidence_links(finding_id);

-- =========================
-- 6) Audit & Trace
-- =========================

CREATE TABLE IF NOT EXISTS audit_runs (
  audit_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  run_id UUID NOT NULL REFERENCES review_runs(run_id) ON DELETE CASCADE,
  skill_version_bundle JSONB NOT NULL,
  kb_snapshot_id TEXT NOT NULL,
  model_name TEXT NOT NULL,
  model_version TEXT,
  prompt_hash TEXT,
  retrieval_trace_id TEXT,
  final_report_hash TEXT,
  insufficient_judgement_count INT DEFAULT 0,
  evidence_link_rate NUMERIC(5,4),
  error_type TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_audit_runs_run_id ON audit_runs(run_id);
CREATE INDEX IF NOT EXISTS idx_audit_runs_created_at ON audit_runs(created_at DESC);

-- =========================
-- 7) Helpful Views
-- =========================

CREATE OR REPLACE VIEW v_run_summary AS
SELECT
  r.run_id,
  r.status,
  r.created_at,
  r.started_at,
  r.ended_at,
  r.duration_ms,
  c.case_name,
  c.patient_id_masked,
  r.review_types,
  a.model_name,
  a.kb_snapshot_id,
  a.evidence_link_rate,
  a.error_type
FROM review_runs r
JOIN review_cases c ON c.case_id = r.case_id
LEFT JOIN audit_runs a ON a.run_id = r.run_id;

-- =========================
-- 8) Data Integrity Guards
-- =========================

-- Enforce: no finding can be finalized without evidence (application-level + DB check trigger optional)
-- Suggested app rule:
-- before mark run success, verify each finding has >=1 evidence_links row unless finding_type='insufficient_info'
