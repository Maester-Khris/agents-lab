"""Deterministic stand-in for a model provider."""
from __future__ import annotations

import time


def complete(prompt: str) -> str:
    time.sleep(0.05)
    return "echo: " + prompt[::-1]
