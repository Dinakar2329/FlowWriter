"""The command window: finding actions, reading results and summaries, and nothing cut in any state."""
import pytest

from test_overlays import look  # noqa: F401
from test_ui_offscreen import flush_ui, qt_app  # noqa: F401
from ui_audit import layout_faults

SOURCE = "i have raised the ticket yesterday but still no response from them."
RESULT = "I raised the ticket yesterday, but there is still no response from them."
SUMMARY = """In short: The sync failed at 3 of 11 branches and is needed by 28 Dec.

Key points:
- Pune, Kochi and Surat are affected.
- Finance closes the month on 30 Dec.

Needed:
- Arun to confirm who cleans up the duplicates."""
LONG_NAME = "A very long custom action name that somebody typed without thinking about space at all"


def selected(text=SOURCE):
    from flowwriter.domain import SelectionContext
    return SelectionContext(text=text, target_id=1, app_name="Invoice sync failures and a long subject line " * 2 + "- Outlook", captured_at=0)


def actions():
    from flowwriter.domain import PRESETS, Action
    return [Action(str(i), name, prompt, 0, i) for i, (name, prompt) in enumerate(PRESETS)] + [Action("x", LONG_NAME, "Do it.", 1, 30)]


@pytest.fixture
def window(qt_app, look):
    from flowwriter.command import CommandWindow
    window = CommandWindow()
    window.set_context(selected(), actions(), "qwen2.5vl:latest")
    yield window
    window.hide()
    window.deleteLater()
    flush_ui(qt_app)


def names(window):
    return [row.name for row in window._rows if row.run]


def test_rephrase_comes_first_and_enter_runs_it(window):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QSignalSpy, QTest
    chosen = QSignalSpy(window.action_chosen)
    window.show_list()
    assert names(window)[0] == "Rephrase" and window.run_btn.text() == "Rephrase"
    QTest.keyClick(window.search, Qt.Key_Return)
    assert chosen.at(0)[0] == "Rephrase"
    QTest.keyClick(window.search, Qt.Key_Down)
    QTest.keyClick(window.search, Qt.Key_Return)
    assert chosen.at(1)[0] == names(window)[1]


def test_arrow_keys_step_over_headings_and_stop_at_the_ends(window):
    window.show_list()
    seen = [window.list.currentRow()]
    for _ in range(40):
        window._move(1)
        seen.append(window.list.currentRow())
    assert all(window._rows[i].run for i in seen) and len(set(seen)) == len(names(window))
    for _ in range(40):
        window._move(-1)
    assert window.list.currentRow() == seen[0]


def test_typing_finds_actions_and_pages_and_offers_your_own_instruction(window):
    from PySide6.QtTest import QSignalSpy
    chosen, pages = QSignalSpy(window.action_chosen), QSignalSpy(window.page_requested)
    window.show_list()
    window.search.setText("GRAM")
    assert names(window) == ["Fix Grammar", "GRAM", "GRAM"]     # run it as an instruction, or ask it in chat
    window.search.setText("make it polite for the vendor")
    window._run_current()
    assert chosen.at(0) == ["Custom", "make it polite for the vendor"]
    window.search.setText("persona")
    window._run_current()
    assert pages.at(0) == [8] and not window.isVisible()


def test_every_place_opens_the_page_it_names(window):
    from flowwriter.command import PLACES
    from flowwriter.dashboard import MainWindow  # noqa: F401  (the page order lives there)
    order = ["Home", "History", "Scratchpad", "Actions", "Models", "Privacy", "Insights", "Shortcuts", "Personalization", "Chat"]
    same = {"Dashboard": "Home", "Edit actions": "Actions"}
    assert {name: order[page] for name, _a, _t, page, _f in PLACES} == {name: same.get(name, name) for name, *_ in PLACES}


def test_without_selected_text_only_pages_and_chat_are_offered(window):
    window.set_context(None, actions(), "model", "The clipboard is busy.")
    window.show_list()
    assert names(window) == ["Chat", "Scratchpad", "History", "Dashboard"] and window.picked_text.text() == "The clipboard is busy."
    window.search.setText("rephrase")
    assert names(window) == ["rephrase"]    # there is nothing to run it on, so it can only be asked in chat
    window._run_numbered(1)                 # nothing to run, and no error
    asked = []
    window.chat_requested.connect(asked.append)
    window._run_current()
    assert asked == ["rephrase"] and not window.isVisible()


@pytest.mark.parametrize("text, kinds", [
    (SUMMARY, ["lead", "heading", "need", "heading", "point", "point"]),
    ("**In short:** It failed.\n**Key points:**\n* One\n2. Two", ["lead", "heading", "point", "point"]),
    ("In short:\nIt failed.\nNeeded:\nReply today", ["lead", "heading", "need"]),
    ("In short: It failed.", ["lead"]),
    ("In short: It is shut.\n\nNeeded: None\n\nKey points:\n- Level 2 is open.", ["lead", "heading", "point"]),
    ("In short: Is it up?\n\nNeeded:\n- Reply.\n- None\n\nKey points: None", ["lead", "heading", "need"]),
])
def test_summary_layouts_are_understood(text, kinds):
    from flowwriter.command import parse_summary
    rows = parse_summary(text)
    assert [kind for kind, _ in rows] == kinds and not any("*" in line or line.startswith("- ") for _, line in rows)


@pytest.mark.parametrize("text", ["", "Paris", "The sync failed.\nIn short: it did.", "Key points:\n- One"])
def test_other_layouts_are_shown_as_written(window, text):
    from PySide6.QtCore import QPoint
    from flowwriter.command import parse_summary
    assert parse_summary(text) is None
    window.show_loading(QPoint(), "Summarize")
    window.show_result(text, SOURCE, 100)
    assert window.result_text() == text
    assert window.summary_view.rows == ([("point", text)] if text else [])


