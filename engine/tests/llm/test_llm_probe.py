"""Capability probe: tries modes in order, records each, picks the first that works."""

import json
from types import SimpleNamespace

import openai
from test_llm_client import KEY, REQ, FakeAnthropic, FakeOpenAI, provider, status_error

from parsemaxxing.llm import probe

OK = {"status": "ok", "number": 7}


def tool_reply(args: dict):
    call = SimpleNamespace(function=SimpleNamespace(arguments=json.dumps(args)))
    msg = SimpleNamespace(content=None, tool_calls=[call])
    usage = SimpleNamespace(prompt_tokens=10, completion_tokens=20)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=msg, finish_reason="stop")], usage=usage
    )


def never(name):
    raise AssertionError("no key needed with an injected client")


def test_first_mode_that_works_is_chosen():
    fake = FakeOpenAI([OK])
    result = probe(provider("a"), never, fake)
    assert result.ok and result.mode == "json_schema" and len(result.tries) == 1
    assert result.usage.tokens == 100 and result.latency_ms >= 0
    fmt = fake.requests[0]["response_format"]
    assert fmt["json_schema"]["strict"] is True


def test_falls_through_to_tool_call_and_records_each_try():
    refused = status_error(openai.BadRequestError, 400, f"bad key {KEY} and prompt")
    fake = FakeOpenAI([refused, tool_reply(OK)])
    result = probe(provider("a"), never, fake)
    assert result.ok and result.mode == "tool_call"
    assert [(t.mode, t.ok) for t in result.tries] == [("json_schema", False), ("tool_call", True)]
    assert result.tries[0].error == "provider a: BadRequestError (HTTP 400)"
    assert KEY not in result.model_dump_json()


def test_json_mode_validates_and_carries_the_schema():
    fake = FakeOpenAI([{"status": "no"}, {"nope": 1}, OK])
    result = probe(provider("a"), never, fake)
    assert result.mode == "json_mode" and result.tries[0].error.startswith("BadOutput")
    third = fake.requests[2]
    assert third["response_format"] == {"type": "json_object"}
    assert '"number"' in third["messages"][0]["content"]


def test_nothing_works():
    errors = [openai.APIConnectionError(request=REQ)] * 3
    result = probe(provider("a"), never, FakeOpenAI(errors))
    assert not result.ok and result.mode is None and len(result.tries) == 3
    assert all("APIConnectionError" in t.error for t in result.tries)


def test_unexpected_sdk_error_is_recorded_not_raised():
    class Quirk(Exception):
        pass

    fake = FakeOpenAI([Quirk(f"leak {KEY}"), tool_reply(OK)])
    result = probe(provider("a"), never, fake)
    assert result.tries[0].error == "Quirk" and result.mode == "tool_call"


def test_anthropic_probe():
    result = probe(provider("c", kind="anthropic"), never, FakeAnthropic([OK]))
    assert result.ok and result.mode == "json_schema" and result.usage.tokens == 100


def test_response_without_choices_is_bad_output():
    empty = SimpleNamespace(choices=[], usage=None)
    result = probe(provider("a"), never, FakeOpenAI([empty, empty, empty]))
    assert not result.ok and result.usage.output_tokens == 3 * 512
