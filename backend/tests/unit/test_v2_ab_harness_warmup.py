"""Unit tests for the A/B acceptance harness PDF parser warm-up.

The warm-up must mirror the production parse_pdf node: resolve files via
``app.core.storage.require_local_path`` so storage_key-first, strict-mode,
and legacy fallback all behave identically. Hand-rolling Path(stored_path)
would silently parse a different file than the workflow on rows where
storage_key is the source of truth or storage_backend != local.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# Add the scripts directory so we can import the harness module under test.
_SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))


def _import_harness():
    import importlib

    return importlib.import_module("run_v2_fixture_ab_acceptance")


class WarmPdfParserResolvesViaRequireLocalPath(unittest.TestCase):
    """The warm-up must hand the row to require_local_path; never construct
    Path(stored_path) directly."""

    def _fake_conn_ctx(self, row):
        """Build a context manager that yields a stub conn for get_conn()."""
        ctx = MagicMock()
        ctx.__enter__.return_value = MagicMock(name="conn")
        ctx.__exit__.return_value = False
        # Single-shot context: the harness only opens get_conn once for the
        # SELECT, so a fresh MagicMock per call is fine.
        return ctx

    def test_warmup_uses_require_local_path_not_stored_path(self) -> None:
        """When storage_key is present and stored_path is empty, warm-up
        must still succeed by going through require_local_path. The
        previous implementation read row['stored_path'] directly and
        bailed out if it was empty — which would happen on any row where
        the resolver was meant to take over."""
        harness = _import_harness()

        row = {
            "file_id": "fid-1",
            "storage_backend": "local",
            "storage_key": "uploads/fid-1.pdf",
            "stored_path": None,            # <-- empty on purpose
            "original_name": "fid-1.pdf",
        }
        resolved = MagicMock(spec=Path)
        resolved.exists.return_value = True

        warm_result = MagicMock(text="dummy text", parse_status="success_test")

        with patch("app.core.database.get_conn", return_value=self._fake_conn_ctx(row)), \
             patch("app.core.database.fetch_one", return_value=row), \
             patch("app.core.storage.require_local_path", return_value=resolved) as mock_resolve, \
             patch("app.parsing.pdf_router.parse_pdf_routed", return_value=warm_result) as mock_parse:
            length, status = harness._warm_pdf_parser("fid-1")

        # require_local_path was called with the FULL row dict, not just
        # stored_path. This is the key invariant.
        self.assertEqual(mock_resolve.call_count, 1)
        passed_row = mock_resolve.call_args.args[0]
        self.assertEqual(passed_row["file_id"], "fid-1")
        self.assertEqual(passed_row["storage_backend"], "local")
        self.assertEqual(passed_row["storage_key"], "uploads/fid-1.pdf")

        # parse_pdf_routed was called three times (cold + warm_a + warm_b)
        # and each time on the resolver-returned path.
        self.assertEqual(mock_parse.call_count, 3)
        for call in mock_parse.call_args_list:
            self.assertIs(call.args[0], resolved)

        self.assertEqual(length, len("dummy text"))
        self.assertEqual(status, "success_test")

    def test_warmup_propagates_resolver_error(self) -> None:
        """If require_local_path raises FileResolverError (e.g.
        STRICT_MODE_REQUIRES_STORAGE_KEY, VIRTUAL_FILE_HAS_NO_SOURCE_CONTENT),
        the harness must surface it as a SystemExit naming the file_id and
        the resolver reason — not silently fall back to stored_path."""
        harness = _import_harness()
        from app.core.storage import FileResolverError

        row = {
            "file_id": "fid-2",
            "storage_backend": "virtual",
            "storage_key": None,
            "stored_path": "/tmp/legacy.pdf",
            "original_name": "fid-2.pdf",
        }

        def _raise(*_a, **_kw):
            raise FileResolverError("VIRTUAL_FILE_HAS_NO_SOURCE_CONTENT")

        with patch("app.core.database.get_conn", return_value=self._fake_conn_ctx(row)), \
             patch("app.core.database.fetch_one", return_value=row), \
             patch("app.core.storage.require_local_path", side_effect=_raise), \
             patch("app.parsing.pdf_router.parse_pdf_routed") as mock_parse:
            with self.assertRaises(SystemExit) as ctx:
                harness._warm_pdf_parser("fid-2")

        msg = str(ctx.exception)
        self.assertIn("fid-2", msg)
        self.assertIn("VIRTUAL_FILE_HAS_NO_SOURCE_CONTENT", msg)
        # Parse must NOT be attempted when the resolver fails.
        self.assertEqual(mock_parse.call_count, 0)

    def test_warmup_does_not_use_stored_path_when_storage_key_set(self) -> None:
        """When storage_key is the resolver's source of truth, the warm-up
        must use whatever path require_local_path returns — even if it
        differs from stored_path. This catches the historical regression
        where stored_path could point to a stale legacy location while
        storage_key resolved to the canonical location."""
        harness = _import_harness()

        row = {
            "file_id": "fid-3",
            "storage_backend": "local",
            "storage_key": "uploads/canonical/fid-3.pdf",
            "stored_path": "/tmp/legacy/fid-3.pdf",   # diverges from resolver
            "original_name": "fid-3.pdf",
        }
        canonical = MagicMock(spec=Path)
        canonical.exists.return_value = True
        warm_result = MagicMock(text="canonical", parse_status="success_test")

        with patch("app.core.database.get_conn", return_value=self._fake_conn_ctx(row)), \
             patch("app.core.database.fetch_one", return_value=row), \
             patch("app.core.storage.require_local_path", return_value=canonical), \
             patch("app.parsing.pdf_router.parse_pdf_routed", return_value=warm_result) as mock_parse:
            harness._warm_pdf_parser("fid-3")

        # All three parse calls must be on the resolver-returned path,
        # never on the row's stored_path.
        for call in mock_parse.call_args_list:
            self.assertIs(call.args[0], canonical)

    def test_warmup_aborts_on_warm_a_warm_b_drift(self) -> None:
        """Self-validation: if the second and third parses disagree, the
        harness must SystemExit so future parser-introduced nondeterminism
        can't sneak past the gate. Cold (first) parse is allowed to differ
        — that's the warm-up transition."""
        harness = _import_harness()

        row = {
            "file_id": "fid-4",
            "storage_backend": "local",
            "storage_key": "uploads/fid-4.pdf",
            "stored_path": None,
            "original_name": "fid-4.pdf",
        }
        path = MagicMock(spec=Path)
        path.exists.return_value = True
        results = [
            MagicMock(text="cold-output", parse_status="success_a"),
            MagicMock(text="warm-output-1", parse_status="success_b"),
            MagicMock(text="warm-output-DIFFERENT", parse_status="success_b"),  # warm_b drifts
        ]

        with patch("app.core.database.get_conn", return_value=self._fake_conn_ctx(row)), \
             patch("app.core.database.fetch_one", return_value=row), \
             patch("app.core.storage.require_local_path", return_value=path), \
             patch("app.parsing.pdf_router.parse_pdf_routed", side_effect=results):
            with self.assertRaises(SystemExit) as ctx:
                harness._warm_pdf_parser("fid-4")

        self.assertIn("non-determinism", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
