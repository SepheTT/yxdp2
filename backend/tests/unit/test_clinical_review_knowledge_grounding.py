"""Clinical review detail -> display-only `knowledge_grounding` projection.

Scope: the pure helper `project_clinical_evidence_grounding` only. It takes final
findings whose evidence is already validated and persisted, so there is nothing to
mock: no DB, no registry wiring, no runtime.
"""
import copy
import unittest

from app.services.knowledge_source_projection_service import (
    RUNTIME_OWNER_CLINICAL_GRAPH,
    SCOPE_CASE_AND_SKILL_KB,
    SOURCE_KIND_KB,
    STATUS_USED,
    USAGE_FORMAL_EVIDENCE,
    project_clinical_evidence_grounding,
)

RUN_ID = "run-0730-a"


def _kb_evidence(**overrides):
    row = {
        "source_scope": "kb",
        "source_id": "doc-1",
        "doc_title": "抗菌药物临床应用指导原则",
        "source_chunk_id": "chunk-11",
        "kb_chunk_id": "chunk-11",
        "source_parse_run_id": "parse-1",
        "source_projection_id": "projection-1",
        "page_no": 42,
        "quote_text": "肌酐清除率 <30 mL/min 时应下调给药剂量。",
        "is_cross_domain": False,
    }
    row.update(overrides)
    return row


def _finding(*evidence):
    return {"finding_id": f"{RUN_ID}::f1", "finding_type": "issue", "evidence": list(evidence)}


class ClinicalEvidenceGroundingTest(unittest.TestCase):
    def test_valid_kb_evidence_projects_host_owned_public_source(self):
        payload = project_clinical_evidence_grounding([_finding(_kb_evidence())], run_id=RUN_ID)

        self.assertEqual(payload["status"], STATUS_USED)
        self.assertEqual(payload["scope"], SCOPE_CASE_AND_SKILL_KB)
        self.assertEqual(len(payload["sources"]), 1)
        source = payload["sources"][0]
        self.assertEqual(source["source_kind"], SOURCE_KIND_KB)
        self.assertEqual(source["document_id"], "doc-1")
        self.assertEqual(source["document_name"], "抗菌药物临床应用指导原则")
        self.assertEqual(source["chunk_id"], "chunk-11")
        self.assertEqual(source["page_no"], 42)
        self.assertEqual(source["locator_kind"], "chunk")
        self.assertEqual(source["excerpt"], "肌酐清除率 <30 mL/min 时应下调给药剂量。")
        self.assertEqual(source["usage"], USAGE_FORMAL_EVIDENCE)
        self.assertEqual(source["runtime_owner"], RUNTIME_OWNER_CLINICAL_GRAPH)
        self.assertEqual(source["origin_run_id"], RUN_ID)
        self.assertTrue(source["source_ref"])

    def test_kb_chunk_id_is_used_when_source_chunk_id_is_absent(self):
        row = _kb_evidence(source_chunk_id=None, kb_chunk_id="kbc-7")
        payload = project_clinical_evidence_grounding([_finding(row)], run_id=RUN_ID)

        self.assertEqual(len(payload["sources"]), 1)
        self.assertEqual(payload["sources"][0]["chunk_id"], "kbc-7")
        self.assertEqual(payload["sources"][0]["locator_kind"], "chunk")

    def test_page_locator_is_used_when_no_chunk_id_is_available(self):
        row = _kb_evidence(source_chunk_id=None, kb_chunk_id=None, page_no=8)
        payload = project_clinical_evidence_grounding([_finding(row)], run_id=RUN_ID)

        self.assertEqual(len(payload["sources"]), 1)
        self.assertEqual(payload["sources"][0]["locator_kind"], "page")
        self.assertEqual(payload["sources"][0]["page_no"], 8)
        self.assertIsNone(payload["sources"][0]["chunk_id"])

    def test_non_kb_invalid_and_unresolvable_rows_are_excluded(self):
        excluded = [
            # case / chart / table evidence is not a knowledge source
            _kb_evidence(source_scope="case"),
            _kb_evidence(source_scope="chart_section"),
            _kb_evidence(source_scope=None, source_kind="table_cell"),
            # cross-domain and empty-scope rows fail the shared validity check
            _kb_evidence(is_cross_domain=True),
            _kb_evidence(_cross_domain=True),
            _kb_evidence(source_scope="", source_kind=""),
            # two disagreeing chunk ids: the anchor cannot be previewed back
            _kb_evidence(source_chunk_id="chunk-11", kb_chunk_id="chunk-99"),
            # no document identity
            _kb_evidence(source_id=""),
            _kb_evidence(doc_title=None),
            # no resolvable locator
            _kb_evidence(source_chunk_id=None, kb_chunk_id=None, page_no=None),
            _kb_evidence(source_chunk_id=None, kb_chunk_id=None, page_no=0),
            _kb_evidence(source_chunk_id=None, kb_chunk_id=None, page_no="unknown"),
        ]
        for row in excluded:
            with self.subTest(row=row):
                payload = project_clinical_evidence_grounding([_finding(row)], run_id=RUN_ID)
                self.assertEqual(payload["sources"], [])

    def test_no_source_yields_an_empty_sources_list(self):
        payload = project_clinical_evidence_grounding(
            [_finding(_kb_evidence(source_scope="case")), {"evidence": []}, None],
            run_id=RUN_ID,
        )
        self.assertEqual(payload["sources"], [])

    def test_same_passage_on_two_findings_collapses_to_one_source(self):
        findings = [_finding(_kb_evidence()), _finding(_kb_evidence(quote_text="另一段摘录"))]
        payload = project_clinical_evidence_grounding(findings, run_id=RUN_ID)

        self.assertEqual(len(payload["sources"]), 1)
        # First mint wins: the excerpt is host text tied to the served passage.
        self.assertEqual(payload["sources"][0]["excerpt"], _kb_evidence()["quote_text"])

    def test_distinct_passages_of_one_document_stay_distinct_sources(self):
        findings = [
            _finding(
                _kb_evidence(),
                _kb_evidence(source_chunk_id="chunk-12", kb_chunk_id="chunk-12", page_no=43),
            )
        ]
        payload = project_clinical_evidence_grounding(findings, run_id=RUN_ID)

        self.assertEqual(len(payload["sources"]), 2)
        self.assertEqual(
            [s["chunk_id"] for s in payload["sources"]], ["chunk-11", "chunk-12"]
        )
        self.assertEqual(len({s["source_ref"] for s in payload["sources"]}), 2)

    def test_supplied_findings_and_evidence_are_not_mutated(self):
        findings = [
            _finding(_kb_evidence(), _kb_evidence(source_scope="case")),
            _finding(_kb_evidence(source_chunk_id=None, kb_chunk_id=None, page_no=None)),
        ]
        before = copy.deepcopy(findings)

        project_clinical_evidence_grounding(findings, run_id=RUN_ID)

        self.assertEqual(findings, before)


if __name__ == "__main__":
    unittest.main()
