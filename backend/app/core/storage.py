"""Abstract file storage backend with local filesystem implementation."""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Iterator, Mapping

from app.core.config import get_settings, normalize_stored_path

logger = logging.getLogger(__name__)

STORAGE_BACKEND_LOCAL = "local"
STORAGE_BACKEND_VIRTUAL = "virtual"
STORAGE_STATUS_AVAILABLE = "available"
STORAGE_STATUS_MISSING = "missing"
STORAGE_STATUS_UNKNOWN = "unknown"
FILE_RESOLVER_MODE_LEGACY = "legacy"
FILE_RESOLVER_MODE_STRICT = "strict"


class StorageKeyError(ValueError):
    """Raised when a storage key is malformed or unsafe."""


class FileResolverError(FileNotFoundError):
    """Raised when a file row cannot be resolved to readable content."""


def resolver_error_code(exc: BaseException | None) -> str:
    """Return a stable resolver error code string for logging/UI decisions."""
    if exc is None or not exc.args:
        return ""
    return str(exc.args[0] or "").strip()


def normalize_storage_key(key: str) -> str:
    """Normalize a logical storage key and reject absolute or unsafe paths."""
    raw = str(key or "").strip().replace("\\", "/")
    if not raw:
        raise StorageKeyError("STORAGE_KEY_EMPTY")

    path = PurePosixPath(raw)
    if path.is_absolute():
        raise StorageKeyError("STORAGE_KEY_MUST_BE_RELATIVE")

    normalized_parts: list[str] = []
    for part in path.parts:
        if part in {"", "."}:
            continue
        if part == "..":
            raise StorageKeyError("STORAGE_KEY_PATH_TRAVERSAL")
        normalized_parts.append(part)

    if not normalized_parts:
        raise StorageKeyError("STORAGE_KEY_EMPTY")

    return PurePosixPath(*normalized_parts).as_posix()


def build_storage_key(*parts: str) -> str:
    """Build a normalized logical key from one or more relative path parts."""
    raw_parts: list[str] = []
    for part in parts:
        value = str(part or "").strip()
        if not value:
            continue
        raw_parts.extend(segment for segment in value.replace("\\", "/").split("/") if segment)
    if not raw_parts:
        raise StorageKeyError("STORAGE_KEY_EMPTY")
    return normalize_storage_key("/".join(raw_parts))


def build_file_storage_key(prefix: str, file_id: str, filename: str | None = None) -> str:
    """Build a stable logical key for a file row."""
    suffix = Path(str(filename or "")).suffix
    return build_storage_key(prefix, f"{file_id}{suffix}")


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

    @abstractmethod
    def local_path(self, key: str) -> Path:
        """Return the local filesystem path for a logical key."""
        ...


