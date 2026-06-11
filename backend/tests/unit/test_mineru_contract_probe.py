from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "mineru_contract_probe.py"


def _load_probe_module():
    spec = importlib.util.spec_from_file_location("mineru_contract_probe", SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load mineru_contract_probe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MineruContractProbeTests(unittest.TestCase):
    def test_token_cli_help_warns_to_prefer_env(self) -> None:
        source = SCRIPT_PATH.read_text(encoding="utf-8")

        self.assertIn("Prefer MINERU_API_TOKEN env", source)
        self.assertIn("shell history/process lists", source)

    def test_url_host_redaction_drops_object_path_and_query(self) -> None:
        probe = _load_probe_module()

        object_path = "api-upload" + "/extract" + "/2026-06-06/object.pdf"
        query = "Sig" + "nature=secret"
        host = probe._url_host(f"https://mineru.oss-cn-shanghai.aliyuncs.com/{object_path}?{query}")

        self.assertEqual(host, "mineru.oss-cn-shanghai.aliyuncs.com")
        self.assertNotIn("api-upload", host)
        self.assertNotIn("Signature", host)
        self.assertNotIn("/", host)

    def test_cloud_mode_requires_token(self) -> None:
        probe = _load_probe_module()

        with tempfile.NamedTemporaryFile(suffix=".pdf") as fh:
            argv = ["mineru_contract_probe", "--file", fh.name]
            env = {"MINERU_API_TOKEN": "", "MINERU_API_BASE": "https://mineru.net"}
            with mock.patch.object(sys, "argv", argv), mock.patch.dict(probe.os.environ, env, clear=False):
                with self.assertRaises(SystemExit) as ctx:
                    probe.main()
        self.assertIn("token is required", str(ctx.exception))

    def test_selfhost_mode_no_token_omits_authorization_header(self) -> None:
        probe = _load_probe_module()

        # No token anywhere → Authorization header must be absent, and no token error raised.
        self.assertNotIn("Authorization", probe._selfhost_headers(""))
        self.assertEqual(probe._selfhost_headers("tok").get("Authorization"), "Bearer tok")

        captured: dict[str, object] = {}

        def _fake_urlopen(req, timeout=0):  # noqa: ANN001
            captured["headers"] = dict(req.headers)
            captured["url"] = req.full_url
            payload = json.dumps({"task_id": ""}).encode("utf-8")
            return _FakeResponse(payload)

        with tempfile.NamedTemporaryFile(suffix=".pdf") as fh:
            fh.write(b"%PDF-1.4 minimal")
            fh.flush()
            argv = [
                "mineru_contract_probe",
                "--selfhost",
                "--file",
                fh.name,
                "--api-base",
                "http://10.35.0.2:8000",
            ]
            env = {"MINERU_SELFHOST_TOKEN": ""}
            with mock.patch.object(sys, "argv", argv), mock.patch.dict(
                probe.os.environ, env, clear=False
            ), mock.patch.object(probe.urllib.request, "urlopen", _fake_urlopen):
                # task_id empty → returns 2 without raising on missing token.
                rc = probe.main()

        self.assertEqual(rc, 2)
        # POST /tasks went out without an Authorization header.
        header_keys = {k.lower() for k in captured.get("headers", {})}
        self.assertNotIn("authorization", header_keys)
        self.assertTrue(str(captured.get("url", "")).endswith("/tasks"))


class _FakeResponse:
    def __init__(self, payload: bytes) -> None:
        self._buf = io.BytesIO(payload)

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


if __name__ == "__main__":
    unittest.main()
