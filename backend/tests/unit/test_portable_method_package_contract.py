import json
import unittest
from app.services.portable_method_package_contract import build_checksums_manifest, compute_package_hash, normalize_package_path, validate_checksums_manifest


def _minimal_files():
    files = {'SKILL.md': b'general skill', 'skill.pkg.json': b'{}', 'reference.txt': b'content'}
    files['checksums.json'] = json.dumps(build_checksums_manifest(files)).encode()
    return files


class PackageChecksumTests(unittest.TestCase):
    def test_checksums_detect_mismatch_and_missing_entries(self) -> None:
        files = _minimal_files()
        checksums = json.loads(files["checksums.json"].decode("utf-8"))
        checksums["files"][0]["sha256"] = "sha256:" + "0" * 64
        checksums["files"] = checksums["files"][:-1]

        issues = validate_checksums_manifest(checksums, files)
        codes = {issue.code for issue in issues}

        self.assertIn("checksum_mismatch", codes)
        self.assertIn("checksum_missing_for_file", codes)

    def test_package_hash_ignores_manifest_package_hash_value(self) -> None:
        files = _minimal_files()
        manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
        manifest["package_hash"] = "sha256:" + "1" * 64
        files["skill.pkg.json"] = json.dumps(manifest, sort_keys=True).encode("utf-8")
        first = compute_package_hash(files)

        manifest["package_hash"] = "sha256:" + "2" * 64
        files["skill.pkg.json"] = json.dumps(manifest, sort_keys=True).encode("utf-8")
        second = compute_package_hash(files)

        self.assertEqual(first, second)
        self.assertTrue(first.startswith("sha256:"))

    def test_normalize_package_path_rejects_traversal(self) -> None:
        self.assertEqual(normalize_package_path("source/runtime_bundle.json"), "source/runtime_bundle.json")
        with self.assertRaises(ValueError):
            normalize_package_path("../runtime_bundle.json")
