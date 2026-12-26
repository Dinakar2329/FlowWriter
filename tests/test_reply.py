"""Guided replies: reading a message, building the draft, and the card that asks what to answer."""
from __future__ import annotations

import threading

import pytest

from flowwriter import reply
from flowwriter.domain import MAX_ACTIONS_PER_FACE, REPHRASE_PROMPT, REPLY_ACTION, Action
from flowwriter.provider import ProviderError
from flowwriter.storage import Store
from test_controller import fake_hotkeys, parts, statuses, wait_until  # noqa: F401

MAIL = ("Hi Arun,\n\nThe invoice sync has failed at 2 of our 11 branches since Tuesday.\n\n"
        "When will it be fixed, and who will clean up the duplicate invoices? Finance closes the month on 30 Dec.\n\nRegards,\nPriya Nair\nFinance Lead\n+91 98200 11111")


@pytest.mark.parametrize("text, sender, reader, formal, asks", (
    (MAIL, "Priya Nair", "Arun", True, ["When will it be fixed?", "Who will clean up the duplicate invoices?"]),
    ("Dear team,\nPlease confirm the billing address. We must order by 5 Jan.\nThanks, Farah", "Farah", "", True, ["Please confirm the billing address."]),
    ("bro any update on the payment page? client is asking again. can u join the call at 4", "", "", False,
     ["bro any update on the payment page?", "can u join the call at 4"]),
    ("Hi all,\nThe network will be down on Saturday. VPN is not affected.\nRegards,\nIT Desk", "IT Desk", "", True, []),
    ("Hello,\nFor the audit we need the list of users.\nAnita", "Anita", "", True, ["For the audit we need the list of users."]),   # no question: a need counts
    ("- Send the report by Monday\n- The server is up\n- Can you check the backup?", "", "", False, ["Send the report by Monday", "Can you check the backup?"]),
    ("Can you call me?\n\nFrom: Tom <tom@example.com>\nSent: Monday\nSubject: Old\n\nDid you pay the invoice?", "", "", False, ["Can you call me?"]),
    ("Hi Arun, can you check the printer? It is urgent.", "", "Arun", False, ["can you check the printer?"]),
    ("Hi Arun can you check the printer?", "", "Arun", False, ["can you check the printer?"]),
    ("hi can you check the printer?", "", "", False, ["can you check the printer?"]),
    ("Hi Can we meet at 4?", "", "", False, ["Can we meet at 4?"]),
    ("hi please call me", "", "", False, ["please call me"]),
    ("hi all, please update the sheet", "", "", False, ["please update the sheet"]),
    ("hey, the login page is down. pls check", "", "", False, ["pls check"]),
    ("Good morning Meera, is the lift working?\nThanks,\nTom", "Tom", "Meera", True, ["is the lift working?"]),
    ("Yes, that works.\nOn Mon, 22 Dec 2025 at 10:00, Tom wrote:\n> Did you pay?", "", "", False, []),
    ("From: Tom <tom@example.com>\nSent: Monday\n\nDid you pay the invoice?", "", "", False, ["Did you pay the invoice?"]),
    ("Hi Arun,\nPlease find attached the file with 40 cases for your reference.\nPlease feel free to reach out if any clarification is needed.\nRegards,\nLena", "Lena", "Arun", True, []),
    ("Please find attached the report and confirm the total. Let me know if you have any questions.", "", "", False, ["Please find attached the report and confirm the total."]),
    ("Please find out who has the key. Let me know if Monday works.", "", "", False, ["Please find out who has the key.", "Let me know if Monday works."]),
    ("Thanks for the quick call. Is it approved?", "", "", False, ["Is it approved?"]),
    ("", "", "", False, []),
))
def test_the_questions_of_a_message_are_found_in_its_own_words(text, sender, reader, formal, asks):
    found = reply.read(text)
    assert (found.sender, found.reader, found.formal, list(found.asks)) == (sender, reader, formal, asks)


def test_very_long_or_odd_text_is_read_quickly():
    import time
    started = time.monotonic()
    for text in ("word " * 20_000, "a" * 100_000, "Hi " * 30_000 + "?", "\n" * 50_000, "on " * 30_000, "and who " * 10_000 + "?", "- " * 30_000, "yes, and also " * 8_000,
                 " " * 100_000 + "x", "a" + " " * 100_000 + "b?", "\t \n" * 30_000):
        reply.read(text)
    assert time.monotonic() - started < 3


