from __future__ import annotations

from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.data.artifacts import ArtifactStore
from app.data.attempts import cleanup_snapshot_orphans


def cleanup_source_snapshots(
    session: Session,
    storage_root: Path,
    *,
    referenced_paths: set[str],
    older_than: datetime,
) -> int:
    """Delete only explicitly unreferenced snapshot rows/files.

    WP6 must pass paths referenced by published bundles and facts. Until those
    contracts exist, callers must not invoke this with an incomplete reference set.
    """
    store = ArtifactStore(storage_root / "source_snapshots")
    return cleanup_snapshot_orphans(
        session,
        store,
        referenced_paths=referenced_paths,
        older_than=older_than,
    )

