"""The adapter to the real API, against a fake HTTP server. No network, no key."""

import json

import anthropic
import httpx2
import pytest

from refund_desk.model import ClaudeModel, ModelUnavailable, NoCredentials

REPLY = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-sonnet-5-6",
    "content": [
        {"type": "thinking", "thinking": "", "signature": "abc"},
        {"type": "tool_use", "id": "toolu_1", "name": "get_order", "input": {"order_id": "Q-1"}},
    ],
    "stop_reason": "tool_use",
    "stop_sequence": None,
    "usage": {
        "input_tokens": 10,
        "output_tokens": 5,
        "cache_read_input_tokens": 3,
        "cache_creation_input_tokens": 2,
    },
}
CALL = {
    "role": "investigator",
    "system": "Be brief.",
    "messages": [{"role": "user", "content": "hello"}],
    "tools": [{"name": "get_order", "description": "", "input_schema": {"type": "object"}}],
}


def model_answering(status: int, body: dict, sent: list) -> ClaudeModel:
    def handler(http_request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(http_request.content))
        return httpx2.Response(status, json=body)

    model = ClaudeModel.__new__(ClaudeModel)
    model.model, model.effort = "claude-sonnet-5-6", "medium"
    model.client = anthropic.Anthropic(
        api_key="not-a-key",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    return model


def test_a_reply_becomes_a_turn():
    turn = model_answering(200, REPLY, []).complete(**CALL)
    assert turn.stop_reason == "tool_use"
    assert [(c.id, c.name, c.arguments) for c in turn.tool_calls] == [
        ("toolu_1", "get_order", {"order_id": "Q-1"})
    ]
    assert turn.usage.total == 20
    assert turn.model == "claude-sonnet-5-6"


def test_the_request_carries_everything():
    sent: list = []
    model_answering(200, REPLY, sent).complete(**CALL)
    body = sent[0]
    assert body["system"] == CALL["system"]
    assert body["tools"] == CALL["tools"]
    assert body["messages"] == CALL["messages"]
    assert body["output_config"] == {"effort": "medium"}
    assert body["cache_control"] == {"type": "ephemeral"}


def test_the_assistant_turn_goes_back_unchanged():
    """The API ties thinking blocks to the conversation, so they must be returned as they came."""
    sent: list = []
    model = model_answering(200, REPLY, sent)
    turn = model.complete(**CALL)
    history = [*CALL["messages"], {"role": "assistant", "content": turn.content}]
    model.complete(**(CALL | {"messages": history}))
    assert sent[1]["messages"][1]["content"] == REPLY["content"]


@pytest.mark.parametrize("status", [429, 500, 529])
def test_an_outage_is_not_the_agents_fault(status):
    """AC-18"""
    error = {"type": "error", "error": {"type": "api_error", "message": "busy"}}
    with pytest.raises(ModelUnavailable):
        model_answering(status, error, []).complete(**CALL)


def test_a_bad_request_is_a_bug_and_is_not_hidden():
    error = {"type": "error", "error": {"type": "invalid_request_error", "message": "no"}}
    with pytest.raises(anthropic.BadRequestError):
        model_answering(400, error, []).complete(**CALL)


def test_a_refused_key_is_named():
    error = {"type": "error", "error": {"type": "authentication_error", "message": "no"}}
    with pytest.raises(NoCredentials):
        model_answering(401, error, []).complete(**CALL)


def test_a_missing_key_is_named(monkeypatch, tmp_path):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(NoCredentials):
        ClaudeModel().complete(**CALL)