def test_without_a_note_every_question_becomes_a_gap():
    def never(*_args):
        raise AssertionError("no model is needed")
    assert reply.draft(reply.read(MAIL), "  ", never, lambda _m: "Thank you for telling me about the invoice sync.") == (
        "Hi Priya,\n\nThank you for telling me about the invoice sync.\n\nWhen will it be fixed? [date or time]\nWho will clean up the duplicate invoices? [name]\n\nRegards,\nArun")
    assert reply.draft(reply.read("ok"), "", never, never) == "[your answer]"
    file = reply.read("Hi Arun,\nPlease find the floor plan attached.\nRegards,\nLena")
    assert reply.draft(file, "", never, lambda _m: "Thank you for sharing the floor plan.") == "Hi Lena,\n\nThank you for sharing the floor plan. [your answer]\n\nRegards,\nArun"


@pytest.mark.parametrize("line, kept", (
    ("Thank you for sharing the 11 branches.", True), ('"Thank you for telling me about the Finance close."', True),
    ("Thank you for sharing the 12 branches.", False), ("Thank you for the note from Meera.", False), ("Thank you for asking. It is fixed.", False),
    ("Thank you for asking; we will fix it.", False), ("It is fixed.", False), ("", False)))
def test_the_line_of_thanks_may_not_say_more_than_the_message(line, kept):
    assert bool(reply.safe_thanks(line, MAIL)) == kept


@pytest.mark.parametrize("note, said, short", (
    ("got the file and get back after the review/ Keep it professional", "got the file and get back after the review", False),
    ("will send tomorrow, make it short", "will send tomorrow", True), ("will send tomorrow keep it brief please", "will send tomorrow", True),
    ("got it. keep it professional. will check", "got it. will check", False), ("in a formal and polite tone", "", False),
    ("send 12/01 file and/or the sheet", "send 12/01 file and/or the sheet", False), ("make the short list ready", "make the short list ready", False),
    ("say no politely", "say no politely", False)))
def test_how_to_write_is_not_part_of_what_to_say(note, said, short):
    assert reply.split_note(note) == (said, short)


@pytest.mark.parametrize("note, full", (
    ("I received the file and get back after the review", "I received the file and will get back to you after the review"),
    ("ok, will check", "ok, I will check"), ("received. need 2 days", "I received. I need 2 days"), ("cant join, on leave", "I cant join, I am on leave"),
    ("meera will check and update you", "meera will check and will update you"), ("not received the file", "I have not received the file"),
    ("will you come", "will you come"), ("get back to me by friday", "get back to me by friday"), ("cant you send it", "cant you send it"), ("call me when free", "call me when free")))
def test_a_note_without_i_gets_it_and_a_request_to_the_reader_stays_one(note, full):
    assert reply.with_subject(note) == full


def test_the_reply_thanks_first_and_leaves_out_how_to_write():
    seen = []
    text = "Hi Arun,\n\nPlease find attached the file with 40 cases.\nPlease feel free to reach out if any clarification is needed.\n\nRegards,\nLena K"
    draft = reply.draft(reply.read(text), "got the file and get back after the review/ Keep it professional", lambda words: seen.append(words) or "I have the file and will get back to you.",
                        lambda _m: "Thank you for sharing the file with 40 cases.")
    assert seen == ["I got the file and will get back to you after the review"]
    assert draft == "Hi Lena,\n\nThank you for sharing the file with 40 cases. I have the file and will get back to you.\n\nRegards,\nArun"


def write(text, note, corrected=None, answered=()):
    """The draft, with a model that says which questions are answered."""
    seen = []

    def ask_model(messages):
        seen.append(messages[-1]["content"])
        if seen[-1].startswith("Note:"):
            return corrected
        return "Yes." if any(word in seen[-1] for word in answered) else "no"
    return reply.draft(reply.read(text), note, lambda words: corrected or words, ask_model), seen


