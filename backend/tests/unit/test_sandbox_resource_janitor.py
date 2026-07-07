from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


def _cp(returncode=0, stdout="", stderr=""):
    return MagicMock(returncode=returncode, stdout=stdout, stderr=stderr)


def _inspect_payload(*, labels: dict, status: str = "running", created: str | None = None) -> str:
    if created is None:
        created = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    return json.dumps(
        [
            {
                "Config": {"Labels": labels},
                "State": {"Status": status},
                "Created": created,
            }
        ]
    )


class TestSandboxResourceJanitor(unittest.TestCase):
    def setUp(self):
        from app.services import sandbox_resource_janitor
        self.module = sandbox_resource_janitor

    def test_docker_unavailable_is_not_zero_orphan_success(self):
        with patch.object(self.module, "_docker", side_effect=FileNotFoundError("docker")):
            result = self.module.janitor_cleanup_sandbox_resources(MagicMock())
        self.assertFalse(result["docker_available"])
        self.assertEqual(result["scanned"], 0)

    def test_stale_heartbeat_running_run_is_removed(self):
        now = datetime.now(timezone.utc)
        labels = {
            "yxdp2.purpose": "tool_runtime_sandbox",
            "yxdp2.run_id": "run-1",
        }

        def fake_docker(args, *, timeout=10):
            if args[:2] == ["ps", "-aq"]:
                return _cp(stdout="container-1\n")
            if args[0] == "inspect":
                return _cp(stdout=_inspect_payload(labels=labels, created=(now - timedelta(minutes=30)).isoformat()))
            if args[:2] == ["rm", "-f"]:
                return _cp()
            raise AssertionError(args)

        with patch.object(self.module, "_docker", side_effect=fake_docker), \
             patch.object(
                 self.module,
                 "fetch_one",
                 return_value={
                     "status": "running",
                     "ended_at": None,
                     "last_heartbeat_at": (now - timedelta(minutes=10)).isoformat(),
                 },
             ), \
             patch.object(self.module, "append_general_run_event"):
            result = self.module.janitor_cleanup_sandbox_resources(MagicMock(), heartbeat_stale_minutes=5)

        self.assertEqual(result["removed"], 1)
        self.assertEqual(result["items"][0]["reason"], "stale_heartbeat")

    def test_exited_container_after_grace_is_removed(self):
        labels = {
            "yxdp2.purpose": "tool_runtime_sandbox",
            "yxdp2.run_id": "run-1",
        }
        created = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()

        def fake_docker(args, *, timeout=10):
            if args[:2] == ["ps", "-aq"]:
                return _cp(stdout="container-1\n")
            if args[0] == "inspect":
                return _cp(stdout=_inspect_payload(labels=labels, status="exited", created=created))
            if args[:2] == ["rm", "-f"]:
                return _cp()
            raise AssertionError(args)

        with patch.object(self.module, "_docker", side_effect=fake_docker), \
             patch.object(self.module, "append_general_run_event"):
            result = self.module.janitor_cleanup_sandbox_resources(MagicMock(), exited_grace_minutes=10)

        self.assertEqual(result["removed"], 1)
        self.assertEqual(result["items"][0]["reason"], "exited_grace")

    def test_terminal_run_within_grace_is_retained(self):
        labels = {
            "yxdp2.purpose": "tool_runtime_sandbox",
            "yxdp2.run_id": "run-1",
        }

        def fake_docker(args, *, timeout=10):
            if args[:2] == ["ps", "-aq"]:
                return _cp(stdout="container-1\n")
            if args[0] == "inspect":
                return _cp(stdout=_inspect_payload(labels=labels))
            if args[:2] == ["rm", "-f"]:
                raise AssertionError("terminal run within grace must not be removed")
            raise AssertionError(args)

        with patch.object(self.module, "_docker", side_effect=fake_docker), \
             patch.object(
                 self.module,
                 "fetch_one",
                 return_value={
                     "status": "success",
                     "ended_at": datetime.now(timezone.utc).isoformat(),
                     "last_heartbeat_at": None,
                 },
             ):
            result = self.module.janitor_cleanup_sandbox_resources(MagicMock(), terminal_grace_seconds=60)

        self.assertEqual(result["removed"], 0)
        self.assertEqual(result["failed"], 0)

    def test_terminal_run_after_grace_is_removed(self):
        labels = {
            "yxdp2.purpose": "tool_runtime_sandbox",
            "yxdp2.run_id": "run-1",
        }
        ended_at = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat()

        def fake_docker(args, *, timeout=10):
            if args[:2] == ["ps", "-aq"]:
                return _cp(stdout="container-1\n")
            if args[0] == "inspect":
                return _cp(stdout=_inspect_payload(labels=labels))
            if args[:2] == ["rm", "-f"]:
                return _cp()
            raise AssertionError(args)

        with patch.object(self.module, "_docker", side_effect=fake_docker), \
             patch.object(
                 self.module,
                 "fetch_one",
                 return_value={"status": "failed", "ended_at": ended_at, "last_heartbeat_at": None},
             ), \
             patch.object(self.module, "append_general_run_event"):
            result = self.module.janitor_cleanup_sandbox_resources(MagicMock(), terminal_grace_seconds=60)

        self.assertEqual(result["removed"], 1)
        self.assertEqual(result["items"][0]["reason"], "terminal_run")

    def test_missing_run_old_container_is_removed(self):
        labels = {
            "yxdp2.purpose": "tool_runtime_sandbox",
            "yxdp2.run_id": "missing-run",
        }

        def fake_docker(args, *, timeout=10):
            if args[:2] == ["ps", "-aq"]:
                return _cp(stdout="container-1\n")
            if args[0] == "inspect":
                return _cp(stdout=_inspect_payload(labels=labels))
            if args[:2] == ["rm", "-f"]:
                return _cp()
            raise AssertionError(args)

        with patch.object(self.module, "_docker", side_effect=fake_docker), \
             patch.object(self.module, "fetch_one", return_value=None), \
             patch.object(self.module, "append_general_run_event"):
            result = self.module.janitor_cleanup_sandbox_resources(MagicMock(), orphan_hours=2)

        self.assertEqual(result["removed"], 1)
        self.assertEqual(result["items"][0]["reason"], "missing_run")

    def test_null_heartbeat_does_not_trigger_heartbeat_rule(self):
        labels = {
            "yxdp2.purpose": "tool_runtime_sandbox",
            "yxdp2.run_id": "run-1",
        }

        def fake_docker(args, *, timeout=10):
            if args[:2] == ["ps", "-aq"]:
                return _cp(stdout="container-1\n")
            if args[0] == "inspect":
                return _cp(stdout=_inspect_payload(labels=labels))
            raise AssertionError(args)

        with patch.object(self.module, "_docker", side_effect=fake_docker), \
             patch.object(
                 self.module,
                 "fetch_one",
                 return_value={"status": "running", "ended_at": None, "last_heartbeat_at": None},
             ):
            result = self.module.janitor_cleanup_sandbox_resources(MagicMock(), orphan_hours=2)

        self.assertEqual(result["removed"], 0)
        self.assertEqual(result["reported"], 1)

    def test_purpose_only_running_container_older_than_budget_is_removed(self):
        labels = {"yxdp2.purpose": "tool_runtime_sandbox"}

        def fake_docker(args, *, timeout=10):
            if args[:2] == ["ps", "-aq"]:
                return _cp(stdout="container-1\n")
            if args[0] == "inspect":
                return _cp(stdout=_inspect_payload(labels=labels))
            if args[:2] == ["rm", "-f"]:
                return _cp()
            raise AssertionError(args)

        with patch.object(self.module, "_docker", side_effect=fake_docker), \
             patch.object(self.module, "fetch_one") as fetch_mock:
            result = self.module.janitor_cleanup_sandbox_resources(MagicMock(), purpose_only_hours=2)

        self.assertEqual(result["removed"], 1)
        self.assertEqual(result["items"][0]["reason"], "purpose_only_orphan")
        fetch_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
