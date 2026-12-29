import json
import threading
import httpx
import pytest
from flowwriter import provider
from flowwriter.domain import Provider, REPHRASE_PROMPT, WORKED_EXAMPLES, normalized_base_url, permits_key_transport
from flowwriter.provider import ChatClient, ProviderError, RequestCancelled, _BoundaryFilter

P = Provider("t", "Test", "http://localhost:11434/v1", "any-model", False)


def test_model_agnostic_completion():
    def handler(request):
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        assert payload["model"] == "any-model"
        assert payload["stream"] is False
        assert "selected" in payload["messages"][1]["content"]
        return httpx.Response(200, json={"choices": [{"message": {"content": "Updated selected"}}]})
    chunks = []
    result = ChatClient(httpx.MockTransport(handler)).generate(P, "", "Refine", "selected", chunks.append)
    assert result == "Updated selected"
    assert chunks == ["Updated selected"]


def test_sse_streaming():
    body = ('data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"world"}}]}\n\n'
            'data: [DONE]\n\n')
    def handler(_):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)
    chunks = []
    p = Provider(P.id, P.name, P.base_url, P.model, True)
    result = ChatClient(httpx.MockTransport(handler)).generate(p, "", "Summarize", "abc", chunks.append)
    assert result == "Hello world"
    assert chunks == ["Hello ", "Hello world"]


def test_invalid_json_and_auth_error():
    client = ChatClient(httpx.MockTransport(lambda _: httpx.Response(401, json={"error": "DO NOT LEAK"})))
    with pytest.raises(ProviderError) as caught:
        client.generate(P, "secret-key", "Refine", "selected")
    assert caught.value.code == "auth"
    assert "DO NOT LEAK" not in str(caught.value)
    client = ChatClient(httpx.MockTransport(lambda _: httpx.Response(200, text="not-json")))
    with pytest.raises(ProviderError) as caught:
        client.generate(P, "", "Refine", "selected")
    assert caught.value.code == "invalid_json"


def test_insecure_key_rejected_and_local_allowed():
    insecure = Provider("1", "Insecure", "http://192.168.1.40:4001/v1", "qwen2.5vl:latest")
    with pytest.raises(ProviderError) as caught:
        ChatClient().generate(insecure, "secret", "Summarize", "test")
    assert caught.value.code == "insecure_connection"
    assert not permits_key_transport(insecure.base_url)
    assert permits_key_transport(P.base_url)
    assert permits_key_transport("https://remote.example/v1")


def test_cancellation_before_connect():
    event = threading.Event()
    event.set()
    with pytest.raises(RequestCancelled):
        ChatClient().generate(P, "", "Refine", "text", cancel=event)


def test_keep_alive_uses_a_one_token_completion_without_user_text():
    def handler(request):
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer saved-key"
        assert json.loads(request.content) == {
            "model": "any-model", "stream": False, "max_tokens": 1,
            "messages": [{"role": "user", "content": "Reply OK."}],
        }
        return httpx.Response(200, json={"choices": [{"message": {"reasoning_content": "OK"}}]})

    profile = Provider(P.id, P.name, P.base_url, P.model, stream=True, keep_alive=True)
    ChatClient(httpx.MockTransport(handler)).keep_alive(profile, "saved-key")


def test_keep_alive_uses_existing_transport_and_error_checks():
    client = ChatClient(httpx.MockTransport(lambda _: httpx.Response(401, json={"error": "private"})))
    with pytest.raises(ProviderError) as caught:
        client.keep_alive(P, "bad-key")
    assert caught.value.code == "auth" and "private" not in str(caught.value)
    insecure = Provider("lan", "LAN", "http://192.0.2.1/v1", "example-model")
    with pytest.raises(ProviderError) as caught:
        client.keep_alive(insecure, "saved-key")
    assert caught.value.code == "insecure_connection"


def test_base_url_contract():
    assert normalized_base_url("https://api.example/v1/") == "https://api.example/v1"
    for value in ("api.example/v1", "https://u:pass@api.example/v1", "https://api.example/v1/chat/completions"):
        with pytest.raises(ValueError):
            normalized_base_url(value)