def test_an_answered_question_leaves_the_draft_and_an_open_one_stays():
    text, seen = write(MAIL, "it is fixed on 27 dec", "It will be fixed on 27 Dec.", ["fixed?"])
    assert text == "Hi Priya,\n\nIt will be fixed on 27 Dec.\n\nWho will clean up the duplicate invoices? [name]\n\nRegards,\nArun"
    assert not any("Finance closes" in message for message in seen[1:])     # it sees the message only for the line of thanks


def test_a_changed_number_is_refused_and_an_unclear_check_keeps_the_question():
    text, _seen = write(MAIL, "surat by 27 dec sure", "Surat by 28 Dec, sure.")
    assert "Surat by 27 dec sure" in text and "28" not in text
    assert text.count("[") == 2
    assert "We need two rooms." in write(MAIL, "need 2 rooms please", "We need two rooms.")[0]


def test_yes_answers_the_first_question_only():
    message = "Do you want to renew? Please confirm the address."
    assert write(message, "yes", "Yes.")[0] == "Yes.\n\nPlease confirm the address. [your answer]"
    assert write(message, "no we will not renew", "No, we will not renew.")[0] == "No, we will not renew.\n\nPlease confirm the address. [your answer]"
    assert write("Who has the key? Is it open?", "no idea sorry about that", "No, sorry.")[0].count("[") == 2     # "no" does not say who


@pytest.mark.parametrize("note, answered, left", (
    ("Meera", ["Who will"], "When will it be fixed? [date or time]"),
    ("by friday", ["When will"], "Who will clean up the duplicate invoices? [name]"),
    ("thanks", [], "When will it be fixed? [date or time]\nWho will clean up the duplicate invoices? [name]"),
    ("yes", ["When", "Who"], "When will it be fixed? [date or time]\nWho will clean up the duplicate invoices? [name]"),
))
def test_a_short_note_removes_only_the_question_it_answers(note, answered, left):
    assert write(MAIL, note, note.capitalize() + ".", answered)[0] == f"Hi Priya,\n\n{note.capitalize()}.\n\n{left}\n\nRegards,\nArun"


def test_a_note_that_says_how_to_answer_is_not_copied_into_the_draft():
    text, seen = write("Can you come at 9?", "say politely i am on leave", "I'm sorry, but I am on leave.", ["9"])
    assert text == "I'm sorry, but I am on leave." and seen[0] == "Note: say politely i am on leave"


# -- the action ----------------------------------------------------------------------
def test_the_reply_action_is_added_once_and_stays_deleted(tmp_path):
    path = tmp_path / "a.sqlite"
    store = Store(path, None)
    assert [(a.name, a.face, a.position) for a in store.actions() if a.id == "built-in-reply"] == [("Reply", 0, 6)]
    store.delete_action("built-in-reply")
    store.close()
    store = Store(path, None)
    assert not any(a.name == "Reply" for a in store.actions())
    store.close()


@pytest.mark.parametrize("front, back, own, face", ((8, 6, False, 1), (8, 8, False, None), (6, 6, True, None)))
def test_the_reply_action_respects_a_full_wheel_and_an_own_reply(tmp_path, front, back, own, face):
    path = tmp_path / "b.sqlite"
    store = Store(path, None)
    store.delete_action("built-in-reply")
    for side, wanted in ((0, front), (1, back)):
        for n in range(sum(a.face == side for a in store.actions()), wanted):
            store.save_action(Action(f"x{side}{n}", f"Mine {n}", "Do it.", side, n))
    if own:
        store.save_action(Action("own", "reply", "My own reply", 1, 9))
    with store.conn:
        store.conn.execute("DELETE FROM preferences WHERE name='reply_added'")
    store.close()
    store = Store(path, None)
    assert [a.face for a in store.actions() if a.id == "built-in-reply"] == ([] if face is None else [face])
    assert all(sum(a.face == side for a in store.actions()) <= MAX_ACTIONS_PER_FACE for side in (0, 1))
    if front == back == 8:                  # there is room later: it comes then
        store.delete_action("x07")
        store.close()
        store = Store(path, None)
        assert any(a.id == "built-in-reply" for a in store.actions())
    store.close()


