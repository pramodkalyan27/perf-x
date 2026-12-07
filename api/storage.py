"""Stateless artifact storage abstraction (local filesystem, database, Azure Blob ready)."""

import os
from pathlib import Path
from typing import Protocol

from api.config import Settings, get_settings


class ArtifactStore(Protocol):
    """Protocol for saving and reading run artifacts."""

    def save_bytes(self, run_key: str, filename: str, content: bytes) -> str:
        """Persist bytes and return a storage URI."""

    def save_text(self, run_key: str, filename: str, content: str) -> str:
        """Persist UTF-8 text and return a storage URI."""

    def read_bytes(self, storage_uri: str) -> bytes:
        """Load artifact bytes from a storage URI."""


class LocalArtifactStore:
    """Stores artifacts under a configurable local directory (volume-mountable in Docker)."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def save_bytes(self, run_key: str, filename: str, content: bytes) -> str:
        target_dir = self.base_dir / run_key
        target_dir.mkdir(parents=True, exist_ok=True)
        path = target_dir / filename
        path.write_bytes(content)
        return path.resolve().as_uri()

    def save_text(self, run_key: str, filename: str, content: str) -> str:
        return self.save_bytes(run_key, filename, content.encode("utf-8"))

    def read_bytes(self, storage_uri: str) -> bytes:
        if storage_uri.startswith("file:///"):
            from urllib.parse import unquote, urlparse

            parsed = urlparse(storage_uri)
            raw_path = unquote(parsed.path)
            if len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[2] == ":":
                raw_path = raw_path[1:]
            return Path(raw_path).read_bytes()
        return Path(storage_uri).read_bytes()


class DatabaseArtifactStore:
    """Stores artifacts inline in the database (ideal for serverless hosts like Vercel)."""

    def save_bytes(self, run_key: str, filename: str, content: bytes) -> str:
        return f"db://{run_key}/{filename}"

    def save_text(self, run_key: str, filename: str, content: str) -> str:
        return self.save_bytes(run_key, filename, content.encode("utf-8"))

    def read_bytes(self, storage_uri: str) -> bytes:
        raise FileNotFoundError(
            f"Database artifact '{storage_uri}' must be read from RunArtifact.content_bytes."
        )


def uses_database_storage(settings: Settings | None = None) -> bool:
    """Return True when artifacts should be persisted inside RunArtifact.content_bytes."""
    cfg = settings or get_settings()
    if cfg.storage_backend == "database":
        return True
    return os.getenv("VERCEL") == "1" and cfg.storage_backend == "local"


def get_artifact_store(settings: Settings | None = None) -> ArtifactStore:
    """Return configured ArtifactStore instance."""
    cfg = settings or get_settings()
    if uses_database_storage(cfg):
        return DatabaseArtifactStore()
    base_dir = cfg.artifact_dir_path
    if os.getenv("VERCEL") == "1" and str(base_dir).replace("\\", "/") in {"data/artifacts", "./data/artifacts"}:
        base_dir = Path("/tmp/artifacts")
    return LocalArtifactStore(base_dir)


def save_run_artifact(
    run,
    artifact_type: str,
    filename: str,
    data: bytes,
    store: ArtifactStore,
    settings: Settings | None = None,
):
    """Persist an artifact via store or inline DB bytes and attach RunArtifact row."""
    from api.models import RunArtifact

    uri = store.save_bytes(run.run_key, filename, data)
    inline_bytes = data if uses_database_storage(settings) or uri.startswith("db://") else None
    art = RunArtifact(
        artifact_type=artifact_type,
        storage_uri=uri,
        content_bytes=inline_bytes,
    )
    run.artifacts.append(art)
    return art


def read_run_artifact_bytes(run, artifact_type: str, store: ArtifactStore) -> bytes | None:
    """Load artifact bytes from DB inline payload or backing store."""
    art = next((a for a in run.artifacts if a.artifact_type == artifact_type), None)
    if not art:
        return None
    if art.content_bytes is not None:
        return art.content_bytes
    return store.read_bytes(art.storage_uri)
