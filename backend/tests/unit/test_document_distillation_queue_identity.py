"""Contract for document-distillation queue ownership.

The failure this closes: two worktrees ran the same code against one hard-coded
ARQ queue, so a stale worker from another checkout claimed a job the canonical
backend had just submitted and returned ``stale_job_ignored`` without parsing
anything — leaving the run persisted as ``queued`` with no current source.

Namespacing the queue *name* alone would not have fixed it. ARQ keys the job
payload, the in-progress marker, the result and the retry counter globally
(``arq:job:<job_id>`` and friends, see ``arq.constants``) and ``Job.status()``
reads result -> in-progress -> the given queue ZSET. So these tests pin that the
namespace reaches the job id too, and that every unproven or partial identity
fails closed instead of guessing.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services.document_distillation_queue_identity import (  # noqa: E402
    JOB_ID_PREFIX,
    LEGACY_PAYLOAD_VERSION,
    LEGACY_QUEUE_NAME,
    MODE_INVALID,
    MODE_LEGACY,
    MODE_NAMESPACED,
    NAMESPACED_PAYLOAD_VERSION,
    QUEUE_IDENTITY_SCHEMA_VERSION,
    DocumentDistillationQueueIdentityError,
    classify_persisted_identity,
    identity_matches,
    identity_mismatch_diagnostic,
    normalize_runtime_id,
    parse_job_id,
    resolve_queue_identity,
)


class RuntimeIdValidationTests(unittest.TestCase):
    def test_unset_and_blank_are_legacy_not_a_forged_namespace(self) -> None:
        for raw in (None, "", "   "):
            with self.subTest(raw=raw):
                self.assertIsNone(normalize_runtime_id(raw))
                identity = resolve_queue_identity(raw)
                # Every field of the pre-namespace deployment surface, unchanged.
                self.assertEqual(identity.queue_name, LEGACY_QUEUE_NAME)
                self.assertEqual(identity.job_id_prefix, JOB_ID_PREFIX)
                self.assertEqual(identity.payload_version, LEGACY_PAYLOAD_VERSION)
                self.assertIsNone(identity.runtime_id)
                self.assertFalse(identity.namespaced)
                self.assertIsNone(identity.state_block())

    def test_legacy_job_id_format_is_preserved_exactly(self) -> None:
        identity = resolve_queue_identity(None)
        self.assertEqual(
            identity.job_id("distill-20260731-9d5c06012a", 4),
            "document-distillation:distill-20260731-9d5c06012a:4",
        )

    def test_illegal_explicit_values_fail_instead_of_falling_back(self) -> None:
        for raw in ("Local-Upper", "has space", "-leading", "a" * 65, "wörter", "a/b"):
            with self.subTest(raw=raw):
                with self.assertRaises(DocumentDistillationQueueIdentityError):
                    resolve_queue_identity(raw)

    def test_explicit_value_is_accepted_and_trimmed(self) -> None:
        identity = resolve_queue_identity("  local-9157e16fb50f8574f8a6  ")
        self.assertEqual(identity.runtime_id, "local-9157e16fb50f8574f8a6")


class QueueAndJobNamespacingTests(unittest.TestCase):
    def test_same_runtime_id_yields_one_queue_job_and_payload_version(self) -> None:
        first = resolve_queue_identity("local-aaaa")
        second = resolve_queue_identity("local-aaaa")
        self.assertEqual(first.queue_name, second.queue_name)
        self.assertEqual(first.job_id("run", 1), second.job_id("run", 1))
        self.assertEqual(first.payload_version, NAMESPACED_PAYLOAD_VERSION)

    def test_two_runtimes_collide_on_neither_queue_nor_global_job_keys(self) -> None:
        a = resolve_queue_identity("local-aaaa")
        b = resolve_queue_identity("local-bbbb")
        self.assertNotEqual(a.queue_name, b.queue_name)
        # The decisive one: ARQ's job/result/in-progress/retry keys are derived
        # from the job id, not the queue, so identical run/attempt numbers must
        # still produce different global keys.
        self.assertNotEqual(a.job_id("run", 1), b.job_id("run", 1))
        self.assertNotEqual(a.job_id_prefix, b.job_id_prefix)

    def test_namespaced_job_id_shape(self) -> None:
        identity = resolve_queue_identity("local-aaaa")
        self.assertEqual(identity.job_id("run-1", 3), "document-distillation:local-aaaa:run-1:3")
        self.assertEqual(identity.queue_name, "arq:document_distillation:local-aaaa")

    def test_state_block_is_complete_and_versioned(self) -> None:
        identity = resolve_queue_identity("local-aaaa")
        self.assertEqual(
            identity.state_block(),
            {
                "schema_version": QUEUE_IDENTITY_SCHEMA_VERSION,
                "runtime_id": "local-aaaa",
                "queue_name": "arq:document_distillation:local-aaaa",
            },
        )

    def test_receipt_carries_provenance_without_secrets(self) -> None:
        receipt = resolve_queue_identity("local-aaaa").receipt()
        self.assertEqual(receipt["mode"], MODE_NAMESPACED)
        self.assertEqual(
            set(receipt),
            {"schema_version", "mode", "runtime_id", "queue_name", "job_prefix", "payload_version"},
        )


class JobIdParsingTests(unittest.TestCase):
    def test_legacy_and_namespaced_shapes_are_unambiguous(self) -> None:
        legacy = parse_job_id("document-distillation:run-1:2")
        assert legacy is not None
        self.assertIsNone(legacy.runtime_id)
        self.assertEqual((legacy.run_id, legacy.attempt_no), ("run-1", 2))

        scoped = parse_job_id("document-distillation:local-aaaa:run-1:2")
        assert scoped is not None
        self.assertEqual(scoped.runtime_id, "local-aaaa")
        self.assertEqual((scoped.run_id, scoped.attempt_no), ("run-1", 2))

    def test_malformed_ids_are_rejected_not_guessed(self) -> None:
        for raw in (
            "",
            "document-distillation",
            "document-distillation:run-1",
            "document-distillation:run-1:2:3:4",
            "other-prefix:run-1:2",
            "document-distillation:run-1:not-a-number",
            "document-distillation:BAD-RUNTIME:run-1:2",
            "document-distillation::2",
        ):
            with self.subTest(raw=raw):
                self.assertIsNone(parse_job_id(raw))


class PersistedIdentityClassificationTests(unittest.TestCase):
    NAMESPACED_BLOCK = {
        "schema_version": QUEUE_IDENTITY_SCHEMA_VERSION,
        "runtime_id": "local-aaaa",
        "queue_name": "arq:document_distillation:local-aaaa",
    }

    def test_missing_block_with_legacy_job_id_is_legacy(self) -> None:
        verdict = classify_persisted_identity({"job_id": "document-distillation:run-1:2"})
        self.assertEqual(verdict.kind, MODE_LEGACY)
        self.assertTrue(verdict.valid)

    def test_missing_block_and_no_job_id_is_legacy(self) -> None:
        self.assertEqual(classify_persisted_identity({}).kind, MODE_LEGACY)
        self.assertEqual(classify_persisted_identity({"job_id": ""}).kind, MODE_LEGACY)

    def test_complete_block_with_matching_job_id_is_namespaced(self) -> None:
        verdict = classify_persisted_identity(
            {
                "job_id": "document-distillation:local-aaaa:run-1:2",
                "queue_identity": self.NAMESPACED_BLOCK,
            }
        )
        self.assertEqual(verdict.kind, MODE_NAMESPACED)
        self.assertEqual(verdict.runtime_id, "local-aaaa")

    def test_partial_or_conflicting_identities_fail_closed(self) -> None:
        cases = {
            "namespaced job id without a block": {
                "job_id": "document-distillation:local-aaaa:run-1:2"
            },
            "unparseable job id without a block": {"job_id": "legacy-freeform-job"},
            "block that is not an object": {"queue_identity": "local-aaaa"},
            "unknown block schema": {
                "queue_identity": {**self.NAMESPACED_BLOCK, "schema_version": "v99"}
            },
            "invalid runtime id in block": {
                "queue_identity": {**self.NAMESPACED_BLOCK, "runtime_id": "Local-Upper"}
            },
            "queue name that does not follow from the runtime id": {
                "queue_identity": {**self.NAMESPACED_BLOCK, "queue_name": "arq:something_else"}
            },
            "block and job id in different namespaces": {
                "job_id": "document-distillation:local-bbbb:run-1:2",
                "queue_identity": self.NAMESPACED_BLOCK,
            },
            "namespaced block with a legacy job id": {
                "job_id": "document-distillation:run-1:2",
                "queue_identity": self.NAMESPACED_BLOCK,
            },
        }
        for label, state in cases.items():
            with self.subTest(label):
                verdict = classify_persisted_identity(state)
                self.assertEqual(verdict.kind, MODE_INVALID, label)
                self.assertFalse(verdict.valid)
                self.assertTrue(verdict.reason, "an invalid identity must say why")


class IdentityMatchTests(unittest.TestCase):
    def test_only_the_same_mode_and_runtime_id_owns_a_run(self) -> None:
        legacy = resolve_queue_identity(None)
        a = resolve_queue_identity("local-aaaa")
        b = resolve_queue_identity("local-bbbb")
        legacy_state = classify_persisted_identity({"job_id": "document-distillation:run-1:1"})
        a_state = classify_persisted_identity(
            {
                "job_id": "document-distillation:local-aaaa:run-1:1",
                "queue_identity": {
                    "schema_version": QUEUE_IDENTITY_SCHEMA_VERSION,
                    "runtime_id": "local-aaaa",
                    "queue_name": "arq:document_distillation:local-aaaa",
                },
            }
        )
        invalid_state = classify_persisted_identity({"job_id": "garbage"})

        self.assertTrue(identity_matches(legacy_state, legacy))
        self.assertTrue(identity_matches(a_state, a))
        # The whole point: worktree B may not claim worktree A's run, and a
        # namespaced run may not be claimed by a legacy producer/worker either.
        self.assertFalse(identity_matches(a_state, b))
        self.assertFalse(identity_matches(a_state, legacy))
        self.assertFalse(identity_matches(legacy_state, a))
        self.assertFalse(identity_matches(invalid_state, legacy))
        self.assertFalse(identity_matches(invalid_state, a))

    def test_mismatch_diagnostic_is_identity_only(self) -> None:
        diagnostic = identity_mismatch_diagnostic(
            classify_persisted_identity({"job_id": "document-distillation:run-1:1"}),
            resolve_queue_identity("local-aaaa"),
            payload_runtime_id="local-bbbb",
            payload_version=NAMESPACED_PAYLOAD_VERSION,
        )
        self.assertEqual(diagnostic["expected_runtime_id"], "local-aaaa")
        self.assertEqual(diagnostic["observed_state_mode"], MODE_LEGACY)
        self.assertEqual(diagnostic["observed_payload_runtime_id"], "local-bbbb")
        # No document text, source path, token or environment may ever ride along.
        for key in diagnostic:
            self.assertTrue(
                key.startswith(("expected_", "observed_")) or key == "schema_version",
                f"unexpected diagnostic field {key}",
            )


class SettingsWiringTests(unittest.TestCase):
    """The resolver must be fed by config, and an illegal value must not start."""

    def test_settings_expose_the_runtime_id_and_reject_illegal_values(self) -> None:
        import os
        from unittest.mock import patch

        from app.core.config import get_settings

        with patch.dict(os.environ, {"DOCUMENT_DISTILLATION_RUNTIME_ID": "local-cccc"}, clear=False):
            get_settings.cache_clear()
            try:
                self.assertEqual(get_settings().document_distillation_runtime_id, "local-cccc")
            finally:
                get_settings.cache_clear()

        with patch.dict(os.environ, {"DOCUMENT_DISTILLATION_RUNTIME_ID": "NOT VALID"}, clear=False):
            get_settings.cache_clear()
            try:
                with self.assertRaises(DocumentDistillationQueueIdentityError):
                    get_settings()
            finally:
                get_settings.cache_clear()


if __name__ == "__main__":
    unittest.main()
