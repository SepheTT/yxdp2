"""Host-verified completion contract for Default Agent child Skills.

These tests exist because a child Skill used to be able to end a run with the
model text "任务完成。", zero artifacts, and a persisted status of ``success``.
Everything here proves the host — not the model — owns that verdict.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.artifact_file_validation import (
    build_persist_receipt,
    validate_completion_artifact_file,
)
from app.services.launch_contract_service import (
    COMPLETION_ERROR_ARTIFACT_FORMAT_MISMATCH,
    COMPLETION_ERROR_ARTIFACT_INVALID,
    COMPLETION_ERROR_ARTIFACT_MISSING,
    COMPLETION_ERROR_ARTIFACT_PERSIST_FAILED,
    COMPLETION_ERROR_INVALID,
    COMPLETION_ERROR_LEGACY,
    COMPLETION_ERROR_MISSING,
    COMPLETION_ERROR_OUTPUT_TEXT_MISSING,
    COMPLETION_ERROR_VALIDATOR_UNAVAILABLE,
    COMPLETION_STATUS_INVALID,
    COMPLETION_STATUS_LEGACY_V2,
    COMPLETION_STATUS_MISSING,
    COMPLETION_STATUS_VALID_V3,
    COMPLETION_STATUS_VALIDATOR_UNAVAILABLE,
    CompletionContractError,
    finalize_runtime_completion,
    infer_launch_contract,
    normalize_launch_contract_payload,
    resolve_completion_contract,
)

_AGENT_SVC = "app.services.general_agent_runtime_service"


def _patch_llm_messages(*, return_value=None):
    """Patch the code_block_v1 envelope LLM call, as the existing runtime tests do."""
    from app.services.general_task_service import _synthesized_llm_envelope

    return patch(
        "app.services.general_task_service.call_llm_raw_messages_envelope",
        side_effect=lambda *_args, **_kwargs: _synthesized_llm_envelope(return_value),
    )


def _v3_artifact(**overrides) -> dict:
    contract = {
        "contract_schema_version": "v3",
        "mode": "job",
        "result_surface": "artifact_preview",
        "runner_scope": "general",
        "export_formats": ["pptx"],
        "completion": {
            "schema_version": "completion_v1",
            "kind": "artifact",
            "min_count": 1,
            "formats": ["pptx"],
            "validator_ids": ["artifact_file_v1"],
        },
    }
    completion_overrides = overrides.pop("completion", None)
    contract.update(overrides)
    if completion_overrides is not None:
        contract["completion"] = {**contract["completion"], **completion_overrides}
    return contract


def _v3_text(**overrides) -> dict:
    contract = {
        "contract_schema_version": "v3",
        "mode": "chat",
        "result_surface": "chat_session",
        "runner_scope": "general",
        "completion": {"schema_version": "completion_v1", "kind": "text"},
    }
    contract.update(overrides)
    return contract


def _write_pptx(path: Path, *, valid: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not valid:
        path.write_bytes(b"this is not a pptx at all")
        return path
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("ppt/presentation.xml", "<presentation/>")
        archive.writestr("[Content_Types].xml", "<Types/>")
    return path


def _write_docx(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", "<document/>")
    return path


def _write_xlsx(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/workbook.xml", "<workbook/>")
    return path


def _persisted(path: Path, rel: str) -> dict:
    return {"name": Path(rel).name, "path": rel, "stored_path": str(path)}


# ---------------------------------------------------------------------------
# 1. V3 strict parser / resolver
# ---------------------------------------------------------------------------


class TestCompletionContractParsing(unittest.TestCase):
    def test_v3_chat_text_and_job_artifact_are_valid(self) -> None:
        text = normalize_launch_contract_payload(_v3_text())
        self.assertEqual(text["contract_schema_version"], "v3")
        self.assertEqual(text["completion"], {"schema_version": "completion_v1", "kind": "text"})

        artifact = normalize_launch_contract_payload(_v3_artifact())
        self.assertEqual(artifact["completion"]["kind"], "artifact")
        self.assertEqual(artifact["completion"]["formats"], ["pptx"])
        self.assertEqual(artifact["completion"]["min_count"], 1)

    def test_surface_and_kind_must_agree(self) -> None:
        with self.assertRaises(CompletionContractError):
            normalize_launch_contract_payload(
                _v3_artifact(completion={"kind": "text", "min_count": None})
            )
        with self.assertRaises(CompletionContractError):
            normalize_launch_contract_payload(
                {
                    **_v3_text(),
                    "completion": {
                        "schema_version": "completion_v1",
                        "kind": "artifact",
                        "min_count": 1,
                        "formats": ["pptx"],
                        "validator_ids": ["artifact_file_v1"],
                    },
                }
            )

    def test_artifact_field_bounds_are_enforced(self) -> None:
        cases = [
            {"formats": []},
            {"min_count": 0},
            {"min_count": 21},
            {"min_count": True},
            {"validator_ids": []},
            {"validator_ids": ["no_such_validator_v1"]},
            {"formats": ["exe"]},
        ]
        for override in cases:
            with self.subTest(override=override):
                with self.assertRaises(CompletionContractError):
                    normalize_launch_contract_payload(_v3_artifact(completion=override))

    def test_completion_formats_must_be_a_subset_of_export_formats(self) -> None:
        with self.assertRaises(CompletionContractError):
            normalize_launch_contract_payload(
                _v3_artifact(export_formats=["docx"], completion={"formats": ["pptx"]})
            )
        with self.assertRaises(CompletionContractError):
            normalize_launch_contract_payload(_v3_artifact(export_formats=[]))

    def test_artifact_completion_requires_explicit_general_runner_scope(self) -> None:
        # Otherwise launch inference could downgrade the job contract to chat and
        # the completion gate would silently never run.
        with self.assertRaises(CompletionContractError):
            normalize_launch_contract_payload(_v3_artifact(runner_scope="case"))

    def test_unknown_schema_versions_and_fields_fail_closed(self) -> None:
        for contract in (
            {**_v3_text(), "contract_schema_version": "v4"},
            {**_v3_text(), "completion": {"schema_version": "completion_v2", "kind": "text"}},
            {**_v3_text(), "completion": {"schema_version": "completion_v1", "kind": "action"}},
            {**_v3_text(), "completion": {"schema_version": "completion_v1", "kind": "text", "min_count": 3}},
            {**_v3_text(), "contract_schema_version": "v2"},
        ):
            with self.subTest(contract=contract.get("contract_schema_version")):
                with self.assertRaises(CompletionContractError):
                    normalize_launch_contract_payload(contract)

    def test_v3_without_completion_block_is_rejected(self) -> None:
        contract = _v3_text()
        contract.pop("completion")
        with self.assertRaises(CompletionContractError):
            normalize_launch_contract_payload(contract)

    def test_v2_contract_resolves_to_legacy_never_implicit_text(self) -> None:
        resolution = resolve_completion_contract(
            {"contract_schema_version": "v2", "mode": "chat", "result_surface": "chat_session"}
        )
        self.assertEqual(resolution.status, COMPLETION_STATUS_LEGACY_V2)
        self.assertEqual(resolution.error_code, COMPLETION_ERROR_LEGACY)
        self.assertIsNone(resolution.kind)
        self.assertFalse(resolution.is_valid_v3)

    def test_absent_contract_resolves_to_missing(self) -> None:
        for raw in (None, "", {}, "null"):
            with self.subTest(raw=raw):
                resolution = resolve_completion_contract(raw)
                self.assertEqual(resolution.status, COMPLETION_STATUS_MISSING)
                self.assertEqual(resolution.error_code, COMPLETION_ERROR_MISSING)

    def test_invalid_explicit_contract_never_becomes_a_delegatable_inference(self) -> None:
        raw = {
            "contract_schema_version": "v3",
            "mode": "job",
            "result_surface": "artifact_preview",
            "runner_scope": "general",
            "export_formats": ["pptx"],
            "completion": {"schema_version": "completion_v1", "kind": "artifact", "min_count": 0,
                           "formats": ["pptx"], "validator_ids": ["artifact_file_v1"]},
        }
        resolution = resolve_completion_contract(raw)
        self.assertEqual(resolution.status, COMPLETION_STATUS_INVALID)
        self.assertEqual(resolution.error_code, COMPLETION_ERROR_INVALID)
        self.assertFalse(resolution.is_valid_v3)

        # Legacy UI inference still produces a launch contract for this row, but
        # it carries no completion semantics the delegation gate could accept.
        inferred = infer_launch_contract(
            skill={"skill_id": "skill-1", "runtime_adapter": "deep_agent"},
            version={"launch_contract_json": json.dumps(raw), "runtime_mode": "deep_agent"},
        )
        self.assertNotIn("completion", inferred)
        self.assertFalse(resolve_completion_contract(inferred).is_valid_v3)

    def test_json_deliverable_needs_more_than_artifact_file_validator(self) -> None:
        contract = _v3_artifact(
            export_formats=["json"],
            completion={"formats": ["json"], "validator_ids": ["artifact_file_v1"]},
        )
        resolution = resolve_completion_contract(contract, {"output_object_types_json": '["artifact"]'})
        self.assertEqual(resolution.status, COMPLETION_STATUS_VALIDATOR_UNAVAILABLE)
        self.assertEqual(resolution.error_code, COMPLETION_ERROR_VALIDATOR_UNAVAILABLE)

        covered = _v3_artifact(
            export_formats=["json"],
            completion={"formats": ["json"], "validator_ids": ["artifact_file_v1", "json_nonempty_v1"]},
        )
        self.assertTrue(
            resolve_completion_contract(covered, {"output_object_types_json": '["artifact"]'}).is_valid_v3
        )

    def test_structured_output_type_without_family_validator_fails_closed(self) -> None:
        contract = _v3_artifact(
            export_formats=["json"],
            completion={"formats": ["json"], "validator_ids": ["artifact_file_v1", "json_nonempty_v1"]},
        )
        resolution = resolve_completion_contract(
            contract,
            {"output_object_types_json": '["ppi_prescription_result"]'},
        )
        self.assertEqual(resolution.status, COMPLETION_STATUS_VALIDATOR_UNAVAILABLE)

    def test_evidence_family_version_without_receipt_owner_fails_closed(self) -> None:
        contract = _v3_artifact(
            export_formats=["json"],
            completion={"formats": ["json"], "validator_ids": ["artifact_file_v1", "json_nonempty_v1"]},
        )
        resolution = resolve_completion_contract(
            contract,
            {
                "output_object_types_json": '["artifact"]',
                "evidence_convergence_json": '{"enabled": true}',
            },
        )
        self.assertEqual(resolution.status, COMPLETION_STATUS_VALIDATOR_UNAVAILABLE)

    def test_non_json_structured_output_type_still_needs_a_family_validator(self) -> None:
        """A structured result obligation is independent of the file extension.

        Otherwise a version declares ``formats=["pptx"]``, satisfies
        ``artifact_file_v1`` with any well-formed deck, and the host would be
        claiming a structured domain result it never verified.
        """
        contract = _v3_artifact()  # pptx, artifact_file_v1 only
        resolution = resolve_completion_contract(
            contract, {"output_object_types_json": '["ppi_prescription_result"]'}
        )
        self.assertEqual(resolution.status, COMPLETION_STATUS_VALIDATOR_UNAVAILABLE)
        self.assertEqual(resolution.error_code, COMPLETION_ERROR_VALIDATOR_UNAVAILABLE)
        self.assertFalse(resolution.is_valid_v3)

    def test_non_json_evidence_family_version_still_needs_a_family_validator(self) -> None:
        resolution = resolve_completion_contract(
            _v3_artifact(),
            {
                "output_object_types_json": '["artifact"]',
                "evidence_convergence_json": '{"enabled": true}',
            },
        )
        self.assertEqual(resolution.status, COMPLETION_STATUS_VALIDATOR_UNAVAILABLE)
        self.assertFalse(resolution.is_valid_v3)

    def test_generic_output_types_carry_no_family_obligation(self) -> None:
        for generic in ("artifact", "file", "text", "markdown", "consult_answer"):
            with self.subTest(output_object_type=generic):
                resolution = resolve_completion_contract(
                    _v3_artifact(), {"output_object_types_json": json.dumps([generic])}
                )
                self.assertEqual(resolution.status, COMPLETION_STATUS_VALID_V3)

    def test_required_validators_are_resolved_for_every_artifact_format(self) -> None:
        from app.services.launch_contract_service import resolve_required_completion_validators

        structured_meta = {"output_object_types_json": '["ppi_prescription_result"]'}
        for fmt in ("pptx", "docx", "xlsx", "pdf", "csv", "html", "json"):
            with self.subTest(fmt=fmt):
                completion = {
                    "schema_version": "completion_v1",
                    "kind": "artifact",
                    "min_count": 1,
                    "formats": [fmt],
                    "validator_ids": ["artifact_file_v1"],
                }
                _mandatory, unresolved = resolve_required_completion_validators(
                    structured_meta, completion=completion
                )
                self.assertEqual(
                    unresolved,
                    ("output_object_type:ppi_prescription_result",),
                    f"{fmt} must still carry the structured family obligation",
                )

        # json_nonempty_v1 stays a JSON-only, format-driven obligation.
        json_mandatory, _ = resolve_required_completion_validators(
            {"output_object_types_json": '["artifact"]'},
            completion={
                "schema_version": "completion_v1", "kind": "artifact", "min_count": 1,
                "formats": ["json"], "validator_ids": ["artifact_file_v1"],
            },
        )
        self.assertIn("json_nonempty_v1", json_mandatory)
        pptx_mandatory, _ = resolve_required_completion_validators(
            {"output_object_types_json": '["artifact"]'},
            completion={
                "schema_version": "completion_v1", "kind": "artifact", "min_count": 1,
                "formats": ["pptx"], "validator_ids": ["artifact_file_v1"],
            },
        )
        self.assertNotIn("json_nonempty_v1", pptx_mandatory)

    def test_raw_version_metadata_reaches_the_resolver_from_general_task_service(self) -> None:
        """The runtime must judge the persisted contract pinned to this version."""
        from app.services.launch_contract_service import build_completion_version_meta

        version = {
            "skill_id": "sk-1",
            "skill_version_id": "sv-1",
            "runtime_mode": "deep_agent",
            "launch_contract_json": json.dumps(_v3_artifact()),
            "output_object_types_json": '["artifact"]',
            "evidence_convergence_json": None,
        }
        meta = build_completion_version_meta(version)
        self.assertEqual(meta["skill_version_id"], "sv-1")
        self.assertEqual(meta["output_object_types_json"], '["artifact"]')
        self.assertTrue(
            resolve_completion_contract(version["launch_contract_json"], meta).is_valid_v3
        )


# ---------------------------------------------------------------------------
# 2. Deterministic file verifiers
# ---------------------------------------------------------------------------


class TestCompletionArtifactVerifiers(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _validate(self, path: Path, rel: str, *, validator_ids=("artifact_file_v1",)):
        return validate_completion_artifact_file(path, rel, validator_ids=validator_ids)

    def test_ooxml_and_pdf_round_trip(self) -> None:
        good_pptx = _write_pptx(self.root / "deck.pptx")
        self.assertTrue(self._validate(good_pptx, "deck.pptx").valid)
        self.assertTrue(self._validate(_write_docx(self.root / "d.docx"), "d.docx").valid)
        self.assertTrue(self._validate(_write_xlsx(self.root / "s.xlsx"), "s.xlsx").valid)

        pdf = self.root / "report.pdf"
        pdf.write_bytes(b"%PDF-1.7\n%%EOF\n")
        self.assertTrue(self._validate(pdf, "report.pdf").valid)

    def test_forged_and_corrupt_binaries_are_rejected(self) -> None:
        forged = _write_pptx(self.root / "fake.pptx", valid=False)
        result = self._validate(forged, "fake.pptx")
        self.assertFalse(result.valid)
        self.assertEqual(result.reason, "zip_signature_missing")

        zip_without_member = self.root / "wrong.pptx"
        with zipfile.ZipFile(zip_without_member, "w") as archive:
            archive.writestr("unrelated.txt", "x")
        self.assertFalse(self._validate(zip_without_member, "wrong.pptx").valid)

        fake_pdf = self.root / "fake.pdf"
        fake_pdf.write_bytes(b"not a pdf")
        self.assertFalse(self._validate(fake_pdf, "fake.pdf").valid)

    def test_extension_claiming_a_type_the_bytes_do_not_have(self) -> None:
        mislabelled = self.root / "actually_text.pptx"
        mislabelled.write_text("just prose", encoding="utf-8")
        self.assertFalse(self._validate(mislabelled, "actually_text.pptx").valid)

    def test_json_must_be_parseable_and_non_empty(self) -> None:
        cases = {
            "empty.json": ("", False),
            "blank_object.json": ("{}", False),
            "blank_list.json": ("[]", False),
            "broken.json": ("{not json", False),
            "scalar.json": ("42", False),
            "good.json": ('{"a": 1}', True),
        }
        for name, (body, expected) in cases.items():
            with self.subTest(name=name):
                path = self.root / name
                path.write_text(body, encoding="utf-8")
                result = self._validate(
                    path, name, validator_ids=("artifact_file_v1", "json_nonempty_v1")
                )
                self.assertEqual(result.valid, expected, result.reason)

    def test_csv_tsv_and_html_basic_structure(self) -> None:
        empty_csv = self.root / "empty.csv"
        empty_csv.write_text("\n\n", encoding="utf-8")
        self.assertFalse(self._validate(empty_csv, "empty.csv").valid)

        good_csv = self.root / "rows.csv"
        good_csv.write_text("a,b\n1,2\n", encoding="utf-8")
        self.assertTrue(self._validate(good_csv, "rows.csv").valid)

        good_tsv = self.root / "rows.tsv"
        good_tsv.write_text("a\tb\n1\t2\n", encoding="utf-8")
        self.assertTrue(self._validate(good_tsv, "rows.tsv").valid)

        no_tag_html = self.root / "plain.html"
        no_tag_html.write_text("no markup at all", encoding="utf-8")
        self.assertFalse(self._validate(no_tag_html, "plain.html").valid)

        good_html = self.root / "page.html"
        good_html.write_text("<html><body><p>hi</p></body></html>", encoding="utf-8")
        self.assertTrue(self._validate(good_html, "page.html").valid)

    def test_format_or_validator_without_a_host_owner_is_refused(self) -> None:
        binary = _write_pptx(self.root / "deck.pptx")
        self.assertFalse(self._validate(binary, "deck.exe").valid)
        self.assertFalse(self._validate(binary, "deck.pptx", validator_ids=()).valid)
        unowned = self._validate(binary, "deck.pptx", validator_ids=("ppi_result_v1",))
        self.assertFalse(unowned.valid)
        self.assertIn("completion_validator_unavailable", unowned.reason)

    def test_missing_file_is_not_a_completion(self) -> None:
        self.assertFalse(self._validate(self.root / "nope.pptx", "nope.pptx").valid)


# ---------------------------------------------------------------------------
# 3. Shared completion verdict (both Deep Agent protocols use this function)
# ---------------------------------------------------------------------------


class TestCompletionVerdict(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _verdict(self, contract, *, output_text="任务完成。", receipt=None):
        return finalize_runtime_completion(
            {"launch_contract_json": contract},
            output_text=output_text,
            persist_receipt=receipt or build_persist_receipt([], []),
        )

    def test_model_text_alone_never_satisfies_an_artifact_contract(self) -> None:
        verdict = self._verdict(_v3_artifact())
        self.assertFalse(verdict.ok)
        self.assertEqual(verdict.error_code, COMPLETION_ERROR_ARTIFACT_MISSING)
        self.assertEqual(verdict.failure_class, "execution")
        self.assertTrue(verdict.retryable)
        self.assertEqual(verdict.to_trace()["qualifying_count"], 0)

    def test_valid_persisted_artifact_completes(self) -> None:
        deck = _write_pptx(self.root / "deck.pptx")
        receipt = build_persist_receipt(
            [{"path": "deck.pptx"}], [_persisted(deck, "deck.pptx")]
        )
        verdict = self._verdict(_v3_artifact(), receipt=receipt)
        self.assertTrue(verdict.ok)
        self.assertEqual(verdict.qualifying_count, 1)
        self.assertIsNone(verdict.error_code)

    def test_forged_artifact_is_invalid_not_missing(self) -> None:
        forged = _write_pptx(self.root / "deck.pptx", valid=False)
        receipt = build_persist_receipt(
            [{"path": "deck.pptx"}], [_persisted(forged, "deck.pptx")]
        )
        verdict = self._verdict(_v3_artifact(), receipt=receipt)
        self.assertFalse(verdict.ok)
        self.assertEqual(verdict.error_code, COMPLETION_ERROR_ARTIFACT_INVALID)
        self.assertTrue(verdict.retryable)

    def test_pre_filter_rejection_of_a_declared_format_is_invalid(self) -> None:
        receipt = build_persist_receipt(
            [],
            [],
            rejected=[{"path": "deck.pptx", "validation": {"reason": "zip_signature_missing"}}],
        )
        verdict = self._verdict(_v3_artifact(), receipt=receipt)
        self.assertEqual(verdict.error_code, COMPLETION_ERROR_ARTIFACT_INVALID)

    def test_wrong_format_is_a_format_mismatch(self) -> None:
        pdf = self.root / "report.pdf"
        pdf.write_bytes(b"%PDF-1.7\n")
        receipt = build_persist_receipt(
            [{"path": "report.pdf"}], [_persisted(pdf, "report.pdf")]
        )
        verdict = self._verdict(_v3_artifact(), receipt=receipt)
        self.assertFalse(verdict.ok)
        self.assertEqual(verdict.error_code, COMPLETION_ERROR_ARTIFACT_FORMAT_MISMATCH)

    def test_valid_file_that_failed_to_persist_is_distinguishable_from_missing(self) -> None:
        receipt = build_persist_receipt([{"path": "deck.pptx"}], [])
        verdict = self._verdict(_v3_artifact(), receipt=receipt)
        self.assertFalse(verdict.ok)
        self.assertEqual(verdict.error_code, COMPLETION_ERROR_ARTIFACT_PERSIST_FAILED)
        self.assertEqual(verdict.to_trace()["persist_failure_count"], 1)

    def test_min_count_two_counts_only_qualifying_artifacts(self) -> None:
        contract = _v3_artifact(completion={"min_count": 2})
        deck = _write_pptx(self.root / "deck.pptx")
        notes = [self.root / f"note{i}.txt" for i in range(3)]
        for note in notes:
            note.write_text("notes", encoding="utf-8")
        candidates = [{"path": "deck.pptx"}] + [{"path": p.name} for p in notes]
        persisted = [_persisted(deck, "deck.pptx")] + [
            _persisted(p, p.name) for p in notes
        ]
        one_deck = self._verdict(contract, receipt=build_persist_receipt(candidates, persisted))
        self.assertFalse(one_deck.ok)
        self.assertEqual(one_deck.qualifying_count, 1)
        self.assertEqual(one_deck.error_code, COMPLETION_ERROR_ARTIFACT_FORMAT_MISMATCH)

        second = _write_pptx(self.root / "deck2.pptx")
        two_decks = self._verdict(
            contract,
            receipt=build_persist_receipt(
                [{"path": "deck.pptx"}, {"path": "deck2.pptx"}],
                [_persisted(deck, "deck.pptx"), _persisted(second, "deck2.pptx")],
            ),
        )
        self.assertTrue(two_decks.ok)
        self.assertEqual(two_decks.qualifying_count, 2)

    def test_rescued_provenance_is_recorded_and_still_completes(self) -> None:
        deck = _write_pptx(self.root / "deck.pptx")
        receipt = build_persist_receipt(
            [{"path": "deck.pptx"}],
            [_persisted(deck, "deck.pptx")],
            rescued=["/output/deck.pptx"],
        )
        verdict = self._verdict(_v3_artifact(), receipt=receipt)
        self.assertTrue(verdict.ok)
        self.assertEqual(verdict.to_trace()["rescued_count"], 1)

    def test_text_contract_succeeds_without_files_and_fails_on_empty_output(self) -> None:
        ok = self._verdict(_v3_text(), output_text="这是一个正常的文本答复")
        self.assertTrue(ok.ok)
        self.assertEqual(ok.kind, "text")

        empty = self._verdict(_v3_text(), output_text="   \n ")
        self.assertFalse(empty.ok)
        self.assertEqual(empty.error_code, COMPLETION_ERROR_OUTPUT_TEXT_MISSING)
        self.assertEqual(empty.failure_class, "execution")

    def test_legacy_and_missing_contracts_are_not_enforced_by_the_runtime(self) -> None:
        for contract, status in (
            ({"contract_schema_version": "v2", "mode": "chat", "result_surface": "chat_session"},
             COMPLETION_STATUS_LEGACY_V2),
            (None, COMPLETION_STATUS_MISSING),
        ):
            with self.subTest(status=status):
                verdict = self._verdict(contract, output_text="")
                self.assertTrue(verdict.ok)
                self.assertFalse(verdict.enforced)
                self.assertEqual(verdict.contract_status, status)

    def test_broken_v3_contract_is_a_non_retryable_config_failure(self) -> None:
        verdict = self._verdict(
            {**_v3_artifact(), "completion": {"schema_version": "completion_v1", "kind": "artifact",
                                              "min_count": 99, "formats": ["pptx"],
                                              "validator_ids": ["artifact_file_v1"]}}
        )
        self.assertFalse(verdict.ok)
        self.assertEqual(verdict.error_code, COMPLETION_ERROR_INVALID)
        self.assertEqual(verdict.failure_class, "config")
        self.assertFalse(verdict.retryable)


# ---------------------------------------------------------------------------
# 4. Runtime wiring — both Deep Agent protocols
# ---------------------------------------------------------------------------


class TestToolRuntimeCompletionFinalizer(unittest.TestCase):
    """tool_runtime_v1 — the protocol the real incident ran on."""

    def _run(self, *, contract, llm_content, tmpdir):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        staged_root = Path(tmpdir)
        input_dir = staged_root / "input"
        input_dir.mkdir(exist_ok=True)
        settings = SimpleNamespace(
            sandbox_image="skill-runtime:latest",
            sandbox_timeout_seconds=120,
            storage_root=str(staged_root),
            sandbox_staged_dir=staged_root,
        )
        with patch(
            "app.services.deep_agent_tool_runtime_service.get_settings", return_value=settings
        ), patch(
            "app.services.deep_agent_tool_runtime_service.stage_input_files", return_value=input_dir
        ), patch(
            "app.services.deep_agent_tool_runtime_service.cleanup_staged_dir"
        ), patch(
            "app.services.general_task_service._call_llm_with_tools",
            return_value={"content": llm_content, "tool_calls": []},
        ):
            return run_tool_runtime_agent(
                run_id="run-completion-tool-runtime",
                system_prompt="system",
                user_input="查找济南人口增长数据并做成 PPT",
                bound_files=[],
                agent_policy={"max_steps": 3},
                version_meta={
                    "skill_id": "pptx-test",
                    "skill_version_id": "sv-pptx",
                    "bundle_root_path": "/bundle",
                    "launch_contract_json": contract,
                },
            )

    def test_declared_pptx_child_cannot_succeed_on_model_text_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            result = self._run(
                contract=_v3_artifact(), llm_content="任务完成。", tmpdir=tmpdir
            )

        # The exact incident shape: output="任务完成。", artifacts=[], status=success.
        self.assertEqual(result["artifacts"], [])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error_code"], COMPLETION_ERROR_ARTIFACT_MISSING)
        self.assertEqual(result["failure_class"], "execution")
        self.assertTrue(result["retryable"])
        self.assertEqual(result["completion_contract_status"], COMPLETION_STATUS_VALID_V3)
        completion_trace = result["trace"]["completion_contract"]
        self.assertTrue(completion_trace["enforced"])
        self.assertEqual(completion_trace["qualifying_count"], 0)
        self.assertIn(
            "completion_contract_failed:required_artifact_missing", result["warnings"]
        )

    def test_text_child_still_succeeds_without_any_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            result = self._run(
                contract=_v3_text(), llm_content="济南 2024 年常住人口约 944 万。", tmpdir=tmpdir
            )

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["artifacts"], [])
        self.assertNotIn("error_code", result)
        self.assertEqual(result["trace"]["completion_contract"]["kind"], "text")

    def test_failure_metadata_survives_the_persisted_trace_into_the_parent(self) -> None:
        """The child raises before returning, so the run row is the only carrier.

        This walks the real path end to end — runtime result → the trace payload
        general_task_service persists → the parent's reader — instead of asserting
        the two ends separately and assuming they line up.
        """
        from app.core.database import dumps_json
        from app.services.tool_runtime.orchestration_tools import (
            _child_completion_failure_metadata,
        )
        from app.services.trace_view_service import build_general_run_trace_payload

        with tempfile.TemporaryDirectory() as tmpdir:
            result = self._run(
                contract=_v3_artifact(), llm_content="任务完成。", tmpdir=tmpdir
            )

        unified = build_general_run_trace_payload(
            runtime_mode="deep_agent",
            agent_trace=result["trace"],
            warnings=result["warnings"],
            error_stage="execution",
        )
        snapshot = {
            "status": "failed",
            "error_text": result["error"],
            "trace_json": dumps_json(unified),
        }

        self.assertEqual(
            _child_completion_failure_metadata(snapshot),
            {
                "error_code": COMPLETION_ERROR_ARTIFACT_MISSING,
                "failure_class": "execution",
                "retryable": True,
                "completion_contract_status": COMPLETION_STATUS_VALID_V3,
            },
        )

    def test_legacy_version_keeps_its_existing_runtime_behaviour(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            result = self._run(
                contract={"contract_schema_version": "v2", "mode": "chat",
                          "result_surface": "chat_session"},
                llm_content="任务完成。",
                tmpdir=tmpdir,
            )

        self.assertEqual(result["status"], "success")
        self.assertFalse(result["trace"]["completion_contract"]["enforced"])
        self.assertEqual(
            result["trace"]["completion_contract"]["status"], COMPLETION_STATUS_LEGACY_V2
        )


class TestCodeBlockRuntimeCompletionFinalizer(unittest.TestCase):
    """code_block_v1 — the second Deep Agent protocol that also emits files."""

    def _run(self, *, contract, llm_output, artifacts, tmpdir, make_files=None):
        from app.services.general_agent_runtime_service import run_deep_agent

        staged_root = Path(tmpdir) / "staged"
        storage_root = Path(tmpdir) / "storage"
        input_dir = Path(tmpdir) / "input"
        input_dir.mkdir(parents=True, exist_ok=True)
        settings = MagicMock(
            sandbox_image="python:3.11-slim",
            sandbox_timeout_seconds=30,
            sandbox_staged_dir=str(staged_root),
            storage_root=str(storage_root),
            sandbox_host_storage_root="",
            deep_agent_planning=True,
            deep_agent_context_compression=False,
        )
        session = MagicMock()
        session.__enter__ = MagicMock(return_value=session)
        session.__exit__ = MagicMock(return_value=False)
        session.last_stdout_was_truncated = False
        session.backend_name = "docker"
        session.start_ms = 0

        output_dir = staged_root / "run-completion-code-block" / "output"

        def collect(_path):
            output_dir.mkdir(parents=True, exist_ok=True)
            if make_files:
                make_files(output_dir)
            return list(artifacts)

        session.collect_output_artifacts.side_effect = collect

        with patch(f"{_AGENT_SVC}.get_settings", return_value=settings), patch(
            f"{_AGENT_SVC}.stage_input_files", return_value=input_dir
        ), patch(f"{_AGENT_SVC}.cleanup_staged_dir"), patch(
            "app.services.sandbox_backend_adapter.create_sandbox_session", return_value=session
        ), _patch_llm_messages(return_value=llm_output):
            return run_deep_agent(
                run_id="run-completion-code-block",
                system_prompt="system",
                user_input="做一个 PPT",
                bound_files=[],
                agent_policy={"max_steps": 1},
                version_meta={
                    "skill_id": "sk-code-block",
                    "skill_version_id": "sv-code-block",
                    "launch_contract_json": contract,
                },
            )

    def test_artifact_contract_without_files_fails_the_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            result = self._run(
                contract=_v3_artifact(), llm_output="任务完成。", artifacts=[], tmpdir=tmpdir
            )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error_code"], COMPLETION_ERROR_ARTIFACT_MISSING)
        self.assertEqual(result["failure_class"], "execution")
        self.assertTrue(result["retryable"])
        self.assertTrue(result["trace"]["completion_contract"]["enforced"])

    def test_artifact_contract_with_a_real_pptx_succeeds(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            result = self._run(
                contract=_v3_artifact(),
                llm_output="已生成 PPT。",
                artifacts=[{"name": "deck.pptx", "path": "deck.pptx", "size_bytes": 512}],
                tmpdir=tmpdir,
                make_files=lambda out: _write_pptx(out / "deck.pptx"),
            )

        self.assertNotIn("status", result)
        self.assertNotIn("error_code", result)
        self.assertEqual([a["name"] for a in result["artifacts"]], ["deck.pptx"])
        trace = result["trace"]["completion_contract"]
        self.assertEqual(trace["qualifying_count"], 1)
        self.assertEqual(trace["persisted_count"], 1)

    def test_forged_pptx_fails_the_run_on_the_code_block_protocol_too(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            result = self._run(
                contract=_v3_artifact(),
                llm_output="已生成 PPT。",
                artifacts=[{"name": "deck.pptx", "path": "deck.pptx", "size_bytes": 12}],
                tmpdir=tmpdir,
                make_files=lambda out: _write_pptx(out / "deck.pptx", valid=False),
            )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error_code"], COMPLETION_ERROR_ARTIFACT_INVALID)

    def test_legacy_version_is_unchanged_on_the_code_block_protocol(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            result = self._run(
                contract=None, llm_output="任务完成。", artifacts=[], tmpdir=tmpdir
            )

        self.assertNotIn("status", result)
        self.assertFalse(result["trace"]["completion_contract"]["enforced"])


# ---------------------------------------------------------------------------
# 5. Activation parity — every route into published/active runs one gate
# ---------------------------------------------------------------------------


class TestActivationGateParity(unittest.TestCase):
    def _assert(self, contract, *, output_object_types_json='["artifact"]'):
        from app.services.skill_normalizer.publish_gate import assert_child_completion_contract

        version = {
            "skill_version_id": "sv-1",
            "skill_id": "sk-1",
            "launch_contract_json": contract,
            "output_object_types_json": output_object_types_json,
            "evidence_convergence_json": None,
        }
        return assert_child_completion_contract(None, version, caller="test")

    def test_valid_v3_and_legacy_versions_pass_the_gate(self) -> None:
        self.assertEqual(self._assert(_v3_artifact()), COMPLETION_STATUS_VALID_V3)
        self.assertEqual(self._assert(_v3_text()), COMPLETION_STATUS_VALID_V3)
        # Legacy stays publishable — it just is not delegatable.
        self.assertEqual(
            self._assert({"contract_schema_version": "v2", "mode": "chat",
                          "result_surface": "chat_session"}),
            COMPLETION_STATUS_LEGACY_V2,
        )
        self.assertEqual(self._assert(None), COMPLETION_STATUS_MISSING)

    def test_broken_v3_is_rejected_at_publish(self) -> None:
        from app.services.skill_normalizer.publish_gate_errors import PublishGateError

        with self.assertRaises(PublishGateError) as ctx:
            self._assert(_v3_artifact(completion={"min_count": 0}))
        self.assertIn("rejected_completion_contract_invalid", str(ctx.exception))

    def test_unowned_validator_is_rejected_at_publish(self) -> None:
        from app.services.skill_normalizer.publish_gate_errors import PublishGateError

        with self.assertRaises(PublishGateError) as ctx:
            self._assert(
                _v3_artifact(
                    export_formats=["json"],
                    completion={"formats": ["json"], "validator_ids": ["artifact_file_v1"]},
                )
            )
        self.assertIn("rejected_completion_validator_unavailable", str(ctx.exception))

    def test_structured_json_without_family_validator_is_rejected_at_publish(self) -> None:
        from app.services.skill_normalizer.publish_gate_errors import PublishGateError

        with self.assertRaises(PublishGateError):
            self._assert(
                _v3_artifact(
                    export_formats=["json"],
                    completion={
                        "formats": ["json"],
                        "validator_ids": ["artifact_file_v1", "json_nonempty_v1"],
                    },
                ),
                output_object_types_json='["ppi_prescription_result"]',
            )

    def test_structured_non_json_deliverable_is_also_rejected_at_publish(self) -> None:
        from app.services.skill_normalizer.publish_gate_errors import PublishGateError

        with self.assertRaises(PublishGateError) as ctx:
            self._assert(
                _v3_artifact(), output_object_types_json='["ppi_prescription_result"]'
            )
        self.assertIn("rejected_completion_validator_unavailable", str(ctx.exception))

    def test_every_activation_route_calls_the_shared_gate(self) -> None:
        """A published row must not be mintable through a route that skips the gate."""
        import inspect

        from app.services import bootstrap, content_deployment_service, skill_service
        from app.services.skill_normalizer import publish_gate

        self.assertNotIn("create_skill_version", inspect.getsource(bootstrap))
        self.assertIn("publish_version", inspect.getsource(content_deployment_service))
        for module in (skill_service, publish_gate):
            with self.subTest(module=module.__name__):
                self.assertIn(
                    "assert_child_completion_contract", inspect.getsource(module)
                )

    def test_a_row_that_slipped_past_a_write_gate_is_still_refused_at_read(self) -> None:
        # Hand-built illegal row: published, but the resolver re-derives the
        # mandatory validators and fails closed regardless of publish state.
        smuggled = _v3_artifact(
            export_formats=["json"],
            completion={"formats": ["json"], "validator_ids": ["artifact_file_v1"]},
        )
        resolution = resolve_completion_contract(smuggled, {"output_object_types_json": '["artifact"]'})
        self.assertEqual(resolution.status, COMPLETION_STATUS_VALIDATOR_UNAVAILABLE)
        self.assertFalse(resolution.is_valid_v3)


# ---------------------------------------------------------------------------
# 6. Backfill must never resurrect a failed run's files
# ---------------------------------------------------------------------------


class TestSessionArtifactBackfillSuccessOnly(unittest.TestCase):
    def test_run_scan_is_restricted_to_successful_runs(self) -> None:
        from app.services.session_artifact_backfill import backfill_run_batch

        captured: dict[str, str] = {}

        def fake_fetch_all(_conn, query, _params=None):
            captured["query"] = str(query)
            return []

        with patch(
            "app.services.session_artifact_backfill.fetch_all", side_effect=fake_fetch_all
        ):
            report = backfill_run_batch(MagicMock(), batch_id="b-1")

        self.assertIn("status = 'success'", captured["query"])
        self.assertEqual(report.scanned_runs, 0)

    def test_failed_and_cancelled_runs_are_never_materialised(self) -> None:
        from app.services.session_artifact_backfill import backfill_run_batch

        rows = [
            {
                "run_id": "run-failed",
                "output": "任务完成。",
                "output_artifacts_json": '[{"name":"deck.pptx","path":"deck.pptx"}]',
                "options_json": '{"chat_session_id": "sess-1"}',
                "status": "failed",
            }
        ]

        def fake_fetch_all(_conn, query, _params=None):
            # The production query filters at the database; a stub that ignores
            # that filter proves nothing, so assert the filter is present and
            # honour it here.
            if "status = 'success'" not in str(query):
                raise AssertionError("backfill must filter on status = 'success'")
            return [row for row in rows if row["status"] == "success"]

        with patch(
            "app.services.session_artifact_backfill.fetch_all", side_effect=fake_fetch_all
        ), patch("app.services.session_artifact_service.create_artifact") as mock_create:
            report = backfill_run_batch(MagicMock(), batch_id="b-2")

        mock_create.assert_not_called()
        self.assertEqual(report.created_counts["from_run_file"], 0)
        self.assertEqual(report.created_counts["from_run_output"], 0)


if __name__ == "__main__":
    unittest.main()
