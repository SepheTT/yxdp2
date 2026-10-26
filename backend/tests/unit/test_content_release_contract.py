from __future__ import annotations

import json
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

from app.services.content_release_contract import (
    ContentReleaseError,
    build_checksums,
    build_manifest,
    canonical_json_bytes,
    desired_state_hash,
    extract_validated_content_archive,
    sha256_uri,
    validate_manifest,
    validate_content_archive,
)


class ContentReleaseContractTests(unittest.TestCase):
    def _asset(self) -> dict:
        return {
            "asset_type": "skill",
            "asset_key": "skill:sample_skill",
            "family": "general_workflow_v2",
            "content_hash": sha256_uri(b"method"),
            "required": True,
            "dependencies": [],
        }

    def _write_archive(
        self,
        root: Path,
        *,
        extra: dict[str, bytes] | None = None,
        override_payload: bytes | None = None,
        symlink: bool = False,
    ) -> Path:
        payload_path = "payload/skills/sample_skill/package.json"
        payload = b'{"method":"chart-qc"}'
        files = [
            {
                "path": payload_path,
                "sha256": sha256_uri(payload),
                "size_bytes": len(payload),
            }
        ]
        manifest = build_manifest(
            release_id="release-1",
            source_environment_key="test",
            target_environment_key="hospital-a",
            created_at="2026-08-09T00:00:00Z",
            target_git_commit_sha="66c1c3e58182209582072f8a0cbf0e6c3df0e7c5",
            target_schema_capabilities=["content_release_v1", "content_release_general_skills_v1"],
            assets=[self._asset()],
            files=files,
        )
        path = root / "release.zip"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as package:
            package.writestr("manifest.json", canonical_json_bytes(manifest))
            package.writestr("CHECKSUMS.json", canonical_json_bytes(build_checksums(files)))
            if symlink:
                info = zipfile.ZipInfo(payload_path)
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                package.writestr(info, "../../outside")
            else:
                package.writestr(payload_path, override_payload if override_payload is not None else payload)
            for name, data in (extra or {}).items():
                package.writestr(name, data)
        return path

    def test_hashes_are_deterministic_and_asset_order_independent(self) -> None:
        asset_a = self._asset()
        asset_b = {
            "asset_type": "knowledge",
            "asset_key": "kb:doc-1",
            "family": "uploaded_knowledge",
            "content_hash": sha256_uri(b"document"),
            "dependencies": [],
        }
        self.assertEqual(
            desired_state_hash([asset_a, asset_b]),
            desired_state_hash([asset_b, asset_a]),
        )

    def test_valid_archive_extracts_with_private_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            archive = self._write_archive(root)
            validated = validate_content_archive(archive)
            self.assertEqual(validated.manifest["release_id"], "release-1")
            destination = root / "extracted"
            extract_validated_content_archive(archive, destination)
            payload = destination / "payload/skills/sample_skill/package.json"
            self.assertEqual(payload.read_bytes(), b'{"method":"chart-qc"}')
            self.assertEqual(stat.S_IMODE(payload.stat().st_mode), 0o600)

    def test_rejects_zip_slip_unknown_files_symlink_and_tamper(self) -> None:
        cases = (
            ({"../escape": b"x"}, None, False, "archive_path_unsafe"),
            ({"unexpected.txt": b"x"}, None, False, "archive_unknown_root_entry"),
            (None, None, True, "archive_symlink_forbidden"),
            (None, b"tampered", False, "archive_payload_size_mismatch"),
        )
        for extra, payload, symlink, code in cases:
            with self.subTest(code=code), tempfile.TemporaryDirectory() as raw:
                archive = self._write_archive(
                    Path(raw), extra=extra, override_payload=payload, symlink=symlink
                )
                with self.assertRaises(ContentReleaseError) as raised:
                    validate_content_archive(archive)
                self.assertEqual(raised.exception.code, code)

    def test_rejects_compression_bomb(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            payload_path = "payload/blob.bin"
            payload = b"0" * 50_000
            files = [{"path": payload_path, "sha256": sha256_uri(payload), "size_bytes": len(payload)}]
            manifest = build_manifest(
                release_id="release-1",
                source_environment_key="test",
                target_environment_key="hospital-a",
                created_at="2026-08-09T00:00:00Z",
                target_git_commit_sha="66c1c3e58182209582072f8a0cbf0e6c3df0e7c5",
                target_schema_capabilities=["content_release_v1", "content_release_general_skills_v1"],
                assets=[self._asset()],
                files=files,
            )
            archive = root / "bomb.zip"
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as package:
                package.writestr("manifest.json", json.dumps(manifest))
                package.writestr("CHECKSUMS.json", json.dumps(build_checksums(files)))
                package.writestr(payload_path, payload)
            with self.assertRaises(ContentReleaseError) as raised:
                validate_content_archive(archive, max_compression_ratio=5)
            self.assertEqual(raised.exception.code, "archive_compression_ratio_exceeded")

    def test_rejects_unsupported_family_and_duplicate_asset_key(self) -> None:
        unsupported = self._asset()
        unsupported["family"] = "workflow_v1"
        with self.assertRaises(ContentReleaseError) as raised:
            desired_state_hash([unsupported])
        self.assertEqual(raised.exception.code, "unsupported_asset_family")
        with self.assertRaises(ContentReleaseError) as raised:
            desired_state_hash([self._asset(), self._asset()])
        self.assertEqual(raised.exception.code, "duplicate_asset_key")

    def test_manifest_rejects_dependency_that_is_not_a_packaged_asset(self) -> None:
        asset = self._asset()
        asset["dependencies"] = ["kb:missing"]
        with self.assertRaises(ContentReleaseError) as raised:
            build_manifest(
                release_id="release-1",
                source_environment_key="test",
                target_environment_key="hospital-a",
                created_at="2026-08-10T00:00:00Z",
                target_git_commit_sha="66c1c3e58182209582072f8a0cbf0e6c3df0e7c5",
                target_schema_capabilities=["content_release_v1", "content_release_general_skills_v1"],
                assets=[asset],
                files=[
                    {
                        "path": "payload/skill.json",
                        "sha256": sha256_uri(b"payload"),
                        "size_bytes": len(b"payload"),
                    }
                ],
            )
        self.assertEqual(raised.exception.code, "manifest_dependency_asset_missing")


if __name__ == "__main__":
    unittest.main()