class LocalStorageBackend(StorageBackend):
    """Store files on the local filesystem."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir.resolve(strict=False)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        normalized = normalize_storage_key(key)
        return self.base_dir / normalized

    def save(self, key: str, data: bytes) -> str:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return normalize_storage_key(key)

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

    def local_path(self, key: str) -> Path:
        return self._resolve(key)


def _row_value(file_row: Mapping[str, Any], key: str) -> str:
    return str(file_row.get(key) or "").strip()


def _fallback_legacy_path(file_row: Mapping[str, Any]) -> Path | None:
    raw = _row_value(file_row, "stored_path")
    if not raw:
        return None
    resolved = Path(normalize_stored_path(raw))
    if not resolved.is_absolute():
        logger.warning("Ignoring relative legacy stored_path during fallback: %s", raw)
        return None
    return resolved


def derive_storage_key_from_stored_path(raw_path: str, *, require_exists: bool = True) -> str | None:
    """Derive a logical storage_key from a legacy stored_path when it maps into STORAGE_ROOT."""
    raw = str(raw_path or "").strip()
    if not raw:
        return None
    try:
        resolved = Path(normalize_stored_path(raw))
    except Exception:
        return None
    if not resolved.is_absolute():
        return None
    if require_exists and not resolved.is_file():
        return None
    try:
        root = Path(get_settings().storage_root).resolve(strict=False)
        relative = resolved.resolve(strict=False).relative_to(root)
    except (ValueError, RuntimeError, OSError):
        return None
    try:
        return normalize_storage_key(relative.as_posix())
    except StorageKeyError:
        return None


def resolve_file_reference_path(file_ref: str | Mapping[str, Any]) -> Path:
    """Resolve either a file row or a legacy stored_path-like string."""
    if isinstance(file_ref, Mapping):
        return require_local_path(file_ref)
    raw = str(file_ref or "").strip()
    if not raw:
        raise FileResolverError("FILE_REFERENCE_HAS_NO_PATH")
    if get_settings().file_resolver_mode == FILE_RESOLVER_MODE_STRICT:
        logger.warning("Strict resolver rejected legacy string file reference: %s", raw[:200])
        raise FileResolverError("STRICT_MODE_REQUIRES_FILE_ROW")
    resolved = resolve_legacy_stored_path(raw)
    try:
        storage_root = Path(get_settings().storage_root).resolve(strict=False)
        if not resolved.resolve(strict=False).is_relative_to(storage_root):
            logger.warning("Legacy string file reference resolved outside STORAGE_ROOT: %s", raw[:200])
    except Exception:
        logger.warning("Failed to compare legacy string file reference against STORAGE_ROOT: %s", raw[:200])
    return resolved


def resolve_legacy_stored_path(raw_path: str) -> Path:
    """Resolve a legacy stored_path-like value without requiring a files row.

    Prefer ``require_local_path`` for normal ``files`` rows. This helper exists
    for legacy bundle roots and runtime artifact records that predate
    storage_key-backed rows but still need the central STORAGE_ROOT rebasing
    semantics.
    """
    raw = str(raw_path or "").strip()
    if not raw:
        raise FileResolverError("FILE_REFERENCE_HAS_NO_PATH")
    resolved = Path(normalize_stored_path(raw))
    if not resolved.is_absolute():
        raise FileResolverError("RESOLVER_REFUSES_RELATIVE_PATH")
    return resolved


def require_local_path(file_row: Mapping[str, Any]) -> Path:
    """Resolve a file row to a local path using storage_key first, then legacy fallback."""
    backend = (_row_value(file_row, "storage_backend") or STORAGE_BACKEND_LOCAL).lower()
    if backend == STORAGE_BACKEND_VIRTUAL:
        raise FileResolverError("VIRTUAL_FILE_HAS_NO_SOURCE_CONTENT")
    if backend != STORAGE_BACKEND_LOCAL:
        raise FileResolverError(f"UNSUPPORTED_STORAGE_BACKEND:{backend}")

    storage = get_storage()
    if not isinstance(storage, LocalStorageBackend):
        raise FileResolverError("ACTIVE_STORAGE_BACKEND_IS_NOT_LOCAL")

    key = _row_value(file_row, "storage_key")
    mode = get_settings().file_resolver_mode
    if mode == FILE_RESOLVER_MODE_STRICT:
        if not key:
            raise FileResolverError("STRICT_MODE_REQUIRES_STORAGE_KEY")
        return storage.local_path(key)

    if key:
        try:
            key_path = storage.local_path(key)
            if key_path.exists():
                return key_path
        except Exception as exc:
            logger.warning("Failed to resolve storage_key=%s in legacy mode", key, exc_info=exc)
        fallback = _fallback_legacy_path(file_row)
        if fallback is not None and fallback.exists():
            return fallback
        return storage.local_path(key)

    fallback = _fallback_legacy_path(file_row)
    if fallback is not None:
        return fallback

    raise FileResolverError("FILE_ROW_HAS_NO_STORAGE_REFERENCE")


@contextmanager
def open_for_read(file_row: Mapping[str, Any]) -> Iterator[BinaryIO]:
    """Open a file row for reading, honoring resolver mode semantics."""
    path = require_local_path(file_row)
    with path.open("rb") as handle:
        yield handle


def read_bytes(file_row: Mapping[str, Any]) -> bytes:
    """Read the content of a file row."""
    with open_for_read(file_row) as handle:
        return handle.read()


@lru_cache(maxsize=8)
def _get_storage_for_root(resolved_root: str) -> StorageBackend:
    return LocalStorageBackend(Path(resolved_root))


def get_storage() -> StorageBackend:
    """Get the configured storage backend for the current storage root."""
    settings = get_settings()
    resolved_root = str(Path(settings.storage_root).resolve(strict=False))
    return _get_storage_for_root(resolved_root)


def _clear_storage_cache() -> None:
    _get_storage_for_root.cache_clear()


get_storage.cache_clear = _clear_storage_cache  # type: ignore[attr-defined]
