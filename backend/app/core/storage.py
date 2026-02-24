"""Abstract file storage backend with local filesystem implementation."""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class StorageBackend(ABC):
    """Abstract interface for file storage."""

    @abstractmethod
    def save(self, key: str, data: bytes) -> str:
        """Save data and return the storage key/path."""
        ...

    @abstractmethod
    def read(self, key: str) -> bytes:
        """Read data by key."""
        ...

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Check if a key exists."""
        ...

    @abstractmethod
    def delete(self, key: str) -> bool:
        """Delete a key. Returns True if deleted."""
        ...


class LocalStorageBackend(StorageBackend):
    """Store files on the local filesystem."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        # If key is already an absolute path, use it directly
        path = Path(key)
        if path.is_absolute():
            return path
        return self.base_dir / key

    def save(self, key: str, data: bytes) -> str:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return str(path)

    def read(self, key: str) -> bytes:
        path = self._resolve(key)
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        return self._resolve(key).exists()

    def delete(self, key: str) -> bool:
        path = self._resolve(key)
        if path.exists():
            path.unlink()
            return True
        return False


@lru_cache(maxsize=1)
def get_storage() -> StorageBackend:
    """Get the configured storage backend."""
    settings = get_settings()
    return LocalStorageBackend(settings.storage_root)
