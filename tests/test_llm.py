"""The Claude client, exercised through the real SDK with a mocked HTTP transport."""

from __future__ import annotations

import json

import anthropic
import httpx2
import pytest

from app.generators import GENERATORS
from app.generators.resume import ResumeOutput
from app.llm import FALLBACK_BETA, AnthropicLLM, GenerationError

VALID_RESUME = {
    "headline": "Senior Product Designer",
    "summary": "Designer who ships.",
    "experience": [{"title": "Product Designer", "company": "Acme", "location": "", "dates": "2021 - 2025",
                    "bullets": ["Redesigned onboarding, lifting signups 18%."]}],
    "skills": ["Figma"],
    "education": [],
    "extras": [],
}


def sse(text: str, stop_reason: str = "end_turn") -> bytes:
    events = [
        ("message_start", {"type": "message_start", "message": {
            "id": "msg_test", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [], "stop_reason": None, "stop_sequence": None,
            "usage": {"input_tokens": 12, "output_tokens": 1}}}),
        ("content_block_start", {"type": "content_block_start", "index": 0,
                                 "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                 "delta": {"type": "text_delta", "text": text}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                           "usage": {"output_tokens": 40}}),
        ("message_stop", {"type": "message_stop"}),
    ]
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode()


def make_llm(handler) -> AnthropicLLM:
    client = anthropic.Anthropic(
        api_key="test-key",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    return AnthropicLLM(model="claude-opus-5-5", effort="medium", secret="s3cret", client=client)


def stream_response(body: bytes) -> httpx2.Response:
    return httpx2.Response(200, headers={"content-type": "text/event-stream", "request-id": "req_test"}, content=body)


def test_request_shape_and_parsed_output():
    seen = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return stream_response(sse(json.dumps(VALID_RESUME)))

    gen = GENERATORS["resume"]
    result = make_llm(handler).generate(system=gen.system_prompt, prompt="Write it", output_model=ResumeOutput, user_id=7)

    assert isinstance(result, ResumeOutput)
    assert result.experience[0].company == "Acme"

    body = seen["body"]
    assert seen["url"].startswith("https://api.anthropic.com/v1/messages")
    assert body["model"] == "claude-opus-5-5"
    assert body["stream"] is True
    assert body["max_tokens"] == 32000
    assert body["system"] == gen.system_prompt
    assert body["messages"] == [{"role": "user", "content": "Write it"}]
    assert body["output_config"]["effort"] == "medium"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert set(body["output_config"]["format"]["schema"]["required"]) >= {"headline", "experience", "skills"}
    assert body["fallbacks"] == "default"
    assert FALLBACK_BETA in seen["headers"]["anthropic-beta"]
    assert "thinking" not in body and "temperature" not in body
    # Abuse-monitoring id is an opaque hash, never the raw user id or email.
    assert len(body["metadata"]["user_id"]) == 32 and body["metadata"]["user_id"] != "7"


def test_refusal_is_reported_without_parsing():
    llm = make_llm(lambda req: stream_response(sse("", stop_reason="refusal")))
    with pytest.raises(GenerationError, match="declined"):
        llm.generate(system="s", prompt="p", output_model=ResumeOutput, user_id=1)


def test_truncated_output_is_reported():
    llm = make_llm(lambda req: stream_response(sse('{"headline": "x"', stop_reason="max_tokens")))
    with pytest.raises(GenerationError, match="too long"):
        llm.generate(system="s", prompt="p", output_model=ResumeOutput, user_id=1)


def test_schema_mismatch_is_reported():
    llm = make_llm(lambda req: stream_response(sse(json.dumps({"headline": "only this"}))))
    with pytest.raises(GenerationError, match="unexpected"):
        llm.generate(system="s", prompt="p", output_model=ResumeOutput, user_id=1)


@pytest.mark.parametrize("status, message", [
    (429, "busy"),
    (401, "not configured"),
    (400, "could not process"),
    (500, "had a problem"),
])
def test_api_errors_become_friendly_messages(status, message):
    def handler(request):
        return httpx2.Response(status, json={"type": "error", "error": {"type": "x", "message": "boom"}})

    with pytest.raises(GenerationError, match=message):
        make_llm(handler).generate(system="s", prompt="p", output_model=ResumeOutput, user_id=1)


def test_connection_error_is_reported():
    def handler(request):
        raise httpx2.ConnectError("no route")

    with pytest.raises(GenerationError, match="reach"):
        make_llm(handler).generate(system="s", prompt="p", output_model=ResumeOutput, user_id=1)
