"""Offline contracts for analysis transports: strict schema, explicit provider choice."""

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from news24.application.intelligence.prompt import OUTPUT_SCHEMA
from news24.application.intelligence.service import analysis_job_key
from news24.application.jobs.worker import JobWorker
from news24.domain.analysis import AnalysisCandidate, AnalysisSpec, ModelReply
from news24.domain.ingestion import FetchBatch
from news24.domain.news import NewsArticle
from news24.infrastructure.llm.openai_chat import PROVIDER_NAME, OpenAIChatProvider
from news24.infrastructure.llm.openai_responses import OpenAIResponsesProvider
from news24.infrastructure.sqlite.database import SQLiteNewsStore
from news24.infrastructure.sqlite.job_store import JobStore

NOW = datetime(2026, 11, 3, 0, 0, tzinfo=UTC)
VALID = json.dumps(
    {"sentiment": "positive", "claims": [{"statement": "拟回购股份", "quote": "拟回购股份"}]},
    ensure_ascii=False,
)


def chat_response(content: str | None, finish_reason: str = "stop") -> SimpleNamespace:
    return SimpleNamespace(
        id="chatcmpl-test",
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content), finish_reason=finish_reason
            )
        ],
        usage=SimpleNamespace(prompt_tokens=42, completion_tokens=17),
    )


def install_fake_client(monkeypatch: pytest.MonkeyPatch, response: object) -> list[dict]:
    """Replace openai.AsyncOpenAI with a recording stub; no network is reachable."""
    calls: list[dict] = []

    class FakeCompletions:
        async def create(self, **kwargs: object) -> object:
            calls.append(kwargs)
            return response

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs
            self.chat = SimpleNamespace(completions=FakeCompletions())

        async def __aenter__(self) -> "FakeClient":
            return self

        async def __aexit__(self, *exc: object) -> bool:
            return False

    monkeypatch.setattr("openai.AsyncOpenAI", FakeClient)
    return calls


@pytest.mark.asyncio
async def test_chat_provider_requests_strict_schema_and_validates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = install_fake_client(monkeypatch, chat_response(VALID))
    provider = OpenAIChatProvider(api_key="k", base_url="https://gateway.invalid/v1")
    spec = AnalysisSpec(provider=PROVIDER_NAME, model="iagent/standard")
    reply = await provider.analyze("标题", "拟回购股份", spec)
    assert isinstance(reply.data, AnalysisCandidate) and reply.data.sentiment == "positive"
    assert reply.response_id == "chatcmpl-test"
    assert (reply.input_tokens, reply.output_tokens) == (42, 17)
    request = calls[0]
    assert request["model"] == "iagent/standard"
    assert request["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "news24_analysis", "strict": True, "schema": OUTPUT_SCHEMA,
        },
    }
    assert [m["role"] for m in request["messages"]] == ["system", "user"]
    assert "拟回购股份" in request["messages"][1]["content"]


@pytest.mark.asyncio
async def test_chat_provider_passes_reasoning_effort_only_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NEWS24_ANALYSIS_REASONING_EFFORT", raising=False)
    calls = install_fake_client(monkeypatch, chat_response(VALID))
    spec = AnalysisSpec(provider=PROVIDER_NAME, model="iagent/standard")
    # Unset: the parameter must be omitted so non-reasoning gateways do not 400.
    await OpenAIChatProvider(api_key="k").analyze(None, "拟回购股份", spec)
    assert "reasoning_effort" not in calls[-1]
    assert calls[-1]["extra_body"] == {}
    # Explicit constructor value wins.
    await OpenAIChatProvider(api_key="k", reasoning_effort="low").analyze(
        None, "拟回购股份", spec
    )
    assert calls[-1]["extra_body"] == {"reasoning_effort": "low"}
    # Environment fallback is honoured when the constructor does not set it.
    monkeypatch.setenv("NEWS24_ANALYSIS_REASONING_EFFORT", "high")
    await OpenAIChatProvider(api_key="k").analyze(None, "拟回购股份", spec)
    assert calls[-1]["extra_body"] == {"reasoning_effort": "high"}
    # A present-but-blank setting must also omit the parameter.
    await OpenAIChatProvider(api_key="k", reasoning_effort="  ").analyze(
        None, "拟回购股份", spec
    )
    assert calls[-1]["extra_body"] == {}
    monkeypatch.setenv("NEWS24_ANALYSIS_MAX_TOKENS", "1234")
    assert OpenAIChatProvider(api_key="k").max_tokens == 1234


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "message"),
    [
        (chat_response(VALID, finish_reason="length"), "truncated"),
        (chat_response(None), "completed structured response"),
        (chat_response("not json"), "Expecting value"),
    ],
)
async def test_chat_provider_fails_closed(
    monkeypatch: pytest.MonkeyPatch, response: object, message: str
) -> None:
    install_fake_client(monkeypatch, response)
    provider = OpenAIChatProvider(api_key="k", base_url="https://gateway.invalid/v1")
    with pytest.raises((RuntimeError, ValueError), match=message):
        await provider.analyze(None, "文本", AnalysisSpec(provider=PROVIDER_NAME, model="m"))


