"""Level 2 Person 3 AI Recommendations module.

Public entry point: `advise(ctx, impact)`.
"""

from level2.advice.client import (
    AdviceClientError,
    GroqAPIError,
    GroqAdviceClient,
    GroqCompletionResult,
    GroqConfigError,
    GroqMalformedResponseError,
)
from level2.advice.config import AdviceConfig
from level2.advice.prompts import PROMPT_VERSION
from level2.advice.recommender import advise

__all__ = [
    "AdviceClientError",
    "AdviceConfig",
    "GroqAPIError",
    "GroqAdviceClient",
    "GroqCompletionResult",
    "GroqConfigError",
    "GroqMalformedResponseError",
    "PROMPT_VERSION",
    "advise",
]
