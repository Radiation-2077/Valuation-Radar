from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.data.errors import ResponseTooLarge, SnapshotIntegrityError


@dataclass(frozen=True)
class StoredArtifact:
    storage_path: str
    sha256: str
    bytes: int


class ArtifactStore:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.temp_root = self.root / ".tmp"

    def store_bytes(
        self,
        content: bytes,
        *,
        max_bytes: int,
        suffix: str = ".bin",
    ) -> StoredArtifact:
        if len(content) > max_bytes:
            raise ResponseTooLarge(
                "response exceeds configured snapshot size limit",
                limit=max_bytes,
                observed_bytes=len(content),
            )
        digest = hashlib.sha256(content).hexdigest()
        relative_path = self._relative_path(digest, suffix)
        target = self._resolve_relative(relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        self.temp_root.mkdir(parents=True, exist_ok=True)

        if target.exists():
            self._verify_file(target, digest, len(content))
            return StoredArtifact(relative_path, digest, len(content))

        file_descriptor, temporary_name = tempfile.mkstemp(
            prefix="snapshot-",
            suffix=".tmp",
            dir=self.temp_root,
        )
        temporary_path = Path(temporary_name)
        try:
            with os.fdopen(file_descriptor, "wb") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            self._verify_file(temporary_path, digest, len(content))
            os.replace(temporary_path, target)
        finally:
            temporary_path.unlink(missing_ok=True)
        return StoredArtifact(relative_path, digest, len(content))

    def read_bytes(
        self,
        storage_path: str,
        *,
        expected_sha256: str,
        expected_bytes: int | None = None,
    ) -> bytes:
        path = self._resolve_relative(storage_path)
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise SnapshotIntegrityError(
                f"snapshot file is missing: {storage_path}",
                storage_path=storage_path,
            ) from exc
        digest = hashlib.sha256(content).hexdigest()
        if digest != expected_sha256:
            raise SnapshotIntegrityError(
                f"snapshot hash mismatch: {storage_path}",
                storage_path=storage_path,
            )
        if expected_bytes is not None and len(content) != expected_bytes:
            raise SnapshotIntegrityError(
                f"snapshot size mismatch: {storage_path}",
                storage_path=storage_path,
            )
        return content

    def cleanup_unreferenced(
        self,
        referenced_paths: set[str],
        *,
        older_than: datetime,
    ) -> int:
        if not self.root.is_dir():
            return 0
        removed = 0
        cutoff = older_than.timestamp()
        for path in self.root.rglob("*"):
            if not path.is_file() or self.temp_root in path.parents:
                continue
            relative = path.relative_to(self.root).as_posix()
            if relative in referenced_paths:
                continue
            try:
                if path.stat().st_mtime >= cutoff:
                    continue
                path.unlink()
                removed += 1
            except OSError:
                continue
        return removed

    def _relative_path(self, digest: str, suffix: str) -> str:
        normalized_suffix = suffix if suffix.startswith(".") else f".{suffix}"
        return f"{digest[:2]}/{digest[2:4]}/{digest}{normalized_suffix}"

    def _resolve_relative(self, relative_path: str) -> Path:
        candidate = (self.root / relative_path).resolve()
        if self.root not in candidate.parents:
            raise SnapshotIntegrityError(
                f"snapshot path escapes storage root: {relative_path}",
                storage_path=relative_path,
            )
        return candidate

    @staticmethod
    def _verify_file(path: Path, digest: str, expected_bytes: int) -> None:
        content = path.read_bytes()
        if len(content) != expected_bytes or hashlib.sha256(content).hexdigest() != digest:
            raise SnapshotIntegrityError(
                f"stored snapshot failed integrity verification: {path.name}",
                storage_path=path.as_posix(),
            )