def test_a_summary_written_word_by_word_ends_the_same_as_one_shown_at_once(window, qt_app):
    from PySide6.QtCore import QPoint
    from flowwriter.command import parse_summary
    window.show_loading(QPoint(), "Summarize")
    for end in range(3, len(SUMMARY), 3):
        window.show_stream(SUMMARY[:end])
    window.show_result(SUMMARY, SOURCE, 900)
    flush_ui(qt_app)
    assert window.summary_view.toPlainText().split("\n") == [line for _kind, line in parse_summary(SUMMARY)]
    assert window.result_text() == SUMMARY


def test_changes_can_be_hidden_and_the_text_stays_plain(window):
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QSignalSpy
    approved = QSignalSpy(window.approved)
    window.show_loading(QPoint(), "Rephrase")
    window._replace()                                       # nothing to replace with yet
    window.show_result(RESULT, SOURCE, 1300)
    assert window.status_label.text() == "Ready in 1.3 s, 3 changes" and len(window.preview_box.extraSelections()) == 3
    window.show_changes.setChecked(False)
    assert window.preview_box.extraSelections() == []
    window._replace()
    assert approved.count() == 1 and approved.at(0) == [RESULT]
    window.show_replace_failed()
    window._replace()
    assert approved.count() == 1                            # disabled, so the shortcut does nothing


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_the_window_and_the_card_have_the_dashboard_background(window, look, qt_app, mode):
    from PySide6.QtCore import QPoint
    from flowwriter.overlay import PreviewPopupCard
    from flowwriter.theme import theme
    look(mode)
    window.show_list()
    card = PreviewPopupCard()
    card.show_loading(QPoint(300, 200), "Rephrase")
    flush_ui(qt_app)
    for widget in (window, card):
        spot = widget.card.geometry().bottomLeft() + QPoint(60 if widget is card else 200, -8)
        assert widget.grab().toImage().pixelColor(spot) == theme.color("win")
    card.hide()
    card.deleteLater()


@pytest.mark.parametrize("size", [(860, 560), (700, 400)])
@pytest.mark.parametrize("mode, font", [("dark", "inter"), ("light", "geist"), ("dark", "segoe")])
def test_no_state_cuts_anything(window, look, qt_app, size, mode, font):
    from PySide6.QtCore import QPoint, QSize
    look(mode, font)
    window.CARD, at, faults = QSize(*size), QPoint(), []
    states = (
        ("list", window.show_list), ("search", lambda: window.search.setText("pro")),
        ("own", lambda: window.search.setText("turn this into a polite two line message and keep the ticket number " * 2)),
        ("loading", lambda: window.show_loading(at, "Rephrase")), ("slow", window.show_slow),
        ("writing", lambda: window.show_stream(RESULT)), ("result", lambda: window.show_result(RESULT, SOURCE, 1300)),
        ("failed", window.show_replace_failed),
        ("retry", lambda: window.show_replace_failed("The original editor could not be focused. Open it and try again.", True)),
        ("summary", lambda: (window.show_loading(at, "Summarize"), window.show_result(SUMMARY, SOURCE, 900))),
        ("incomplete", lambda: window.show_result(SUMMARY, SOURCE, 900, True)),
        ("long summary", lambda: window.show_result(SUMMARY + "\n- " + "x" * 400 + "\n- Another request." * 20, SOURCE, 900)),
        ("error", lambda: window.show_error("The server refused the request. Check the model name on the Models page. " * 3)),
        ("long name", lambda: (window.show_loading(at, LONG_NAME), window.show_result(RESULT * 60, SOURCE, 99999))),
        ("no text", lambda: (window.set_context(None, actions(), "organisation/a-very-long-model-name-26b:latest"), window.show_list())),
    )
    for name, show in states:
        show()
        flush_ui(qt_app)
        faults += [f"{name}: {fault}" for fault in dict.fromkeys(layout_faults(window))]
        if name in ("slow", "result", "summary") and window.status_label.toolTip():
            faults.append(f"{name}: status shortened: {window.status_label.text()}")
        assert not window.grab().isNull()
    assert not faults, "\n".join(faults)


def test_a_summary_can_be_selected_across_its_lines_and_copied_as_plain_words(window, qt_app):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    window.show_loading(QPoint(), "Summarize")
    window.show_result(SUMMARY, SOURCE, 900)
    flush_ui(qt_app)
    view = window.summary_view
    lines = view.toPlainText().split("\n")
    start = view.cursorRect(QTextCursor(view.document().begin())).center()
    QTest.mousePress(view.viewport(), Qt.LeftButton, pos=start)
    end = view.cursorRect(QTextCursor(view.document().findBlockByNumber(2))).center()
    QTest.mouseMove(view.viewport(), end + QPoint(60, 0))
    QTest.mouseRelease(view.viewport(), Qt.LeftButton, pos=end + QPoint(60, 0))
    picked = view.textCursor().selection().toPlainText()
    assert picked.startswith("\n".join(lines[:2]) + "\n") and lines[2].startswith(picked.split("\n")[2]) and picked.split("\n")[2]
    copied = view.createMimeDataFromSelection()
    assert copied.text() == picked and copied.formats() == ["text/plain"]     # not our font and colours
    window.show_result(SUMMARY, SOURCE, 900)
    assert view.textCursor().selection().toPlainText() == picked              # the same text again keeps it
    assert view.isReadOnly() and window.result_text() == SUMMARY
