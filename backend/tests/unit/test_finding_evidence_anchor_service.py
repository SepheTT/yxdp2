from __future__ import annotations

import unittest
import uuid

from app.core.database import close_pool, execute, fetch_one, get_conn, init_db, utc_now_iso
from app.services.finding_evidence_anchor_service import (
    FindingEvidenceAnchorError,
    get_finding_evidence_anchor,
)


class TestFindingEvidenceAnchorService(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def _seed_anchor(self, conn) -> tuple[str, str, str]:
        suffix = uuid.uuid4().hex
        now = utc_now_iso()
        file_id = f"file-{suffix}"
        source_file_id = f"source-{suffix}"
        chart_document_id = f"doc-{suffix}"
        chart_section_id = f"section-{suffix}"
        case_id = f"case-{suffix}"
        run_id = f"run-{suffix}"
        qc_run_id = f"qc-run-{suffix}"
        skill_id = f"skill-{suffix}"
        finding_id = f"finding-{suffix}"
        evidence_id = f"evidence-{suffix}"
        execute(
            conn,
            """
            INSERT INTO files(
              file_id, original_name, stored_path, storage_backend, storage_status,
              storage_key, file_sha256, file_size_bytes, created_at
            ) VALUES (%s, %s, %s, 'local', 'available', %s, %s, %s, %s)
            """,
            (file_id, "case.pdf", "/tmp/case.pdf", f"test/{suffix}.pdf", f"sha256-{suffix}", 128, now),
        )
        execute(
            conn,
            """
            INSERT INTO source_file(source_file_id, storage_file_id, display_name, mime_type, page_count)
            VALUES (%s, %s, %s, 'application/pdf', 2)
            """,
            (source_file_id, file_id, "case.pdf"),
        )
        execute(
            conn,
            """
            INSERT INTO pdf_page(pdf_page_id, source_file_id, page_number, raw_text, text_source)
            VALUES (%s, %s, 1, %s, 'raw')
            """,
            (f"page-{suffix}", source_file_id, "入院记录显示患者于2026-05-01入院，首次病程记录完整。"),
        )
        execute(
            conn,
            """
            INSERT INTO chart_document(
              chart_document_id, source_file_id, normalized_title, document_type,
              start_page, end_page, page_spans, text_hash
            ) VALUES (%s, %s, '入院记录', 'admission_record', 1, 1, %s, 'hash')
            """,
            (chart_document_id, source_file_id, '[{"page":1}]'),
        )
        execute(
            conn,
            """
            INSERT INTO chart_section(
              chart_section_id, chart_document_id, section_order, section_title,
              section_type, page_spans, section_text
            ) VALUES (%s, %s, 1, '入院时间', 'timeline', %s, %s)
            """,
            (
                chart_section_id,
                chart_document_id,
                '[{"page":1}]',
                "入院记录显示患者于2026-05-01入院，首次病程记录完整。",
            ),
        )
        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category,
              applicable_review_type, capability_type, created_at, updated_at
            ) VALUES (%s, 'chart qc', %s, 'clinical', 'chart_qc_case_review', 'chart_qc', %s, %s)
            """,
            (skill_id, f"chart-qc-{suffix}", now, now),
        )
        execute(
            conn,
            "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
            (case_id, "case", "P001", now),
        )
        execute(
            conn,
            """
            INSERT INTO review_runs(run_id, case_id, review_types_json, status, created_at)
            VALUES (%s, %s, %s, 'success', %s)
            """,
            (run_id, case_id, '["chart_qc_case_review"]', now),
        )
        execute(
            conn,
            """
            INSERT INTO qc_run(
              qc_run_id, review_run_id, run_type, skill_id, capability_type,
              status, sequence_no, attempt_no, is_active
            ) VALUES (%s, %s, 'full', %s, 'chart_qc', 'succeeded', 0, 1, TRUE)
            """,
            (qc_run_id, run_id, skill_id),
        )
        execute(
            conn,
            """
            INSERT INTO findings(
              finding_id, run_id, case_skill_run_id, capability_type,
              finding_type, risk_level, created_at
            ) VALUES (%s, %s, %s, 'chart_qc', 'confirmed_issue', 'high', %s)
            """,
            (finding_id, run_id, qc_run_id, now),
        )
        execute(
            conn,
            """
            INSERT INTO evidence_links(
              evidence_id, finding_id, page_no, quote_text, source_scope,
              source_kind, chart_document_id, chart_section_id, anchor_owner_kind,
              anchor_owner_id, created_at
            ) VALUES (%s, %s, 1, %s, 'case', 'case', %s, %s, 'finding', %s, %s)
            """,
            (
                evidence_id,
                finding_id,
                "患者于2026-05-01入院",
                chart_document_id,
                chart_section_id,
                finding_id,
                now,
            ),
        )
        return run_id, finding_id, evidence_id

    def test_returns_anchor_and_records_phi_access(self) -> None:
        with get_conn() as conn:
            run_id, finding_id, evidence_id = self._seed_anchor(conn)
            conn.commit()
            payload = get_finding_evidence_anchor(
                conn,
                run_id=run_id,
                finding_id=finding_id,
                evidence_id=evidence_id,
                user_id="user-1",
                client_ip="127.0.0.1",
                user_agent="pytest",
            )
            access = fetch_one(
                conn,
                """
                SELECT access_type, evidence_id, requested_page_no
                  FROM review_document_access_log
                 WHERE run_id = %s AND evidence_id = %s
                """,
                (run_id, evidence_id),
            )
        self.assertEqual(payload["page_no"], 1)
        self.assertIn("2026-05-01", payload["context_text"])
        self.assertEqual(access["access_type"], "finding_evidence_anchor")
        self.assertEqual(access["requested_page_no"], 1)

    def test_unmatched_quote_does_not_return_surrounding_section_text(self) -> None:
        with get_conn() as conn:
            run_id, finding_id, evidence_id = self._seed_anchor(conn)
            execute(
                conn,
                """
                UPDATE chart_section
                   SET section_text = %s
                 WHERE chart_section_id = (
                       SELECT chart_section_id
                         FROM evidence_links
                        WHERE evidence_id = %s
                   )
                """,
                ("无关敏感上下文不应该因为 quote 匹配失败被返回。", evidence_id),
            )
            conn.commit()

            payload = get_finding_evidence_anchor(
                conn,
                run_id=run_id,
                finding_id=finding_id,
                evidence_id=evidence_id,
                user_id="user-1",
            )

        self.assertEqual(payload["context_text"], "患者于2026-05-01入院")
        self.assertNotIn("无关敏感上下文", payload["context_text"])

    def test_missing_anchor_raises_404(self) -> None:
        with get_conn() as conn:
            with self.assertRaises(FindingEvidenceAnchorError) as ctx:
                get_finding_evidence_anchor(
                    conn,
                    run_id="missing-run",
                    finding_id="missing-finding",
                    user_id="user-1",
                )
            access = fetch_one(
                conn,
                """
                SELECT access_type, source_kind, source_id
                  FROM review_document_access_log
                 WHERE run_id = %s AND user_id = %s
                """,
                ("missing-run", "user-1"),
            )
        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(access["access_type"], "finding_evidence_anchor")
        self.assertEqual(access["source_kind"], "case")
        self.assertEqual(access["source_id"], "missing-finding")


if __name__ == "__main__":
    unittest.main()