async def test_chat_provider_requires_explicit_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Legacy modules call load_dotenv(), so ambient credentials may exist: this
    # test must not depend on the operator's local environment either way.
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("NEWS24_ANALYSIS_MAX_TOKENS", raising=False)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        await OpenAIChatProvider(api_key="", base_url="x").analyze(
            None, "文本", AnalysisSpec(provider=PROVIDER_NAME, model="m")
        )
    with pytest.raises(ValueError, match="provider='openai-chat'"):
        await OpenAIChatProvider(api_key="k").analyze(
            None, "文本", AnalysisSpec(provider="openai", model="m")
        )
    with pytest.raises(ValueError, match="max_tokens"):
        OpenAIChatProvider(api_key="k", max_tokens=0)
    # Reasoning gateways bill reasoning inside completion tokens: a tight cap
    # truncates the structured output, so the default stays generous.
    assert OpenAIChatProvider(api_key="k").max_tokens == 8192
    # The Responses adapter must refuse the chat provider name too.
    with pytest.raises(ValueError, match="provider='openai'"):
        await OpenAIResponsesProvider(api_key="k").analyze(
            None, "文本", AnalysisSpec(provider=PROVIDER_NAME, model="m")
        )


class RecordingProvider:
    """Stands in for the gateway client while still writing real analysis rows."""

    constructed: list[str] = []

    def __init__(self, *args: object, **kwargs: object) -> None:
        RecordingProvider.constructed.append("chat")

    async def analyze(self, title: str | None, content: str, spec: AnalysisSpec) -> ModelReply:
        return ModelReply(
            data=AnalysisCandidate.model_validate(
                {"sentiment": "neutral", "claims": [
                    {"statement": "公司拟回购股份", "quote": "拟回购股份"}]}
            ),
            response_id="stub-1",
            input_tokens=1,
            output_tokens=1,
        )


def _seed_article(store: SQLiteNewsStore) -> None:
    store.begin_run("seed", "sina_7x24", "all")
    store.apply_batch(
        "seed", "sina_7x24", "all",
        FetchBatch(articles=[NewsArticle(
            uid="sina_7x24:1", source="sina_7x24", source_id="1", title="标题",
            content_raw="公司公告称，拟回购股份。", content_text="公司公告称，拟回购股份。",
            published_at=datetime.fromisoformat("2026-11-03T08:00:00+08:00"),
            fetched_at=NOW, content_hash="a" * 64, raw={"id": 1},
        )]),
    )


