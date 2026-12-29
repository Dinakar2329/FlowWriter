import json
import httpx
import pytest
from flowwriter.domain import Provider, REPHRASE_PROMPT
from flowwriter.provider import ChatClient, RequestCancelled
from flowwriter.rephrase import pieces

P = Provider("t", "Test", "http://localhost:11434/v1", "any-model", False)


def _split(text):
    return [(p.gap, p.text, p.send) for p in pieces(text)]


def test_paragraphs_go_one_at_a_time_and_short_ones_join_their_neighbour():
    text = "Hi Lena,\n\nthe chairs are comming on monday and tom will sign\n\n\nthe lift is still brokn, omar called the vendor\n\nThanks\nMeera"
    assert _split(text) == [
        ("", "Hi Lena,\n\nthe chairs are comming on monday and tom will sign", True),
        ("\n\n", "the lift is still brokn, omar called the vendor\n\nThanks\nMeera", True)]


def test_labelled_lines_and_links_are_copied():
    text = "quick doubt on this order, pls see\n\nUSer query:2 blue chair\nPage title: Chair, Blue\nhttps://example.com/a\nwhich one should we take here"
    assert _split(text) == [
        ("", "quick doubt on this order, pls see", True), ("\n\n", "User query: 2 blue chair", False),
        ("\n", "Page title: Chair, Blue", False), ("\n", "https://example.com/a", False),
        ("\n", "which one should we take here", True)]


@pytest.mark.parametrize("line", ["Note: pls chek this today", "Update: server is runing now", "he said: file is not opning",
                                  "Order ID: 55", "Order: pls send 5 chairs", "Meeting at 3:30 is ok for me"])
def test_ordinary_sentences_with_a_colon_are_still_rewritten(line):
    assert [p.send for p in pieces(line)] == [line != "Order ID: 55"]


def test_a_long_text_does_not_become_dozens_of_requests():
    text = "\n\n".join(f"this is paragraph number {n} and it has a few more words" for n in range(40))
    found = pieces(text)
    assert 5 < len(found) < 10 and max(len(p.text.split()) for p in found) < 90
    assert "\n\n".join(p.text for p in found) == text


def _client(answers, seen):
    def handler(request):
        seen.append(json.loads(request.content)["messages"][-1]["content"].split("\n", 1)[1])
        return httpx.Response(200, json={"choices": [{"message": {"content": answers(seen[-1])}}]})
    return ChatClient(httpx.MockTransport(handler))


def test_rephrase_puts_the_pieces_back_in_order_and_shows_them_growing():
    seen, shown = [], []
    text = "the first part has quite a few words\n\nQuery: 2 blu chair\n\nthe second part has quite a few words"
    result = _client(str.upper, seen).generate(P, "", REPHRASE_PROMPT, text, shown.append)
    assert seen == ["the first part has quite a few words", "the second part has quite a few words"]
    assert result == "THE FIRST PART HAS QUITE A FEW WORDS\n\nQuery: 2 blu chair\n\nTHE SECOND PART HAS QUITE A FEW WORDS"
    assert shown[-1] == result and all(result.startswith(s) for s in shown)


def test_only_exact_lines_need_no_request():
    seen = []
    assert _client(str.upper, seen).generate(P, "", REPHRASE_PROMPT, "Query: 2 blue chair") == "Query: 2 blue chair"
    assert seen == []


def test_other_actions_still_send_the_whole_text():
    seen = []
    _client(str, seen).generate(P, "", "Make it formal", "one paragraph with several words here\n\nanother one with several words here")
    assert len(seen) == 1 and "another one" in seen[0]


def test_stopping_between_two_pieces_sends_nothing_more():
    import threading
    seen, stop = [], threading.Event()
    client = _client(lambda t: stop.set() or "Done", seen)
    with pytest.raises(RequestCancelled):
        client.generate(P, "", REPHRASE_PROMPT, "the first part has quite a few words\n\nthe second part has quite a few words", cancel=stop)
    assert len(seen) == 1
