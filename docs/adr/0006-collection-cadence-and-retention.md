# ADR-0006: rolling-window collection cadence, derived headlines and bounded snapshot retention

Status: accepted — V1.1 operations

## Why

The first live collection run exposed three operational facts that the V1.0
defaults contradicted (see `docs/runbooks/` for the reproduction commands):

1. The Sina 7x24 feed only exposes a rolling window. Measured on 2026-11-03 the
   endpoint reported `totalNum=900` / `totalPage=18` at `page_size=50`, i.e. about
   2.8 hours of history at roughly 320 items/hour. A window is not an archive:
   items that leave it are unrecoverable, so coverage must be re-proven on every
   single run.
2. `pagination.py` is deliberately fail-closed: it advances the watermark only
   when coverage is proven by `checkpoint_overlap`, `empty_page`, `last_page` or
   `date_boundary`. A `--max-pages 10` default can therefore never prove coverage
   of an 18-page window, so every run stayed `INCOMPLETE`, no checkpoint was ever
   written and each poll re-scanned the same pages. The worker escalates that
   `INCOMPLETE` result into a failed job, and `quality.py` counts it as a red gate.
3. Raw `source_snapshots` grow with every poll and had no retention at all
   (measured ~79 KB per page, ~8 MB for the first 500 stored items across news,
   revisions, snapshots and FTS).

The feed also publishes no `title` field for flash items: the headline is a
leading 【...】 marker inside `rich_text`, which left 100% of stored rows with a
`NULL` title and made every UI/event label fall back to `sina_7x24:<id>`.

## Decision

1. **Cap above the window, prove coverage every run.** The supported default is
   `--max-pages 18` for `ingest`, `backfill` and `jobs install`. Polling stays at
   `--collect-every 300`, far inside the ~2.8 hour window, so a stop longer than
   the window is the only unrecoverable failure mode. Backfill remains
   window-bounded and does not claim historical depth.
2. **Watermark semantics are unchanged.** Only a proven-coverage run writes
   `source_checkpoints`; later runs terminate at `checkpoint_overlap` on the first
   page (measured 1.2 s, 1 page, 0 inserts). Fail-closed behaviour is kept: an
   unproven run still never advances state.
3. **Headlines are derived, never invented.** When the feed omits `title`,
   `derive_title` extracts a leading 【...】 marker of at most 60 characters from
   the already-computed visible text. `content_raw`/`content_text` stay
   byte-identical and plain sentences keep `title = NULL`. Deriving a headline is
   a metadata change, so the affected rows are recorded as revisions.
4. **Retention rides on the durable job that grows the data.** After a committed
   ingestion the collect handler calls `prune_storage` with `snapshot_days=7`
   (raw replay material) and `run_days=30` (finished runs, all terminal states).
   Stored news, `news_revisions` (the provenance log) and any run referenced by
   `source_checkpoints` are never deleted. `news24 db prune` exposes the same
   operation with `--vacuum` for manual or external scheduling.
5. **No new job kind.** Retention is not a separate queue kind: adding one would
   require rebuilding the `job_queue` CHECK constraint that V1.1 migrations must
   keep immutable. The collect payload carries the retention windows instead, so
   `job_queue`, `KINDS` and the schedule contract stay unchanged.

## Consequences

- `news24 jobs install` is the supported way to enable continuous collection;
  the operator must also run `news24 jobs run --loop` as the single worker.
- Retention windows are a policy, not a guarantee of legal archival: raw payload
  older than `snapshot_days` cannot be replayed after pruning.
- Derived titles are provisional provenance: they are re-derivable from stored
  text and must not be treated as source-authored headlines.
- `INCOMPLETE` runs recorded before this change remain in `ingestion_runs` until
  the 30-day run window passes; `audit` reports them until then.

## Deferred

Deeper archive beyond the source window, checkpointed backfill of removed items,
tombstone-based delete detection (the feed drops removed ids silently), per-page
snapshot compression, retention tuning by measurement, and any analysis/report
integration of derived titles.
