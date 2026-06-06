from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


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


if __name__ == "__main__":
    unittest.main()
