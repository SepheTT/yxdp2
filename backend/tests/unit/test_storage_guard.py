from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


def _load_guard_module():
    repo_root = Path(__file__).resolve().parents[3]
    module_path = repo_root / "tools" / "check_storage_guard.py"
    spec = importlib.util.spec_from_file_location("check_storage_guard", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class TestStorageGuard(unittest.TestCase):
    def test_scan_repo_reports_disallowed_match(self):
        module = _load_guard_module()

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            file_path = root / "backend" / "app" / "demo.py"
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text('value = Path(row["stored_path"])\n', encoding="utf-8")

            findings = module.scan_repo(root / "backend" / "app", {
                "path_stored_path": set(),
                "direct_stored_path_io": set(),
                "normalize_stored_path": set(),
                "import_normalize_stored_path": set(),
                "insert_into_files": set(),
            })

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["rule"], "path_stored_path")

    def test_allowlist_suppresses_known_match(self):
        module = _load_guard_module()

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            file_path = root / "backend" / "app" / "demo.py"
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text('execute("INSERT INTO files")\n', encoding="utf-8")

            findings = module.scan_repo(root / "backend" / "app", {
                "path_stored_path": set(),
                "direct_stored_path_io": set(),
                "normalize_stored_path": set(),
                "import_normalize_stored_path": set(),
                "insert_into_files": {"backend/app/demo.py"},
            })

        self.assertEqual(findings, [])

    def test_load_allowlist_accepts_json_yaml(self):
        module = _load_guard_module()

        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "allowlist.yml"
            path.write_text(
                json.dumps(
                    {
                        "path_stored_path": ["backend/app/a.py"],
                        "direct_stored_path_io": [],
                        "normalize_stored_path": [],
                        "import_normalize_stored_path": [],
                        "insert_into_files": [],
                    }
                ),
                encoding="utf-8",
            )
            allowlist = module.load_allowlist(path)

        self.assertIn("backend/app/a.py", allowlist["path_stored_path"])

    def test_scan_repo_reports_aliased_normalize_import_without_allowlist(self):
        module = _load_guard_module()

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            file_path = root / "backend" / "app" / "demo.py"
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(
                "from app.core.config import normalize_stored_path as _norm\nvalue = _norm(path)\n",
                encoding="utf-8",
            )

            findings = module.scan_repo(root / "backend" / "app", {
                "path_stored_path": set(),
                "direct_stored_path_io": set(),
                "normalize_stored_path": set(),
                "import_normalize_stored_path": set(),
                "insert_into_files": set(),
            })

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["rule"], "import_normalize_stored_path")

    def test_scan_repo_reports_direct_stored_path_io(self):
        module = _load_guard_module()

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            file_path = root / "backend" / "app" / "demo.py"
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text('payload = open(row["stored_path"], "rb").read()\n', encoding="utf-8")

            findings = module.scan_repo(root / "backend" / "app", {
                "path_stored_path": set(),
                "direct_stored_path_io": set(),
                "normalize_stored_path": set(),
                "import_normalize_stored_path": set(),
                "insert_into_files": set(),
            })

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["rule"], "direct_stored_path_io")

    def test_scan_repo_reports_multiline_direct_stored_path_io(self):
        module = _load_guard_module()

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            file_path = root / "backend" / "app" / "demo.py"
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(
                'payload = open(\n    row["stored_path"],\n    "rb",\n).read()\n',
                encoding="utf-8",
            )

            findings = module.scan_repo(root / "backend" / "app", {
                "path_stored_path": set(),
                "direct_stored_path_io": set(),
                "normalize_stored_path": set(),
                "import_normalize_stored_path": set(),
                "insert_into_files": set(),
            })

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["rule"], "direct_stored_path_io")

    def test_scan_repo_reports_pandas_stored_path_io(self):
        module = _load_guard_module()

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            file_path = root / "backend" / "app" / "demo.py"
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text('frame = pd.read_csv(row["stored_path"])\n', encoding="utf-8")

            findings = module.scan_repo(root / "backend" / "app", {
                "path_stored_path": set(),
                "direct_stored_path_io": set(),
                "normalize_stored_path": set(),
                "import_normalize_stored_path": set(),
                "insert_into_files": set(),
            })

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["rule"], "direct_stored_path_io")

    def test_scan_repo_reports_subprocess_stored_path_io(self):
        module = _load_guard_module()

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            file_path = root / "backend" / "app" / "demo.py"
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text('subprocess.run(["pdftotext", row["stored_path"]])\n', encoding="utf-8")

            findings = module.scan_repo(root / "backend" / "app", {
                "path_stored_path": set(),
                "direct_stored_path_io": set(),
                "normalize_stored_path": set(),
                "import_normalize_stored_path": set(),
                "insert_into_files": set(),
            })

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["rule"], "direct_stored_path_io")

    def test_scan_repo_reports_fitz_stored_path_io(self):
        module = _load_guard_module()

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            file_path = root / "backend" / "app" / "demo.py"
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text('doc = fitz.open(row["stored_path"])\n', encoding="utf-8")

            findings = module.scan_repo(root / "backend" / "app", {
                "path_stored_path": set(),
                "direct_stored_path_io": set(),
                "normalize_stored_path": set(),
                "import_normalize_stored_path": set(),
                "insert_into_files": set(),
            })

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["rule"], "direct_stored_path_io")
