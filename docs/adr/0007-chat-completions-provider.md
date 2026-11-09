# ADR-0007: OpenAI-compatible chat-completions provider for self-hosted gateways

Status: accepted — V1.1 operations

## Why

ADR-0004 shipped a single model transport: the OpenAI **Responses** adapter. The
credentials actually available to this deployment come from pi's configured
provider `iagent/standard` (`https://iagent.iauto.com/v1`, key file
`~/.config/ai-credentials/iauto_api_key`). Measured against that gateway:

- `GET /v1/models` → 200, exposing `iagent/standard` among 7 served models.
- `POST /v1/responses` → **404**: the gateway implements chat completions only.
- `POST /v1/chat/completions` with
  `response_format={"type":"json_schema","strict":true}` → 200 and a valid
  `news24_analysis` payload that passes the local Pydantic contract.

So configuring a key was not sufficient: without a selectable transport the
analysis chain stays dead (`analysis_results`, `evidence_spans` remain empty).

## Decision

1. Add `openai-chat` (`infrastructure/llm/openai_chat.py`). It reuses
   `SYSTEM_PROMPT` and `OUTPUT_SCHEMA`, requests `json_schema` with
   `strict: true`, re-validates locally with Pydantic, and returns the same
   `ModelReply`. Only the transport changes.
2. **Explicit selection, never a fallback.** The `analyze` payload field
   `provider` wins, then `NEWS24_ANALYSIS_PROVIDER`, then the historical
   `openai` default. An unknown provider name fails the job instead of silently
   trying another transport.
3. `provider` is part of `AnalysisSpec`, therefore part of the analysis identity
   hash and of `analysis_results`. The same article analysed over two transports
   yields two distinct, non-interchangeable records.
4. `intelligence enqueue --provider {openai,openai-chat}` is added and the
   enqueue digest mirrors the durable **analysis identity** - article revision,
   provider, model, `prompt_version`, the `SYSTEM_PROMPT` hash and
   `schema_version` - not just `uid|provider|model`. Two earlier bugs followed
   from a coarse key: a second enqueue with a different transport was silently
   deduplicated, and after a prompt upgrade the same revision could not be
   re-analysed at all, because terminal jobs are never retried.
5. The chat adapter's output budget cap defaults to **8192** completion tokens
   (`NEWS24_ANALYSIS_MAX_TOKENS` to override). Reasoning gateways bill reasoning
   inside completion tokens: on `iagent/standard` (DeepSeek V4.1) a ~950
   character item was measured at 4863 reasoning tokens, so the earlier 4096 cap
   returned `finish_reason=length` on long items, which fails closed. The cap is
   not a cost, so it stays generous. `NEWS24_ANALYSIS_REASONING_EFFORT` (or the
   constructor argument) is an opt-in passthrough that lowered reasoning ~25% at
   equal quote matching; it is omitted when unset so gateways that reject the
   parameter do not break.
6. Credentials stay environment-only (`OPENAI_API_KEY`, `OPENAI_BASE_URL`,
   `NEWS24_ANALYSIS_MODEL`). The runtime still does **not** load `.env` (minimal
   install keeps `python-dotenv` optional); `.env` is a gitignored convenience
   file that the operator sources before launching the worker.
   Both transports resolve their budget through `infrastructure/llm/config.py`,
   so the Responses adapter no longer carries its own hard-coded 1200-token cap
   that contradicted point 5 and truncated reasoning models.
7. Truncated, empty or non-JSON model output raises; it is never coerced into a
   neutral result, and no verdict beyond lexical `TEXT_MATCH_ONLY`/`NOT_FOUND`/
   `AMBIGUOUS` is claimed (ADR-0004 stands unchanged).

## Consequences

- Switching gateways is configuration, not code: `NEWS24_ANALYSIS_PROVIDER`
  plus base URL/model.
- Evidence from a chat-completion gateway is only as trustworthy as the same
  local verification chain; quotes remain lexically matched, not semantically
  entailment-checked.
- `analyze` retry backoff is `5s, 10s, then failed` (max 3 attempts). For model
  calls that is aggressive: queue with `jobs enqueue --max-attempts N` when a
  gateway is flaky.
- Terminal jobs cannot be retried or purged: re-enqueueing the same key is
  ignored. The key now covers the whole analysis identity, so a prompt, schema
  or transport change re-enqueues cleanly; re-running the *same* configuration
  over the same revision is still a no-op by design.

## Deferred

Budget and rate-limit enforcement, per-article batch scheduling, model routing
and failover between gateways, streaming, chat-mode `json_object` downgrade for
gateways without `json_schema`, and a supported `jobs retry`/`jobs purge` path.
