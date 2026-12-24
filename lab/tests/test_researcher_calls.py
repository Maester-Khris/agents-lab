"""Model calls: logged before and after, paid once, retried once, never leaking the provider's text."""
import asyncio
import dataclasses
from types import SimpleNamespace

import pytest

from contract import FakeModel, Model, reserve_micro_usd
from gate import CapTripped
from runlog import StaleWriter
from researcher_calls import ModelCallError, litellm_complete, logged_model_call
from researcher_helpers import NODE, make_spec, run

MESSAGES = [{"role": "user", "content": "hi"}]
RATES = {"in_micro_usd_per_1m": 1_000_000, "out_micro_usd_per_1m": 2_000_000}


class Status(Exception):
    def __init__(self, code):
        super().__init__("sk-secret boom")
        self.status_code = code


def call(spec):
    return run(logged_model_call(spec, 0, "plan", MESSAGES, []))


def event(spec):
    return spec.store.events("r1")[0]


def test_the_call_is_reserved_charged_and_replayed(tmp_path):
    model = FakeModel(["ok"])
    spec = make_spec(tmp_path, complete=model)
    first = call(spec)
    assert first == call(spec) and first["content"] == "ok" and len(model.calls) == 1
    e = event(spec)
    assert (e["node"], e["kind"], e["step"], e["state"]) == (NODE, "model", 0, "done")
    assert e["reserved_micro_usd"] == reserve_micro_usd(MESSAGES, [], 100, **RATES)
    assert e["cost_micro_usd"] == 100 + 2  # 100 prompt tokens, 1 completion token
    assert model.calls[0]["max_output_tokens"] == 100


def test_the_request_is_exactly_what_replay_needs(tmp_path):
    spec = make_spec(tmp_path, complete=FakeModel(["ok"]))
    call(spec)
    # Conflict, not a second call, when any of phase, messages or tools differs.
    for args in (("act", MESSAGES, []), ("plan", [], []), ("plan", MESSAGES, [{"x": 1}])):
        with pytest.raises(Exception, match="conflicting"):
            run(logged_model_call(spec, 0, *args))


def test_a_large_reply_is_spilled_and_replayed_whole(tmp_path):
    spec = make_spec(tmp_path, complete=FakeModel(["x" * 20_000]))
    assert call(spec)["content"] == "x" * 20_000
    assert set(event(spec)["response"]) == {"pointer", "bytes", "sha256"}
    assert call(spec)["content"] == "x" * 20_000


@pytest.mark.parametrize("usage", [None, {}, {"prompt_tokens": 0, "completion_tokens": 1},
                                   {"prompt_tokens": 5, "completion_tokens": -1},
                                   {"prompt_tokens": True, "completion_tokens": 1},
                                   {"prompt_tokens": 5.0, "completion_tokens": 1}])
def test_without_usable_usage_the_reserve_is_charged(tmp_path, usage):
    spec = make_spec(tmp_path, complete=FakeModel([{"content": "x", "usage": usage}]))
    assert call(spec)["usage"] is None
    assert event(spec)["cost_micro_usd"] == event(spec)["attempt_micro_usd"]


@pytest.mark.parametrize("error", [Status(503), Status(500), Status(599), Status(408), TimeoutError()])
def test_a_timeout_or_server_error_is_retried_once(tmp_path, error):
    spec = make_spec(tmp_path, complete=FakeModel([error, "ok"]))
    assert call(spec)["content"] == "ok"
    e = event(spec)
    assert e["attempts"] == 2 and e["lost_micro_usd"] == e["attempt_micro_usd"] > 0


def test_a_second_failure_gives_up_and_stays_started(tmp_path):
    model = FakeModel([Status(503), Status(503), "never"])
    spec = make_spec(tmp_path, complete=model)
    with pytest.raises(ModelCallError) as err:
        call(spec)
    assert str(err.value) == "Status:503" and len(model.calls) == 2 and event(spec)["state"] == "started"


@pytest.fixture
def waits(monkeypatch):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    return slept


def test_a_rate_limit_is_waited_out(tmp_path, waits):
    spec = make_spec(tmp_path, complete=FakeModel([Status(429), Status(429), "ok"]))
    assert call(spec)["content"] == "ok"
    e = event(spec)
    assert waits == [30, 90] and e["attempts"] == 3 and e["lost_micro_usd"] == 2 * e["attempt_micro_usd"]


def test_a_rate_limit_that_stays_gives_up(tmp_path, waits):
    model = FakeModel([Status(429), Status(429), Status(429), "never"])
    spec = make_spec(tmp_path, complete=model)
    with pytest.raises(ModelCallError) as err:
        call(spec)
    assert str(err.value) == "Status:429" and len(model.calls) == 3 and event(spec)["state"] == "started"
    assert waits == [30, 90] and err.value.__context__ is None


@pytest.mark.parametrize("error,text", [(Status(400), "Status:400"), (RuntimeError("sk-secret"), "RuntimeError")])
def test_other_errors_are_not_retried_or_quoted(tmp_path, error, text):
    model = FakeModel([error, "never"])
    spec = make_spec(tmp_path, complete=model)
    with pytest.raises(ModelCallError) as err:
        call(spec)
    assert str(err.value) == text and len(model.calls) == 1 and event(spec)["attempts"] == 1
    assert "sk-secret" not in repr(err.value) and (err.value.__cause__ is None and err.value.__context__ is None)


