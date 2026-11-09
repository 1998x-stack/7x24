"""Bounded storage retention for replayed raw snapshots and finished runs.

Raw `source_snapshots` exist to replay one ingestion transaction, not to be a
permanent archive: they are the only table that grows with every poll. Retention
here is deliberately conservative - stored news, revisions (the provenance log)
and any run still referenced by a checkpoint are never touched.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from news24.infrastructure.sqlite.database import SQLiteNewsStore

TERMINAL_RUN_STATES = ("SUCCEEDED", "NO_CHANGES", "INCOMPLETE", "FAILED")


def _iso_cutoff(now: datetime, days: int) -> str:
    return (now.astimezone(UTC) - timedelta(days=days)).isoformat()


def prune_storage(
    store: SQLiteNewsStore,
    *,
    snapshot_days: int = 7,
    run_days: int = 30,
    vacuum: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Delete aged raw snapshots and finished runs; never delete referenced state."""
    if snapshot_days < 1 or run_days < 1:
        raise ValueError("retention windows must be at least one day")
    if now is not None and now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    store.migrate()
    moment = now or datetime.now(UTC)
    snapshot_cutoff = _iso_cutoff(moment, snapshot_days)
    run_cutoff = _iso_cutoff(moment, run_days)
    page_size = int(store.conn.execute("PRAGMA page_size").fetchone()[0])
    pages_before = int(store.conn.execute("PRAGMA page_count").fetchone()[0])
    try:
        store.conn.execute("BEGIN IMMEDIATE")
        snapshots = store.conn.execute(
            "DELETE FROM source_snapshots WHERE fetched_at < ?", (snapshot_cutoff,)
        ).rowcount
        placeholders = ",".join("?" for _ in TERMINAL_RUN_STATES)
        runs = store.conn.execute(
            f"""DELETE FROM ingestion_runs
                WHERE started_at < ?
                  AND status IN ({placeholders})
                  AND run_id NOT IN (SELECT run_id FROM source_checkpoints)
                  AND NOT EXISTS (
                      SELECT 1 FROM source_snapshots
                      WHERE source_snapshots.run_id = ingestion_runs.run_id
                  )""",
            (run_cutoff, *TERMINAL_RUN_STATES),
        ).rowcount
        store.conn.execute("COMMIT")
    except Exception:
        if store.conn.in_transaction:
            store.conn.execute("ROLLBACK")
        raise
    if vacuum:
        store.conn.execute("VACUUM")
    pages_after = int(store.conn.execute("PRAGMA page_count").fetchone()[0])
    return {
        "snapshots_deleted": max(snapshots, 0),
        "runs_deleted": max(runs, 0),
        "snapshot_cutoff": snapshot_cutoff,
        "run_cutoff": run_cutoff,
        "vacuumed": bool(vacuum),
        "reclaimed_bytes": max(pages_before - pages_after, 0) * page_size,
    }
