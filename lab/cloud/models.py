"""The default model per role. A price is the most a call may cost, in USD per 1M tokens.

For OpenRouter it is sent with each call as a ceiling, so a run's dollar cap counts at least what is billed.
"""
from __future__ import annotations

from typing import NamedTuple

OPENROUTER = "https://openrouter.ai/api/v1"


class Preset(NamedTuple):
    model: str
    base_url: str
    in_usd_per_1m: float
    out_usd_per_1m: float


# The director calls no model yet: its entry is read once it has a model step.
DEFAULTS = {
    "director": Preset("openrouter/google/gemini-helium", OPENROUTER, 1.50, 7.50),
    "researcher": Preset("openrouter/deepseek/deepseek-v4.1-flash-1214", OPENROUTER, 0.10, 0.40),
}