@pytest.mark.asyncio
async def test_worker_selects_transport_from_payload_or_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    RecordingProvider.constructed.clear()
    monkeypatch.setattr(
        "news24.application.jobs.worker.OpenAIChatProvider", RecordingProvider
    )
    with SQLiteNewsStore(tmp_path / "db.sqlite3") as store:
        store.migrate()
        _seed_article(store)
        jobs = JobStore(store)
        assert jobs.enqueue(
            "a1", "analyze",
            {"uid": "sina_7x24:1", "provider": PROVIDER_NAME, "model": "iagent/standard"},
            now=NOW,
        )
        worker = JobWorker(store, clock=lambda: NOW)
        assert (await worker.run_once())["state"] == "SUCCEEDED"
        row = store.conn.execute(
            "SELECT provider, model FROM analysis_results"
        ).fetchone()
        assert (row["provider"], row["model"]) == (PROVIDER_NAME, "iagent/standard")
        assert RecordingProvider.constructed == ["chat"]

        # An unnamed transport is an error, not a silent fallback to Responses.
        assert jobs.enqueue(
            "a2", "analyze",
            {"uid": "sina_7x24:1", "provider": "gateway-xyz", "model": "m"},
            now=NOW,
        )
        failed = await worker.run_once()
        assert failed["state"] == "RETRY_WAIT"
        assert "unsupported analysis provider: gateway-xyz" in failed["error"]


def responses_response(text: str | None, status: str = "completed") -> SimpleNamespace:
    return SimpleNamespace(
        id="resp-test",
        status=status,
        output_text=text,
        usage=SimpleNamespace(input_tokens=11, output_tokens=22),
    )


def install_fake_responses_client(
    monkeypatch: pytest.MonkeyPatch, response: object
) -> list[dict]:
    """Replace openai.AsyncOpenAI with a stub exposing only `responses.create`."""
    calls: list[dict] = []

    class FakeResponses:
        async def create(self, **kwargs: object) -> object:
            calls.append(kwargs)
            return response

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            self.responses = FakeResponses()

        async def __aenter__(self) -> "FakeClient":
            return self

        async def __aexit__(self, *exc: object) -> bool:
            return False

    monkeypatch.setattr("openai.AsyncOpenAI", FakeClient)
    return calls


@pytest.mark.asyncio
async def test_responses_provider_shares_the_budget_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hard-coded cap in one transport silently truncated reasoning models."""
    monkeypatch.delenv("NEWS24_ANALYSIS_MAX_TOKENS", raising=False)
    monkeypatch.delenv("NEWS24_ANALYSIS_REASONING_EFFORT", raising=False)
    calls = install_fake_responses_client(monkeypatch, responses_response(VALID))
    spec = AnalysisSpec(provider="openai", model="gpt-test")

    reply = await OpenAIResponsesProvider(api_key="k").analyze("标题", "拟回购股份", spec)
    assert reply.output_tokens == 22
    assert calls[-1]["max_output_tokens"] == 8192
    assert calls[-1]["extra_body"] == {}

    await OpenAIResponsesProvider(
        api_key="k", max_output_tokens=500, reasoning_effort="low"
    ).analyze("标题", "拟回购股份", spec)
    assert calls[-1]["max_output_tokens"] == 500
    assert calls[-1]["extra_body"] == {"reasoning": {"effort": "low"}}

    monkeypatch.setenv("NEWS24_ANALYSIS_MAX_TOKENS", "2048")
    monkeypatch.setenv("NEWS24_ANALYSIS_REASONING_EFFORT", "  ")
    await OpenAIResponsesProvider(api_key="k").analyze("标题", "拟回购股份", spec)
    assert calls[-1]["max_output_tokens"] == 2048
    assert calls[-1]["extra_body"] == {}

    with pytest.raises(ValueError, match="max_tokens"):
        OpenAIResponsesProvider(api_key="k", max_output_tokens=0)


def test_analysis_job_key_tracks_the_analysis_identity() -> None:
    """A prompt change must enqueue a new job, not be deduplicated away."""
    revision = "a" * 64
    base = AnalysisSpec(provider="openai-chat", model="iagent/standard")
    key = analysis_job_key("sina_7x24:1", revision, base)
    assert key.startswith("analyze:")
    assert analysis_job_key("sina_7x24:1", revision, base) == key
    assert analysis_job_key("sina_7x24:2", revision, base) != key
    assert analysis_job_key("sina_7x24:1", "b" * 64, base) != key
    for change in (
        {"prompt_version": "news24-evidence-v3"},
        {"schema_version": "2"},
        {"model": "other-model"},
        {"provider": "openai"},
    ):
        assert analysis_job_key(
            "sina_7x24:1", revision, base.model_copy(update=change)
        ) != key