def test_the_cap_stops_the_retry(tmp_path):
    model = FakeModel([Status(503), "never"])
    spec = make_spec(tmp_path, complete=model, caps={"max_model_calls": 1})
    with pytest.raises(CapTripped):
        call(spec)
    assert len(model.calls) == 1


def test_litellm_is_asked_once_and_its_answer_normalised(monkeypatch):
    import litellm
    seen = {}

    def reply(arguments, content=None, usage=True):
        tool = SimpleNamespace(id="provider-id", function=SimpleNamespace(name="read", arguments=arguments))
        message = SimpleNamespace(content=content, tool_calls=[tool])
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="tool_calls")],
                               usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2) if usage else None)

    answers = [reply('{"path": "a"}', "hi"), reply("{bad", usage=False)]

    async def fake(**kwargs):
        seen.update(kwargs)
        return answers.pop(0)

    monkeypatch.setattr(litellm, "acompletion", fake)
    complete = litellm_complete(Model("openai/m", "http://x/v1", 100, 1, 1))
    tools = [{"type": "function", "function": {"name": "read"}}]
    assert run(complete(MESSAGES, tools, 64)) == {
        "content": "hi", "tool_calls": [{"name": "read", "args": {"path": "a"}}], "finish_reason": "tool_calls",
        "usage": {"prompt_tokens": 5, "completion_tokens": 2}}
    assert (seen["model"], seen["api_base"], seen["messages"], seen["tools"], seen["max_tokens"]) == (
        "openai/m", "http://x/v1", MESSAGES, tools, 64)
    assert seen["num_retries"] == 0 and seen["max_retries"] == 0 and seen["timeout"] > 0
    assert "fallbacks" not in seen and "api_key" not in seen
    second = run(complete(MESSAGES, [], 64))
    assert second["content"] == "" and second["usage"] is None and second["tool_calls"][0]["args"] == "{bad"


def test_deeply_nested_arguments_stay_a_string(monkeypatch):
    import litellm
    nested = "[" * 100_000
    tool = SimpleNamespace(function=SimpleNamespace(name="read", arguments=nested))
    message = SimpleNamespace(content=None, tool_calls=[tool])

    async def fake(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="tool_calls")], usage=None)

    monkeypatch.setattr(litellm, "acompletion", fake)
    complete = litellm_complete(Model("openai/m", "http://x/v1", 100, 1, 1))
    assert run(complete(MESSAGES, [], 64))["tool_calls"][0]["args"] == nested


def test_a_stale_owner_cannot_start_or_retry(tmp_path):
    spec = make_spec(tmp_path, complete=FakeModel(["never"]))
    spec.store.take_over("r1")
    with pytest.raises(StaleWriter):
        call(spec)
    taken = make_spec(tmp_path / "b")

    async def lose_the_run(*_):
        taken.store.take_over("r1")
        raise Status(503)

    with pytest.raises(StaleWriter):
        run(logged_model_call(dataclasses.replace(taken, complete=lose_the_run), 0, "plan", MESSAGES, []))


def test_an_interrupted_call_is_made_again_and_counted_twice(tmp_path):
    spec = make_spec(tmp_path, complete=FakeModel([KeyboardInterrupt(), "ok"]))
    with pytest.raises(KeyboardInterrupt):
        call(spec)
    assert call(spec)["content"] == "ok"
    e = event(spec)
    assert e["attempts"] == 2 and e["lost_micro_usd"] == reserve_micro_usd(MESSAGES, [], 100, **RATES)


def sent(monkeypatch, model):
    """The arguments one call to this model hands to LiteLLM."""
    import litellm
    seen = {}

    async def fake(**kwargs):
        seen.update(kwargs)
        message = SimpleNamespace(content="ok", tool_calls=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=None)

    monkeypatch.setattr(litellm, "acompletion", fake)
    run(litellm_complete(model)(MESSAGES, [], 64))
    return seen


def test_an_openrouter_call_carries_the_price_ceiling(monkeypatch):
    """OpenRouter lists its cheapest host's price; without a ceiling the dollar cap would undercount."""
    model = Model("openrouter/a/b", "http://x/v1", 100, 100_000, 400_000)
    assert sent(monkeypatch, model)["extra_body"] == {"provider": {"max_price": {"prompt": 0.1, "completion": 0.4}}}


def test_another_provider_gets_no_ceiling(monkeypatch):
    assert "extra_body" not in sent(monkeypatch, Model("openai/m", "http://x/v1", 100, 100_000, 400_000))


def test_the_key_is_read_from_the_named_variable(monkeypatch):
    monkeypatch.setenv("MY_GATEWAY_KEY", "the-value")
    model = Model("openai/m", "http://x/v1", 100, 1, 1, key_env="MY_GATEWAY_KEY")
    assert sent(monkeypatch, model)["api_key"] == "the-value"


@pytest.mark.parametrize("name, url, capped", [
    ("openai/deepseek/x", "https://openrouter.ai/api/v1", True),
    ("deepseek/x", "https://eu.openrouter.ai/api/v1", True),
    ("openai/m", "https://openrouter.ai.example.com/v1", False),
])
def test_the_ceiling_follows_the_address_too(monkeypatch, name, url, capped):
    """OpenRouter reached as an OpenAI-compatible link is still OpenRouter."""
    assert ("extra_body" in sent(monkeypatch, Model(name, url, 100, 100_000, 400_000))) is capped
