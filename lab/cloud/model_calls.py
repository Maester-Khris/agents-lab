"""Model calls, logged before and after so replay never pays twice and lost attempts are counted."""
from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from contract import Complete, LaneSpec, Model, micro_usd, reserve_micro_usd
from researcher_common import spill_response, unspill_response
from runlog import MemoryStore

TIMEOUT_SECONDS = 120
RATE_LIMIT_WAITS = (30, 90)  # seconds; together they outlast a two minute provider cooldown


class ModelCallError(Exception):
    """A model call failed without leaking provider text."""


@dataclass(frozen=True)
class Caller:
    """What a logged call reads from a LaneSpec, for a caller that is not a lane."""
    run_id: str
    node: str
    fence: int
    lane_root: Path  # a large reply is spilled under it
    model: Model
    store: MemoryStore
    admit: Callable
    complete: Complete | None


def _status_code(err: Exception) -> int | None:
    status = getattr(err, "status_code", None)
    return status if type(status) is int else None


def _retryable(err: Exception) -> bool:
    if isinstance(err, TimeoutError):
        return True
    status = _status_code(err)
    return status is not None and (status == 408 or 500 <= status <= 599)


def _error_label(err: Exception) -> str:
    status = _status_code(err)
    name = type(err).__name__
    return f"{name}:{status}" if status is not None else name


def _parse_args(raw):
    try:
        return json.loads(raw)
    except (TypeError, ValueError, RecursionError):  # the model writes this; deep nesting is its mistake, not ours
        return raw


def _usable_usage(usage) -> bool:
    return (
        isinstance(usage, dict)
        and type(usage.get("prompt_tokens")) is int
        and type(usage.get("completion_tokens")) is int
        and usage["prompt_tokens"] > 0
        and usage["completion_tokens"] >= 0
    )


def _is_openrouter(model: Model) -> bool:
    """By name or by address: OpenRouter reached as an OpenAI-compatible link bills the same way."""
    host = urlsplit(model.base_url).hostname or ""
    return model.model.startswith("openrouter/") or host == "openrouter.ai" or host.endswith(".openrouter.ai")


def litellm_complete(model: Model) -> Complete:
    async def complete(messages: list, tools: list, max_output_tokens: int) -> dict:
        import litellm

        litellm.suppress_debug_info = True  # it prints a banner around every provider error
        kwargs = {
            "model": model.model,
            "api_base": model.base_url,
            "messages": messages,
            "max_tokens": max_output_tokens,
            "num_retries": 0,
            "max_retries": 0,
            "timeout": TIMEOUT_SECONDS,
        }
        if tools:
            kwargs["tools"] = tools
        if model.key_env:
            kwargs["api_key"] = os.environ[model.key_env]
        if _is_openrouter(model):
            # OpenRouter lists its cheapest host's price: without a ceiling the run's dollar cap would undercount.
            kwargs["extra_body"] = {"provider": {"max_price": {"prompt": model.in_micro_usd_per_1m / 1e6,
                                                               "completion": model.out_micro_usd_per_1m / 1e6}}}
        response = await litellm.acompletion(**kwargs)
        choice = response.choices[0]
        message = choice.message
        tool_calls = [
            {"name": call.function.name, "args": _parse_args(call.function.arguments)}
            for call in (getattr(message, "tool_calls", None) or ())
        ]
        raw_usage = getattr(response, "usage", None)
        if raw_usage is None:
            usage = None
        elif isinstance(raw_usage, dict):
            usage = {
                "prompt_tokens": raw_usage.get("prompt_tokens"),
                "completion_tokens": raw_usage.get("completion_tokens"),
            }
        else:
            usage = {
                "prompt_tokens": getattr(raw_usage, "prompt_tokens", None),
                "completion_tokens": getattr(raw_usage, "completion_tokens", None),
            }
        return {
            "content": message.content or "",
            "tool_calls": tool_calls,
            "usage": usage,
            "finish_reason": choice.finish_reason,
        }

    return complete


async def logged_model_call(spec: LaneSpec | Caller, step: int, phase: str, messages: list, tools: list, *,
                            keep: Callable[[dict], dict] = lambda response: response) -> dict:
    """Return the model's response, or what `keep` makes of it, which is also what the log holds."""
    node = spec.node
    max_output_tokens = spec.model.max_output_tokens
    rates = {
        "in_micro_usd_per_1m": spec.model.in_micro_usd_per_1m,
        "out_micro_usd_per_1m": spec.model.out_micro_usd_per_1m,
    }
    request = {
        "phase": phase,
        "model": spec.model.model,
        "messages": messages,
        "tools": tools,
        "max_output_tokens": max_output_tokens,
    }
    reserve = reserve_micro_usd(messages, tools, max_output_tokens, **rates)

    complete = None
    waits, retried = iter(RATE_LIMIT_WAITS), False
    while True:  # ends: the waits run out, and anything else is retried once
        event = spec.store.begin(
            spec.run_id, node, step, "model", request,
            fence=spec.fence, reserve_micro_usd=reserve, admit=spec.admit,
        )
        if event["state"] == "done":
            return unspill_response(spec.lane_root, node, step, event["response"])
        if complete is None:
            complete = spec.complete or litellm_complete(spec.model)
        try:
            response = await complete(messages, tools, max_output_tokens)
            break
        except Exception as err:
            wait = None
            if _status_code(err) == 429:
                wait = next(waits, None)
            elif not retried and _retryable(err):
                retried, wait = True, 0
            label = _error_label(err)
        # Out here, so the provider's text is not even reachable as __context__, of this error or of a cancelled wait.
        if wait is None:
            raise ModelCallError(label)
        await asyncio.sleep(wait)

    usage = response.get("usage")
    if _usable_usage(usage):
        cost = micro_usd(usage["prompt_tokens"], usage["completion_tokens"], **rates)
    else:
        response = {**response, "usage": None}
        cost = reserve

    response = keep(response)
    spilled = spill_response(spec.lane_root, node, step, response)
    spec.store.finish(spec.run_id, node, step, spilled, cost_micro_usd=cost, fence=spec.fence)
    return response