# -- the card and the whole way through ----------------------------------------------
@pytest.fixture
def replying(parts):
    from flowwriter.domain import SelectionContext
    controller, client, selection, store = parts
    controller.context = SelectionContext(MAIL, "1", "Sync - Outlook", 0)
    client.script = lambda on_delta, on_thinking, cancel: "It will be fixed on 27 Dec."
    client.asked = []

    def chat(profile, key, messages, on_delta=None, cancel=None, on_thinking=None, vary=False, on_cut=None):
        client.asked.append(messages[-1]["content"])
        return "yes" if "fixed?" in messages[-1]["content"] else "no"
    client.chat = chat
    controller._run_from_selection(*REPLY_ACTION)
    return controller, client, selection, store


def test_reply_shows_what_is_asked_then_drafts_and_copies(replying):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    controller, client, selection, store = replying
    card = controller.card
    assert card.status_label.text() == "Priya Nair asks" and client.calls == [] and store.recent() == []
    assert card.asks_label.text() == "1.  When will it be fixed?\n2.  Who will clean up the duplicate invoices?"
    card.prompt_input.setText("it is fixed on 27 dec")
    QTest.keyClick(card.prompt_input, Qt.Key_Return)
    wait_until(lambda: card._state == "result")
    assert client.calls[0]["instruction"] == REPHRASE_PROMPT and client.calls[0]["text"] == "it is fixed on 27 dec"
    assert card.result_text().startswith("Hi Priya,\n\nIt will be fixed on 27 Dec.") and "[name]" in card.result_text()
    assert "1 gap to fill in" in card.status_label.text() and len(card.preview_box.extraSelections()) == 1
    assert card.primary_btn.text() == "Copy" and not card.copy_btn.isVisible() and card.note_btn.isVisible()
    card.preview_box.setPlainText(card.result_text().replace("[name]", "Meera"))
    assert "gap" not in card.status_label.text() and not card.preview_box.extraSelections()
    card._on_primary()                                          # what Ctrl+Enter does
    assert "Meera" in QApplication.clipboard().text() and selection.replaced == []
    row = store.recent()[0]
    assert (row["action"], row["status"], row["instruction"]) == ("Reply", "copied", "Your answer: it is fixed on 27 dec")
    assert row["input_text"] == MAIL and "Meera" in row["output_text"]


def test_an_empty_note_gives_a_draft_with_gaps(replying):
    controller, client, _selection, store = replying
    controller.card.primary_btn.click()
    wait_until(lambda: controller.card._state == "result")
    assert controller.card.result_text().count("[") == 2 and client.calls == [] and len(client.asked) == 1     # only the thanks
    assert "2 gaps to fill in" in controller.card.status_label.text() and store.recent()[0]["instruction"] == "Your answer: none given"


def test_the_note_can_be_changed_and_try_again_keeps_it(replying):
    controller, client, _selection, store = replying
    card = controller.card
    card.prompt_input.setText("it is fixed on 27 dec")
    card.primary_btn.click()
    wait_until(lambda: card._state == "result")
    card.again_btn.click()
    wait_until(lambda: len(client.calls) == 2 and card._state == "result")
    assert client.vary and client.calls[1]["text"] == "it is fixed on 27 dec"
    card.note_btn.click()
    assert card._state == "reply" and card.prompt_input.text() == "it is fixed on 27 dec"
    assert statuses(store) == ["rejected", "rejected"]
    card.close_btn.click()
    assert not card.isVisible() and len(store.recent()) == 2


def test_a_failed_draft_can_be_tried_again(replying):
    controller, client, _selection, _store = replying
    card, good = controller.card, client.script

    def fail(*_args):
        raise ProviderError("The server is not reachable.", "x")
    client.script = fail
    card.prompt_input.setText("it is fixed on 27 dec")
    card.primary_btn.click()
    wait_until(lambda: card._state == "error")
    client.script = good
    card.primary_btn.click()
    wait_until(lambda: card._state == "result")
    assert "27 Dec" in card.result_text()


