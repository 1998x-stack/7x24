# Changelog

Project history is preserved in GitHub pull requests and historical ADRs. This file summarizes the supported runtime transitions.

## Unreleased — V1.1 repository and architecture refactor

- Continuous collection: `jobs install` now defaults to `--max-pages 18` so a
  poll can prove coverage of the full rolling window and advance the watermark;
  `INCOMPLETE` runs are no longer the normal state.
- Flash headlines are derived from the leading 【...】 marker when the feed omits
  `title` (7x24 items); stored text is unchanged and plain sentences keep no title.
- Bounded retention: raw `source_snapshots` (7 days) and finished runs (30 days)
  are pruned after every committed ingestion, plus a manual `news24 db prune
  --snapshots-days N --runs-days M [--vacuum]` for external scheduling.
- Prompt policy v2 (`news24-evidence-v2`): quotes must be a contiguous substring of
  `CONTENT` and never of `TITLE`. Wording is kept short deliberately - on the
  deployed reasoning gateway (DeepSeek V4.1) longer instructions increased
  reasoning tokens without improving lexical quote matching, and the prompt hash
  is part of the analysis identity.
- Chat transport budget raised to 8192 completion tokens (reasoning is billed
  inside the cap; 4096 truncated long items) plus an opt-in
  `NEWS24_ANALYSIS_REASONING_EFFORT` passthrough.
- `analyze` enqueue keys now mirror the whole analysis identity (article
  revision, provider, model, prompt version and hash, schema version). A prompt
  upgrade used to be silently deduplicated against a terminal job, so an
  already-analysed revision could never be re-run.
- Both model transports resolve their completion budget through one shared
  policy; the Responses adapter no longer hard-codes a 1200-token cap that
  truncated reasoning models.
- Canonical package boundaries: domain, application, infrastructure and interfaces.
- Model transports are explicitly selectable: `openai` (Responses) or `openai-chat`
  (`/v1/chat/completions`, for gateways such as iagent that have no `/v1/responses`),
  chosen by the analyze payload or `NEWS24_ANALYSIS_PROVIDER`; the provider is part
  of the analysis identity and of `intelligence enqueue --provider`. Unknown
  transports fail the job instead of falling back. See `docs/adr/0007`.
- Backwards-compatible `news24.*` import facades and unchanged CLI command syntax.
- Legacy pre-V0.2 pipeline quarantined under `legacy/`, historical regression moved to `tests/legacy`.
- Historical sample files and old status reports moved from root to examples/archive.
- Single canonical location for versioned SQL migrations and shipped Web assets.
- Minimal default install with optional `llm` and `legacy` extras; architecture and wheel-content CI gates.
- GitHub templates, contributor instructions and security disclosure policy.

## V1.0 consolidated core

- SQLite-backed durable ingestion, jobs, reports, evidence intelligence, candidate events and immutable operator reviews.
- Local provenance Workbench with browser end-to-end checks and honest offline readiness diagnostics.

## V0.2–V0.5

See `docs/adr/`, `docs/runbooks/` and merged GitHub PRs for incremental migration details.

### Compatibility

Python entrypoint `news24` is stable; old `news24.core`, `news24.ingestion`, `news24.storage` and similar import paths forward to canonical implementations. Historical import paths `src.*` are not shipped in the wheel; run those only from the checked-out `legacy/` tree. An older News24 executable refuses databases with a newer schema version by design.
