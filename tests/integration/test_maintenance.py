"""Retention integration tests: aged raw snapshots expire, provenance never does."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from news24.application.jobs.scheduler import ScheduleStore
from news24.application.jobs.worker import JobWorker
from news24.cli import main
from news24.infrastructure.sqlite.database import SQLiteNewsStore
from news24.infrastructure.sqlite.job_store import JobStore
from news24.infrastructure.sqlite.maintenance import prune_storage

NOW = datetime(2026, 11, 3, 0, 0, tzinfo=UTC)


def _run(
    store: SQLiteNewsStore, run_id: str, started_at: datetime, status: str = "SUCCEEDED"
) -> None:
    store.conn.execute(
        """INSERT INTO ingestion_runs
           (run_id, source, category, started_at, finished_at, status)
           VALUES (?, 'sina_7x24', 'all', ?, ?, ?)""",
        (run_id, started_at.isoformat(), started_at.isoformat(), status),
    )


def _snapshot(store: SQLiteNewsStore, run_id: str, page: int, fetched_at: datetime) -> None:
    store.conn.execute(
        """INSERT INTO source_snapshots
           (run_id, source, category, page, fetched_at, payload_sha256, payload_json)
           VALUES (?, 'sina_7x24', 'all', ?, ?, 'sha', '{}')""",
        (run_id, page, fetched_at.isoformat()),
    )


def _checkpoint(store: SQLiteNewsStore, run_id: str) -> None:
    store.conn.execute(
        """INSERT INTO source_checkpoints
           (source, category, last_seen_id, updated_at, run_id)
           VALUES ('sina_7x24', 'all', '5190698', ?, ?)""",
        (NOW.isoformat(), run_id),
    )


def _counts(store: SQLiteNewsStore) -> dict[str, int]:
    return {
        table: int(store.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        for table in ("source_snapshots", "ingestion_runs", "source_checkpoints")
    }


def test_prune_keeps_referenced_recent_and_unfinished_state(tmp_path: Path) -> None:
    old = NOW - timedelta(days=40)
    recent = NOW - timedelta(days=1)
    with SQLiteNewsStore(tmp_path / "db.sqlite3") as store:
        store.migrate()
        _run(store, "aged", old)
        _snapshot(store, "aged", 1, old)
        _snapshot(store, "aged", 2, old)
        _run(store, "aged-referenced", old)
        _snapshot(store, "aged-referenced", 1, old)
        _checkpoint(store, "aged-referenced")
        _run(store, "aged-running", old, status="RUNNING")
        _run(store, "recent", recent)
        _snapshot(store, "recent", 1, recent)

        result = prune_storage(store, snapshot_days=7, run_days=30, now=NOW)

        assert result["snapshots_deleted"] == 3
        assert result["runs_deleted"] == 1
        assert _counts(store) == {
            "source_snapshots": 1, "ingestion_runs": 3, "source_checkpoints": 1,
        }
        remaining = {
            row["run_id"] for row in store.conn.execute("SELECT run_id FROM ingestion_runs")
        }
        assert remaining == {"aged-referenced", "aged-running", "recent"}
        # A referenced run must never be removed while the watermark points at it.
        assert store.checkpoint("sina_7x24", "all") == 5190698


def test_prune_is_second_pass_idempotent_and_validates_windows(tmp_path: Path) -> None:
    old = NOW - timedelta(days=40)
    with SQLiteNewsStore(tmp_path / "db.sqlite3") as store:
        store.migrate()
        _run(store, "aged", old)
        _snapshot(store, "aged", 1, old)
        assert prune_storage(store, now=NOW)["runs_deleted"] == 1
        again = prune_storage(store, now=NOW)
        assert again["snapshots_deleted"] == 0 and again["runs_deleted"] == 0
        assert again["reclaimed_bytes"] >= 0
        for kwargs in ({"snapshot_days": 0}, {"run_days": 0}):
            with pytest.raises(ValueError, match="at least one day"):
                prune_storage(store, now=NOW, **kwargs)
        with pytest.raises(ValueError, match="timezone-aware"):
            prune_storage(store, now=datetime(2026, 11, 3))


def test_prune_schedule_is_rejected_for_non_report_kinds(tmp_path: Path) -> None:
    with SQLiteNewsStore(tmp_path / "db.sqlite3") as store:
        store.migrate()
        jobs = JobStore(store)
        schedules = ScheduleStore(jobs)
        with pytest.raises(ValueError, match="only report"):
            schedules.install_daily(
                "bad", "collect", {}, hhmm="03:30", timezone="Asia/Shanghai", now=NOW
            )
        schedules.install_daily(
            "daily-news", "report", {},
            hhmm="03:30", timezone="Asia/Shanghai", now=NOW,
        )
        assert schedules.tick(now=NOW) == 0
        assert schedules.tick(now=NOW + timedelta(days=1)) == 1
        claimed = jobs.claim("worker", now=NOW + timedelta(days=1))
        assert claimed is not None and claimed["kind"] == "report"
        assert claimed["payload"]["report_date"] == "2026-11-03"


@pytest.mark.asyncio
async def test_collect_job_enforces_snapshot_retention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The durable collect job both grows and bounds raw snapshot storage."""
    old = NOW - timedelta(days=40)
    with SQLiteNewsStore(tmp_path / "db.sqlite3") as store:
        store.migrate()
        _run(store, "aged", old)
        _snapshot(store, "aged", 1, old)
        jobs = JobStore(store)
        assert jobs.enqueue("collect-1", "collect", {"snapshot_days": 7}, now=NOW)

        async def fake_ingestion(*args: object, **kwargs: object) -> dict[str, object]:
            return {"status": "SUCCEEDED", "articles_inserted": 0}

        monkeypatch.setattr("news24.application.jobs.worker.run_ingestion", fake_ingestion)
        worker = JobWorker(store, clock=lambda: NOW)
        output = await worker.run_once()
        assert output["state"] == "SUCCEEDED"
        assert output["result"]["retention"]["snapshots_deleted"] == 1
        assert output["result"]["retention"]["runs_deleted"] == 1
        assert _counts(store)["source_snapshots"] == 0
        assert jobs.get("collect-1")["state"] == "SUCCEEDED"


def test_database_prune_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import json

    db = str(tmp_path / "db.sqlite3")
    assert main(["db", "migrate", "--db", db]) == 0
    capsys.readouterr()
    assert main(["db", "prune", "--db", db, "--snapshots-days", "1", "--runs-days", "2"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True and payload["snapshots_deleted"] == 0
    assert main(["db", "prune", "--db", db, "--snapshots-days", "0"]) == 1