def test_the_full_view_of_a_reply_can_only_copy(replying):
    from PySide6.QtWidgets import QApplication
    controller, _client, selection, store = replying
    controller.card.primary_btn.click()
    wait_until(lambda: controller.card._state == "result")
    controller.card.full_btn.click()
    window = controller.command
    assert window.isVisible() and window.primary_btn.text() == "Copy" and not window.copy_btn.isVisible()
    assert window.original_box.heading.text() == "Message" and "2 gaps" in window.status_label.text()
    window.again_btn.click()
    wait_until(lambda: window._state == "result")
    assert window.primary_btn.text() == "Copy"
    window._replace()                                           # what Ctrl+Enter does
    assert selection.replaced == [] and QApplication.clipboard().text().startswith("Hi Priya,") and store.recent()[0]["status"] == "copied"
    controller._attempt_replace("text")                         # not even if it is asked for
    assert selection.replaced == []
    controller.card.hide()
    controller._run_from_selection("Polish", "Make it better.")  # the next action can replace again
    wait_until(lambda: controller.card._state == "result")
    assert controller.card.primary_btn.text() == "Replace" and controller.card.copy_btn.isVisible() and not controller.card.note_btn.isVisible()


def test_a_reply_goes_on_in_chat_with_the_message_and_the_note(replying):
    controller, _client, _selection, _store = replying
    card = controller.card
    card.prompt_input.setText("it is fixed on 27 dec")
    card.primary_btn.click()
    wait_until(lambda: card._state == "result")
    card.chat_btn.click()
    chat = controller.dashboard.chat.session.chat
    assert [m.role for m in chat.messages] == ["source", "user", "assistant"] and chat.style == "email"
    assert chat.messages[1].text == "Help me reply. it is fixed on 27 dec"


def test_a_reply_from_history_opens_in_chat_and_not_as_an_instruction(replying):
    controller, _client, _selection, store = replying
    controller.card.primary_btn.click()
    wait_until(lambda: controller.card._state == "result")
    dashboard = controller.dashboard
    dashboard.open_in_history(store.recent()[0])
    assert dashboard.history_detail.reuse.text() == "Open in Chat"
    dashboard.history_detail.reuse.click()
    assert dashboard.pages.currentIndex() == 9 and dashboard.scratch_instruction.text() == ""
    assert [(m.role, m.text) for m in dashboard.chat.session.chat.messages] == [("source", MAIL)]


def test_a_summary_offers_a_reply(replying):
    from flowwriter.domain import SUMMARIZE_PROMPT
    controller, client, _selection, store = replying
    client.script = lambda *a: "In short: It failed.\n\nNeeded:\n- Say when."
    controller._run_from_selection("Summarize", SUMMARIZE_PROMPT)
    window = controller.command
    wait_until(lambda: window._state == "result")
    window.reply_btn.click()
    assert not window.isVisible() and controller.card._state == "reply"
    controller.card.close_btn.click()
    assert statuses(store) == ["generated"]                     # closing the card says nothing about the summary


def test_closing_the_custom_card_leaves_the_result_before_it_alone(parts):
    controller, _client, _selection, store = parts
    controller._run_from_selection("Polish", "Make it better.")
    wait_until(lambda: controller.card._state == "result")
    controller.card._on_copy()
    controller._open_custom()
    controller.card.close_btn.click()
    assert statuses(store) == ["copied"]


def test_an_own_reply_instruction_runs_like_any_other_action(replying):
    controller, client, _selection, _store = replying
    controller._run_from_selection("Reply", "Answer in one line.")
    wait_until(lambda: controller.card._state == "result")
    assert client.calls[0]["instruction"] == "Answer in one line." and controller.card.primary_btn.text() == "Replace"


def test_the_scratchpad_does_not_offer_the_guided_reply(parts):
    dashboard = parts[0].dashboard
    names = lambda: [dashboard.scratch_action.itemText(i) for i in range(dashboard.scratch_action.count())]
    dashboard.navigate(3)
    assert "Reply" not in names() and "Rephrase" in names()
    dashboard.action_list.select("built-in-reply")
    assert not dashboard.action_note.isHidden()
    dashboard.action_list.select("built-in-1")
    assert dashboard.action_note.isHidden()


def test_cancelling_a_draft_shows_nothing_later(replying):
    controller, client, _selection, store = replying
    go = threading.Event()
    client.script = lambda on_delta, on_thinking, cancel: go.wait(3) and "Late."
    controller.card.prompt_input.setText("some words here")
    controller.card.primary_btn.click()
    controller.card.cancel_btn.click()
    go.set()
    wait_until(lambda: not any(t.is_alive() for t in controller.threads))
    assert controller.card._state != "result" and statuses(store) == ["cancelled"] and not controller.card.isVisible()
