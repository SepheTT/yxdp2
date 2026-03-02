"""Nanobot admin service tests — Mock Docker SDK."""
import unittest
from unittest.mock import patch, MagicMock


class TestNanobotAdminService(unittest.TestCase):

    @patch("app.services.nanobot_admin_service.get_settings")
    @patch("docker.from_env")
    def test_get_status_running(self, mock_docker_env, mock_settings):
        """Running container → status='running', running=True."""
        mock_settings.return_value.nanobot_container_name = "yxdp2-nanobot"
        mock_container = MagicMock()
        mock_container.status = "running"
        mock_container.attrs = {"State": {"StartedAt": "2026-03-02T00:00:00Z"}}
        mock_docker_env.return_value.containers.get.return_value = mock_container

        from app.services.nanobot_admin_service import get_nanobot_status
        result = get_nanobot_status()
        self.assertTrue(result["running"])
        self.assertEqual(result["status"], "running")

    @patch("app.services.nanobot_admin_service.get_settings")
    @patch("docker.from_env")
    def test_get_status_not_found(self, mock_docker_env, mock_settings):
        """Missing container → status='not_found', running=False."""
        import docker.errors
        mock_settings.return_value.nanobot_container_name = "yxdp2-nanobot"
        mock_docker_env.return_value.containers.get.side_effect = docker.errors.NotFound("gone")

        from app.services.nanobot_admin_service import get_nanobot_status
        result = get_nanobot_status()
        self.assertFalse(result["running"])
        self.assertEqual(result["status"], "not_found")

    @patch("app.services.nanobot_admin_service.get_settings")
    @patch("docker.from_env")
    def test_restart_success(self, mock_docker_env, mock_settings):
        """Restart calls container.restart(timeout=10)."""
        mock_settings.return_value.nanobot_container_name = "yxdp2-nanobot"
        mock_container = MagicMock()
        mock_docker_env.return_value.containers.get.return_value = mock_container

        from app.services.nanobot_admin_service import restart_nanobot
        result = restart_nanobot()
        self.assertTrue(result["restarted"])
        mock_container.restart.assert_called_once_with(timeout=10)

    @patch("app.services.nanobot_admin_service.get_settings")
    @patch("docker.from_env")
    def test_restart_not_found_raises(self, mock_docker_env, mock_settings):
        """Restart on missing container → ValueError."""
        import docker.errors
        mock_settings.return_value.nanobot_container_name = "yxdp2-nanobot"
        mock_docker_env.return_value.containers.get.side_effect = docker.errors.NotFound("gone")

        from app.services.nanobot_admin_service import restart_nanobot
        with self.assertRaises(ValueError):
            restart_nanobot()

    @patch("app.services.nanobot_admin_service.get_settings")
    @patch("docker.from_env")
    def test_restart_docker_unreachable_raises(self, mock_docker_env, mock_settings):
        """Docker daemon unreachable → DockerException → ValueError('RESTART_FAILED')."""
        import docker.errors
        mock_settings.return_value.nanobot_container_name = "yxdp2-nanobot"
        mock_docker_env.return_value.containers.get.side_effect = docker.errors.DockerException("daemon unreachable")

        from app.services.nanobot_admin_service import restart_nanobot
        with self.assertRaises(ValueError) as ctx:
            restart_nanobot()
        self.assertEqual(str(ctx.exception), "RESTART_FAILED")


if __name__ == "__main__":
    unittest.main()
