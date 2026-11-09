"""OpenAI-compatible chat-completions adapter for self-hosted model gateways.

The Responses API is not universal: gateways such as `iagent` expose only
`/v1/chat/completions`. This adapter keeps the V0.5 evidence contract unchanged
(strict JSON schema, local re-validation, no silent neutral fallback) and only
changes the transport, so the provider name is part of the analysis identity.
"""

import json
import os

from news24.application.intelligence.prompt import OUTPUT_SCHEMA, SYSTEM_PROMPT
from news24.domain.analysis import AnalysisCandidate, AnalysisSpec, ModelReply
from news24.infrastructure.llm.config import resolve_max_tokens, resolve_reasoning_effort

PROVIDER_NAME = "openai-chat"


class OpenAIChatProvider:
    """Strict structured output over `/v1/chat/completions`. No implicit fallback.

    The output budget is a cap, not a cost, and reasoning gateways bill their
    reasoning inside completion tokens: measured on iagent/standard (DeepSeek V4.1)
    a ~950 character item needed 4863 reasoning tokens for a valid payload, so the
    default cap is 8192 with no silent downgrade. `reasoning_effort` is gateway
    specific (DeepSeek accepts low/high/xhigh/max or 1-100), so it is opt-in via the
    constructor or `NEWS24_ANALYSIS_REASONING_EFFORT`, travels in `extra_body`
    rather than as a typed parameter, and is omitted when unset.
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
    ) -> None:
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.base_url = base_url or os.getenv("OPENAI_BASE_URL")
        self.max_tokens = resolve_max_tokens(max_tokens)
        self.reasoning_effort = resolve_reasoning_effort(reasoning_effort)

    async def analyze(self, title: str | None, content: str, spec: AnalysisSpec) -> ModelReply:
        if spec.provider != PROVIDER_NAME:
            raise ValueError(f"OpenAIChatProvider requires provider='{PROVIDER_NAME}'")
        if not self.api_key:
            raise RuntimeError("OPENAI_API_KEY is required; no silent neutral fallback")
        if len(content) > 12000:
            raise ValueError("input exceeds the configured max content length (12000)")
        from openai import AsyncOpenAI

        # Gateway-specific reasoning controls go through extra_body so we do not
        # claim the OpenAI typed surface, and are omitted entirely when unset.
        extra_body: dict[str, object] = {}
        if self.reasoning_effort is not None:
            extra_body["reasoning_effort"] = self.reasoning_effort
        async with AsyncOpenAI(api_key=self.api_key, base_url=self.base_url) as client:
            response = await client.chat.completions.create(
                model=spec.model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": "TITLE:\n" + (title or "") + "\nCONTENT:\n" + content,
                    },
                ],
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "news24_analysis",
                        "strict": True,
                        "schema": OUTPUT_SCHEMA,
                    },
                },
                max_tokens=self.max_tokens,
                extra_body=extra_body,
            )
        if not response.choices:
            raise RuntimeError("model returned no choices")
        choice = response.choices[0]
        if getattr(choice, "finish_reason", None) == "length":
            raise RuntimeError("model response truncated; structured output incomplete")
        text = choice.message.content
        if not text:
            raise RuntimeError("model did not return a completed structured response")
        output = AnalysisCandidate.model_validate(json.loads(text))
        usage = response.usage
        return ModelReply(
            data=output,
            response_id=response.id,
            input_tokens=usage.prompt_tokens if usage is not None else None,
            output_tokens=usage.completion_tokens if usage is not None else None,
        )
