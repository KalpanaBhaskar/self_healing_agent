"""Configuration for Level 2 Person 3 AI Recommendations (level2.advice)."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path

DEFAULT_GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"
DEFAULT_PROMPT_VERSION = "l2-advice-prompts-v1.0"
DEFAULT_SECRET_FILE = Path("/run/secrets/groq_key")


def _default_model_name() -> str:
    return (
        os.getenv("GROQ_MODEL")
        or os.getenv("ADVICE_MODEL_NAME")
        or os.getenv("RCA_MODEL_NAME")
        or DEFAULT_GROQ_MODEL
    ).strip()


def _default_api_key_env() -> str:
    return (os.getenv("ADVICE_API_KEY_ENV") or "GROQ_API_KEY").strip()


@dataclass(frozen=True)
class AdviceConfig:
    """Runtime configuration for Groq-backed Level 2 recommendation generation.

    Never hardcodes API keys. Importing or instantiating this class never
    requires a key to be present; keys are read only when sending a request.
    """

    model_name: str = field(default_factory=_default_model_name)
    base_url: str = field(
        default_factory=lambda: (
            os.getenv("GROQ_BASE_URL")
            or os.getenv("ADVICE_BASE_URL")
            or DEFAULT_GROQ_BASE_URL
        ).rstrip("/")
    )
    api_key_env: str = field(default_factory=_default_api_key_env)
    secret_file: Path = DEFAULT_SECRET_FILE
    temperature: float = field(
        default_factory=lambda: float(os.getenv("ADVICE_TEMPERATURE", os.getenv("RCA_MODEL_TEMPERATURE", "0.0")))
    )
    seed: int = field(
        default_factory=lambda: int(os.getenv("ADVICE_SEED", os.getenv("RCA_MODEL_SEED", "42")))
    )
    timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("ADVICE_TIMEOUT_SECONDS", "45.0"))
    )
    max_retries: int = field(
        default_factory=lambda: max(0, min(5, int(os.getenv("ADVICE_MAX_RETRIES", "2"))))
    )
    max_retry_after_seconds: float = 65.0
    max_evidence_chars: int = 12000
    prompt_version: str = DEFAULT_PROMPT_VERSION
    reasoning_effort: str = "low"

    def resolve_api_key(self) -> str | None:
        """Read the Groq API key from the configured env var or Docker secret file."""
        env_key = os.getenv(self.api_key_env)
        if env_key and env_key.strip():
            return env_key.strip()
        if self.secret_file.exists():
            try:
                content = self.secret_file.read_text(encoding="utf-8").strip()
                if content:
                    return content
            except OSError:
                return None
        return None
