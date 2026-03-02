"""Nanobot container management via Docker SDK.

Security: Only operates on the container named by settings.nanobot_container_name.
Docker socket (/var/run/docker.sock) must be mounted in the backend container.
"""
import logging
from app.core.config import get_settings

logger = logging.getLogger(__name__)


def _get_container():
    """Get the nanobot container by configured name. Raises docker.errors.NotFound."""
    import docker
    client = docker.from_env()
    name = get_settings().nanobot_container_name
    return client.containers.get(name)


def get_nanobot_status() -> dict:
    """查询 nanobot 容器状态。"""
    import docker
    name = get_settings().nanobot_container_name
    try:
        container = _get_container()
        return {
            "container_name": name,
            "status": container.status,
            "running": container.status == "running",
            "started_at": container.attrs.get("State", {}).get("StartedAt"),
        }
    except docker.errors.NotFound:
        return {"container_name": name, "status": "not_found", "running": False}
    except Exception:
        logger.exception("Failed to query nanobot container status")
        return {"container_name": name, "status": "error", "running": False}


def restart_nanobot() -> dict:
    """重启 nanobot 容器（~2-3s 停机）。Raises on failure."""
    import docker
    name = get_settings().nanobot_container_name
    try:
        container = _get_container()
        container.restart(timeout=10)
        logger.info("Nanobot container '%s' restarted", name)
        return {"container_name": name, "restarted": True}
    except docker.errors.NotFound:
        raise ValueError("CONTAINER_NOT_FOUND")
    except docker.errors.DockerException:
        logger.exception("Docker error restarting nanobot '%s'", name)
        raise ValueError("RESTART_FAILED")
