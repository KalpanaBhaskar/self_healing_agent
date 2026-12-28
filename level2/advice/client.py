"""Synchronous Groq chat-completions client with bounded retries and telemetry.

Follows the existing Level 1 Groq integration convention in `agent/llm.py`
(`https://api.groq.com/openai/v1/chat/completions`, `GROQ_API_KEY`, JSON mode,
`reasoning_effort="low"` for `openai/gpt-oss*`, and `Retry-After` handling)
using `httpx` so no extra SDK installation is required.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
import time
from typing import Any, Callable

import httpx

from agent.security import mask_sensitive_text
from level2.advice.config import AdviceConfig
from level2.advice.prompts import SYSTEM_PROMPT


class AdviceClientError(RuntimeError):
    """Base error raised for Groq client configuration, transport, or response failures."""

    def __init__(self, message: str, *, retry_count: int = 0, duration_seconds: float = 0.0) -> None:
        super().__init__(message)
        self.retry_count = retry_count
        self.duration_seconds = duration_seconds


class GroqConfigError(AdviceClientError):
    """Raised when required Groq credentials/configuration are missing."""


class GroqAPIError(AdviceClientError):
    """Raised on HTTP errors, rate limits, timeouts, or network failures."""


class GroqMalformedResponseError(AdviceClientError):
    """Raised when the Groq response cannot be parsed into a strict JSON object."""


@dataclass(frozen=True)
class GroqCompletionResult:
    """Parsed JSON response plus operational telemetry from a Groq call."""

    data: dict[str, Any]
    model_name: str
    prompt_version: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    duration_seconds: float
    retry_count: int


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def _reject_non_finite(value: str) -> Any:
    raise ValueError(f"Non-finite JSON constant rejected: {value}")


def _parse_json_object(raw_content: str) -> dict[str, Any]:
    if not isinstance(raw_content, str) or not raw_content.strip():
        raise ValueError("Empty model content")
    cleaned = raw_content.strip()
    parsed = json.loads(cleaned, parse_constant=_reject_non_finite)
    if not isinstance(parsed, dict):
        raise ValueError("Model response must be a JSON object")
    # Ensure entire object is strictly serializable without NaN/Infinity.
    json.dumps(parsed, allow_nan=False)
    return parsed


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        delay = float(header_value.strip())
    except ValueError:
        return None
    if not math.isfinite(delay) or delay < 0:
        return None
    return delay


class GroqAdviceClient:
    """Synchronous HTTP client for Groq structured JSON recommendations."""

    def __init__(
        self,
        config: AdviceConfig | None = None,
        *,
        http_client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config or AdviceConfig()
        self._external_client = http_client
        self._transport = transport
        self._sleep = sleep_fn

    def _get_api_key(self) -> str:
        api_key = self.config.resolve_api_key()
        if not api_key:
            raise GroqConfigError(
                f"Environment variable '{self.config.api_key_env}' is not set "
                "(and no readable secret file was found)."
            )
        return api_key

    def _build_payload(self, user_prompt: str, system_prompt: str) -> dict[str, Any]:
        safe_user, _ = mask_sensitive_text(user_prompt)
        safe_system, _ = mask_sensitive_text(system_prompt)
        payload: dict[str, Any] = {
            "model": self.config.model_name,
            "temperature": self.config.temperature,
            "seed": self.config.seed,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": safe_system},
                {"role": "user", "content": safe_user},
            ],
        }
        if self.config.model_name.startswith("openai/gpt-oss"):
            payload["reasoning_effort"] = self.config.reasoning_effort
        return payload

    def complete_json(
        self,
        user_prompt: str,
        *,
        system_prompt: str = SYSTEM_PROMPT,
    ) -> GroqCompletionResult:
        """Send a sanitized prompt to Groq and return a validated JSON dict + telemetry."""
        start = time.monotonic()
        api_key = self._get_api_key()
        payload = self._build_payload(user_prompt, system_prompt)
        url = f"{self.config.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        retries = 0
        owns_client = self._external_client is None
        client = self._external_client or httpx.Client(
            timeout=self.config.timeout_seconds,
            transport=self._transport,
        )

        last_error: str | None = None
        response: httpx.Response | None = None
        try:
            for attempt in range(self.config.max_retries + 1):
                try:
                    response = client.post(url, json=payload, headers=headers)
                except httpx.TimeoutException as exc:
                    last_error = f"Groq request timed out: {type(exc).__name__}"
                    if attempt < self.config.max_retries:
                        retries += 1
                        self._sleep(min(2.0 ** attempt, 4.0))
                        continue
                    raise GroqAPIError(
                        last_error,
                        retry_count=retries,
                        duration_seconds=round(time.monotonic() - start, 4),
                    ) from exc
                except httpx.HTTPError as exc:
                    last_error = f"Groq transport error: {type(exc).__name__}"
                    if attempt < self.config.max_retries:
                        retries += 1
                        self._sleep(min(2.0 ** attempt, 4.0))
                        continue
                    raise GroqAPIError(
                        last_error,
                        retry_count=retries,
                        duration_seconds=round(time.monotonic() - start, 4),
                    ) from exc

                status = response.status_code
                if status == 429 or 500 <= status <= 599:
                    last_error = f"Groq HTTP {status}"
                    if attempt < self.config.max_retries:
                        retry_after = _parse_retry_after(response.headers.get("retry-after"))
                        if status == 429 and retry_after is not None and retry_after > self.config.max_retry_after_seconds:
                            break
                        delay = retry_after if retry_after is not None else min(2.0 ** attempt, 4.0)
                        retries += 1
                        if delay > 0:
                            self._sleep(delay)
                        continue
                    break

                if response.is_error:
                    raise GroqAPIError(
                        f"Groq HTTP {status}",
                        retry_count=retries,
                        duration_seconds=round(time.monotonic() - start, 4),
                    )
                break
        finally:
            if owns_client:
                client.close()

        duration = round(time.monotonic() - start, 4)
        if response is None or response.is_error:
            raise GroqAPIError(
                last_error or "Groq request failed",
                retry_count=retries,
                duration_seconds=duration,
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise GroqMalformedResponseError(
                "Groq returned non-JSON HTTP response body",
                retry_count=retries,
                duration_seconds=duration,
            ) from exc

        try:
            raw_content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise GroqMalformedResponseError(
                "Groq response missing choices[0].message.content",
                retry_count=retries,
                duration_seconds=duration,
            ) from exc

        try:
            parsed = _parse_json_object(raw_content)
        except (ValueError, TypeError) as exc:
            raise GroqMalformedResponseError(
                f"Malformed JSON recommendation from model: {exc}",
                retry_count=retries,
                duration_seconds=duration,
            ) from exc

        usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        prompt_tokens = int(usage.get("prompt_tokens") or _estimate_tokens(user_prompt))
        completion_tokens = int(usage.get("completion_tokens") or _estimate_tokens(raw_content))
        total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
        model_name = str(body.get("model") or self.config.model_name)

        return GroqCompletionResult(
            data=parsed,
            model_name=model_name,
            prompt_version=self.config.prompt_version,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            duration_seconds=duration,
            retry_count=retries,
        )