def _reply(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def test_rephrase_sends_example_turns_and_no_boundary_to_echo():
    seen = []
    client = ChatClient(httpx.MockTransport(lambda r: seen.append(json.loads(r.content)) or _reply("Fixed.")))
    client.generate(P, "", REPHRASE_PROMPT, "i has a question")
    messages = seen[0]["messages"]
    assert messages[0] == {"role": "system", "content": REPHRASE_PROMPT}
    assert [m["role"] for m in messages[1:]] == ["user", "assistant"] * len(WORKED_EXAMPLES[REPHRASE_PROMPT].pairs) + ["user"]
    assert messages[-1]["content"].endswith("\ni has a question")
    assert "source_text" not in json.dumps(messages)
    assert seen[0]["temperature"] == provider.TEMPERATURE


@pytest.mark.parametrize("instruction, source, answer, shown", [
    (REPHRASE_PROMPT, "we paid 700", "We paid $700.", "We paid 700."),
    (REPHRASE_PROMPT, "diffrence of 1200", "A difference of € 1,200.", "A difference of 1,200."),
    (REPHRASE_PROMPT, "we paid $700", "We paid $700.", "We paid $700."),
    (REPHRASE_PROMPT, "we paid 700 dollars", "We paid $700.", "We paid $700."),
    ("Write it as a price", "700", "$700", "$700"),
])
def test_rephrase_takes_out_a_currency_sign_that_the_text_does_not_have(instruction, source, answer, shown):
    client, seen = ChatClient(httpx.MockTransport(lambda r: _reply(answer))), []
    assert client.generate(P, "", instruction, source, seen.append) == shown
    assert seen[-1] == shown


def test_an_edited_rephrase_instruction_is_sent_without_our_examples():
    messages = ChatClient._body(REPHRASE_PROMPT + " Use British spelling.", "text", "m", False)["messages"]
    assert [m["role"] for m in messages] == ["system", "user"]
    assert "Use British spelling." in messages[1]["content"]


def test_temperature_is_dropped_once_for_a_model_that_refuses_it():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(400, json={"error": "unsupported"}) if "temperature" in seen[-1] else _reply("Done")

    client = ChatClient(httpx.MockTransport(handler))
    assert client.generate(P, "", "Refine", "text") == "Done"
    assert client.generate(P, "", "Refine", "text") == "Done"
    assert ["temperature" in body for body in seen] == [True, False, False]      # remembered, not asked again


def test_an_unrelated_bad_request_is_still_reported_and_not_remembered():
    seen = []
    client = ChatClient(httpx.MockTransport(lambda r: seen.append(json.loads(r.content)) or httpx.Response(400)))
    for _ in range(2):
        with pytest.raises(ProviderError) as caught:
            client.generate(P, "", "Refine", "text")
        assert caught.value.code == "http_error"
    assert ["temperature" in body for body in seen] == [True, False, True, False]


@pytest.mark.parametrize("reply, expected", [
    ("<source_xkknskasd>\nHello there.\n</source_xkknskasd>", "Hello there."),
    ("Hello there.\n</source_text_ab12", "Hello there."),
    ("One\n<source_text_1>\nTwo", "One\nTwo"),
    ("Use <source src='a.mp4'> and a < b", "Use <source src='a.mp4'> and a < b"),
    ("Ends with <", "Ends with <"),
])
def test_echoed_boundaries_are_removed_however_the_reply_is_split(reply, expected):
    for size in range(1, len(reply) + 1):
        clean = _BoundaryFilter("plain text")
        shown = [clean.feed(reply[i:i + size]) for i in range(0, len(reply), size)]
        assert not any("source_" in piece for piece in shown)
        assert ("".join(shown) + clean.flush()).strip() == expected
    client = ChatClient(httpx.MockTransport(lambda _: _reply(reply)))
    assert client.generate(P, "", "Refine", "plain text") == expected


def test_a_boundary_lookalike_in_the_users_own_text_is_kept():
    client = ChatClient(httpx.MockTransport(lambda _: _reply("Rename <source_id> today.")))
    assert client.generate(P, "", "Refine", "rename <source_id> today") == "Rename <source_id> today."


@pytest.mark.parametrize("words, reason, limit, warned", [
    (50, "stop", 4096, False), (50, "length", 4096, True),      # the server says it ran out of room
    (6000, "stop", 4096, True), (6000, "stop", 16384, False),   # it dropped the beginning and did not say so
])
def test_a_text_too_long_for_the_model_is_noticed(words, reason, limit, warned):
    asked = []

    def server(request):
        asked.append(request.url.path)
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "m", "context_length": limit}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "Done."}, "finish_reason": reason}]})

    seen = []
    client = ChatClient(transport=httpx.MockTransport(server))
    profile = Provider("a", "Local", "http://localhost:11434/v1", "m", False)
    assert client.generate(profile, "", "Fix it.", "word " * words, on_cut=lambda: seen.append(1)) == "Done."
    assert bool(seen) == warned and ("/api/ps" in asked) == (words > 50)    # a short text costs no extra request
