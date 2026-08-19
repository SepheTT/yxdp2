"""Regression contracts for keeping the offline release image set small."""
from __future__ import annotations

import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]


def _read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


class ReleaseSizeOptimizationTests(unittest.TestCase):
    def test_frontend_runtime_copies_only_next_standalone_output(self) -> None:
        config = _read("frontend/next.config.js")
        dockerfile = _read("frontend/Dockerfile")

        self.assertIn('output: "standalone"', config)
        self.assertIn("/app/.next-build/standalone", dockerfile)
        self.assertIn("/app/.next-build/static", dockerfile)
        self.assertNotIn("COPY --from=builder /app/node_modules", dockerfile)
        self.assertNotIn("COPY --from=builder /app/.next-build ./.next-build", dockerfile)
        self.assertIn('CMD ["node", "server.js"]', dockerfile)

    def test_backend_and_all_worker_aliases_share_one_built_image(self) -> None:
        build = _read("scripts/build.sh")
        fast_deploy = _read("scripts/deploy-main-fast.sh")
        self.assertIn('done <<<"$CHANGED_FILES"\n  return 0\n}', fast_deploy)
        compose = _read("docker-compose.yml")

        self.assertEqual(
            build.count('-f "$ROOT_DIR/backend/Dockerfile" "$ROOT_DIR/backend"'),
            1,
        )
        for alias in (
            "medai-worker",
            "medai-kb-worker",
            "medai-scheduler",
            "medai-external-worker",
            "medai-scheduled-worker",
            "medai-sandbox-build-worker",
        ):
            with self.subTest(alias=alias):
                self.assertIn(
                    f'docker tag "medai-backend:$tag" "{alias}:$tag"',
                    build,
                )
                self.assertIn(f'"{alias}": "medai-backend"', build)
                self.assertIn(
                    f'docker tag "medai-backend:$SHA_SHORT" "{alias}:$SHA_SHORT"',
                    fast_deploy,
                )

        self.assertNotIn("Dockerfile.worker", build)
        self.assertNotIn("Dockerfile.worker", fast_deploy)
        self.assertNotIn("Dockerfile.worker", compose)
        self.assertFalse((REPO_ROOT / "backend/Dockerfile.worker").exists())

    def test_offline_release_contains_measured_image_size_report(self) -> None:
        build = _read("scripts/build.sh")

        self.assertIn("yxdp2_image_size_report/v1", build)
        self.assertIn('"size_bytes": archive_path.stat().st_size', build)
        self.assertIn('"unique_image_count": len(images)', build)
        self.assertIn(
            'generate_image_size_report "$pkg_dir/IMAGE_SIZE_REPORT.json" "$pkg_dir/images.tar"',
            build,
        )
        self.assertIn(
            'cp "$pkg_dir/IMAGE_SIZE_REPORT.json" "${tarball%.tar.gz}.IMAGE_SIZE_REPORT.json"',
            build,
        )

    def test_offline_release_archives_and_measures_agent_runtime_image(self) -> None:
        build = _read("scripts/build.sh")
        save_images = build[build.index("save_images() {") : build.index(
            "generate_image_size_report() {"
        )]
        size_report = build[build.index("generate_image_size_report() {") : build.index(
            "generate_release_json() {"
        )]

        self.assertIn("medai-ocr-adapter medai-agent-runtime", save_images)
        self.assertIn('all_images+=("$img:$tag" "$img:latest")', save_images)
        self.assertIn('"medai-agent-runtime:$tag"', size_report)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
