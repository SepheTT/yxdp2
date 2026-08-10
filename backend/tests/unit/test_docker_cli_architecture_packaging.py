"""Guard target-architecture Docker CLI packaging for sandbox workers."""
from __future__ import annotations

import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]


def _read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


class DockerCliArchitecturePackagingTests(unittest.TestCase):
    def test_backend_images_download_the_target_architecture_cli(self) -> None:
        for path in ("backend/Dockerfile", "backend/Dockerfile.worker"):
            with self.subTest(dockerfile=path):
                content = _read(path)
                self.assertIn("ARG TARGETARCH", content)
                self.assertIn("amd64) echo x86_64", content)
                self.assertIn("arm64) echo aarch64", content)
                self.assertIn("docker-27.5.1.tgz", content)
                self.assertNotIn("COPY docker-cli-bin", content)

    def test_build_paths_do_not_copy_the_builder_docker_cli(self) -> None:
        for path in ("scripts/build.sh", "scripts/deploy-main-fast.sh"):
            with self.subTest(script=path):
                content = _read(path)
                self.assertNotIn("prepare_docker_cli", content)
                self.assertNotIn("docker-cli-bin", content)

    def test_offline_build_disables_provenance_for_saveable_images(self) -> None:
        build = _read("scripts/build.sh")
        # Docker on an ARM builder otherwise stores an attested manifest list;
        # docker save then cannot produce the single-architecture offline tar.
        # Seven business/sandbox images plus the platform-leaf materializer
        # used for each infrastructure image.
        self.assertEqual(build.count("--provenance=false"), 8)

    def test_offline_build_selects_one_target_platform_for_every_saved_image(self) -> None:
        build = _read("scripts/build.sh")
        self.assertIn(
            'OFFLINE_IMAGE_PLATFORM="${OFFLINE_IMAGE_PLATFORM:-${DOCKER_DEFAULT_PLATFORM:-linux/amd64}}"',
            build,
        )
        self.assertEqual(build.count('--platform "$OFFLINE_IMAGE_PLATFORM"'), 8)
        self.assertIn(
            'docker build --provenance=false --platform "$OFFLINE_IMAGE_PLATFORM" -t "$img" -f - "$context"',
            build,
        )
        self.assertIn('FROM --platform=\\$TARGETPLATFORM $img', build)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
