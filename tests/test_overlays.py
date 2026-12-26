"""The action wheel and the result card: readable on any screen, and nothing cut in any state."""
import math

import pytest

from test_ui_offscreen import flush_ui, qt_app  # noqa: F401
from ui_audit import layout_faults

NAMES = ["Summarize", "Rephrase", "Refine", "Prompt", "Professional", "Concise", "Explain", "Fix Grammar",
         "Bulletize", "Friendly", "Expand", "Executive", "Code / Tech", "Translate", "Reply", "Polite"]
BEFORE = "i have raised the ticket yesterday but still no response from them."
AFTER = "I raised the ticket yesterday, but there is still no response from them."


@pytest.fixture
def look(qt_app):
    """Sets a theme and font for one test and puts the defaults back afterwards."""
    from flowwriter.theme import DEFAULTS, theme

    def use(mode="dark", font="inter"):
        theme.choice.update(mode=mode, font=font)
        theme.apply()
    use()
    yield use
    theme.choice.update(DEFAULTS)
    theme.apply()


@pytest.fixture
def card(qt_app, look):
    from flowwriter.overlay import PreviewPopupCard
    card = PreviewPopupCard()
    yield card
    card.hide()
    card.deleteLater()
    flush_ui(qt_app)


def wheel_with(names):
    from flowwriter.radial import ActionSlice, RadialMenuWindow
    wheel = RadialMenuWindow()
    wheel._faces = {0: [ActionSlice(name, "") for name in names], 1: [ActionSlice("Back", "")]}
    return wheel


def picture(*colors):
    from PySide6.QtGui import QColor, QImage, QPainter
    image = QImage(340, 340, QImage.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    for i in range(17):
        painter.fillRect(i * 20, 0, 20, 340, QColor(colors[i % len(colors)]))
    painter.end()
    return image


@pytest.mark.parametrize("font", ["inter", "geist", "segoe"])
def test_usual_names_are_shown_in_full_with_up_to_eight_tools(look, font):
    look(font=font)
    for count in range(1, 9):
        wheel = wheel_with(NAMES[:count])
        assert [wheel.shown_label(i)[0] for i in range(count)] == NAMES[:count]


@pytest.mark.parametrize("count", [1, 2, 3, 6, 7, 8])
def test_a_long_name_stays_inside_its_slice(look, count):
    from PySide6.QtGui import QFontMetricsF
    from flowwriter.theme import theme
    wheel = wheel_with(["Make it polite for customers who are upset"] * count)
    for index in range(count):
        text, size = wheel.shown_label(index)
        box = wheel.label_rect(index)
        assert text.endswith("…") and size >= 10
        assert QFontMetricsF(theme.font(size, 600)).horizontalAdvance(text) <= box.width() + .5
        for x in (box.left(), box.right()):
            for y in (box.top() + 3, box.bottom() - 4):
                assert wheel.HOLE < math.hypot(x, y) < wheel.OUTER
                from PySide6.QtCore import QPointF
                assert wheel._index_at(QPointF(x + wheel.SIZE / 2, y + wheel.SIZE / 2)) == index


@pytest.mark.parametrize("count", [1, 2, 7, 8, 9, 12, 16, 24])
def test_the_wheel_paints_and_its_highlight_stays_on_the_glass(look, qt_app, count):
    from PySide6.QtCore import QPointF
    wheel = wheel_with((NAMES * 2)[:count])
    for index in range(count):
        wheel.hovered_index = index
        step = 360 / count
        box = wheel.wedge(QPointF(170, 170), wheel._start_offset(step) + index * step, step).boundingRect()
        reach = max(math.hypot(x - 170, y - 170) for x in (box.left(), box.right()) for y in (170,))
        assert reach <= wheel.OUTER and box.top() >= 170 - wheel.OUTER and box.bottom() <= 170 + wheel.OUTER
    assert not wheel.grab().isNull()
    assert all(wheel.shown_label(i)[0] == "" for i in range(count)) == (count > wheel.MAX_NAMED)


@pytest.mark.parametrize("colors", [("#ffffff",), ("#000000",), ("#808080",), ("#000000", "#ffffff"), ("#f6a95b", "#0b3b8c")])
def test_lettering_is_readable_on_any_screen(look, colors):
    wheel = wheel_with(NAMES[:7])
    wheel.set_backdrop(picture(*colors))
    assert wheel.contrast >= 4.5


def test_the_wheel_stays_open_in_a_screen_corner_and_keeps_no_picture_after_closing(look, qt_app, monkeypatch):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QCursor
    from flowwriter import radial
    wheel = wheel_with(NAMES[:7])
    corner = radial.screen_bounds(QPoint(0, 0)).topLeft()
    monkeypatch.setattr(radial.QCursor, "pos", staticmethod(lambda: corner))
    assert QCursor.pos() == corner
    wheel.pop_at_cursor()
    wheel._dismiss_if_cursor_far()
    assert wheel.isVisible() and wheel._body is not None
    wheel.hide()
    assert wheel._body is None


def test_the_wheel_opens_when_the_screen_cannot_be_read(look, qt_app, monkeypatch):
    from flowwriter import radial
    monkeypatch.setattr(radial, "grab_screen", lambda area: None)
    for mode in ("dark", "light"):
        look(mode)
        wheel = wheel_with(NAMES[:7])
        wheel.pop_at_cursor()
        assert wheel.isVisible() and wheel.contrast >= 4.5 and wheel.light_text == (mode == "dark")
        wheel.hide()


def test_changed_words_point_at_the_new_text():
    from flowwriter.overlay import changed_words
    places, count = changed_words(BEFORE, AFTER)
    assert [AFTER[a:b] for a, b in places] == ["I", "yesterday,", "there is"] and count == 3
    assert changed_words("Same text.", "Same   text.") == ([], 0)
    assert changed_words("one two three four", "one four") == ([], 1)            # words were only removed
    assert changed_words("one two three", "Something else entirely, all new.") is None
    assert changed_words("", "") == ([], 0)


def test_a_correction_shows_its_changes_but_replaces_with_plain_text(card):
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QSignalSpy
    card.show_loading(QPoint(300, 200), "Rephrase")
    card.show_result(AFTER, BEFORE, 1312)
    assert card.status_label.text() == "Ready in 1.3 s, 3 changes"
    assert [mark.cursor.selectedText() for mark in card.preview_box.extraSelections()] == ["I", "yesterday,", "there is"]
    approved = QSignalSpy(card.approved)
    card._on_primary()
    assert approved.at(0) == [AFTER]
    card.show_result(BEFORE, BEFORE, 900)
    assert card.status_label.text() == "Ready in 0.9 s, no changes needed" and not card.preview_box.extraSelections()
    card.show_loading(QPoint(300, 200), "Summarize")
    card.show_result(AFTER, BEFORE, 900)
    assert card.status_label.text() == "Ready in 0.9 s" and not card.preview_box.extraSelections()


def test_custom_instruction_runs_from_the_button(card):
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QSignalSpy
    ran = QSignalSpy(card.custom_submitted)
    card.show_custom_prompt_mode(QPoint(300, 200))
    card.primary_btn.click()
    assert ran.count() == 0                       # nothing typed yet
    card.prompt_input.setText("  Make it shorter ")
    card.primary_btn.click()
    assert ran.at(0) == ["Make it shorter"]


@pytest.mark.parametrize("mode", ["dark", "light"])
@pytest.mark.parametrize("font", ["inter", "geist", "segoe"])
def test_no_card_state_cuts_anything(card, look, qt_app, mode, font):
    from PySide6.QtCore import QPoint
    look(mode, font)
    at, long_name = QPoint(300, 200), "A very long action name the user typed in one go without thinking about space"
    states = (
        ("custom", lambda: card.show_custom_prompt_mode(at)),
        ("reply", lambda: card.show_reply(at, "Priya", ("When will it be fixed?", "Who will clean up the duplicate invoices?"))),
        ("reply, one long", lambda: card.show_reply(at, "", ("Could you please send " + "the numbers of every branch and " * 12 + "?",))),
        ("reply, many", lambda: card.show_reply(at, "A Very Long Sender Name", tuple(f"Can you check the report number {n} for me before Friday?" for n in range(9)))),
        ("reply, nothing asked", lambda: card.show_reply(at, "IT Desk", ())),
        ("draft", lambda: card.show_result("Hi Priya,\n\nIt is fixed.\n\nWho cleans up? [name]\n\nRegards,\n[Your name]", "", 1312, reply=True)),
        ("loading", lambda: card.show_loading(at, "Rephrase")),
        ("slow", card.show_slow),
        ("writing", lambda: card.show_stream(AFTER)),
        ("result", lambda: card.show_result(AFTER, BEFORE, 1312)),
        ("incomplete", lambda: card.show_result(AFTER, BEFORE, 1312, True)),
        ("failed, can retry", lambda: card.show_replace_failed("The original editor could not be focused. Open it and try again.", True)),
        ("failed", lambda: card.show_replace_failed()),
        ("long name", lambda: card.show_loading(at, long_name)),
        ("long result", lambda: card.show_result(AFTER * 40, "", 9000)),
        ("no spaces", lambda: card.show_result("https://example.com/" + "a" * 400, "", 9000)),
        ("short result", lambda: card.show_result("Yes.", "", 300)),
        ("error", lambda: card.show_error("The server refused the request. Check the model name on the Models page. " * 3)),
    )
    faults = []
    for name, show in states:
        show()
        flush_ui(qt_app)
        faults += [f"{name}: {fault}" for fault in layout_faults(card)]
        if card.height() > card.sizeHint().height() + 1:
            faults.append(f"{name}: the card is {card.height()} px tall but needs {card.sizeHint().height()}")
        if name in ("slow", "loading", "result", "failed", "draft", "reply, nothing asked") and card.status_label.toolTip():
            faults.append(f"{name}: status shortened: {card.status_label.text()}")
        if name == "long result":
            page, bar = card.preview_box, card.preview_box.verticalScrollBar()
            assert bar.maximum() > 0 and page.height() <= card.PREVIEW_MAX_H
        elif card.preview_box.isVisible() and card.preview_box.verticalScrollBar().maximum() > 0:
            faults.append(f"{name}: scrolls although it is short")
        assert not card.close_btn.hasFocus(), name
    assert not faults, "\n".join(faults)


def test_the_card_takes_the_keyboard_so_ctrl_enter_cannot_send_a_message_elsewhere(card):
    from PySide6.QtCore import QPoint
    asked = []
    card.activateWindow = lambda: asked.append(1)
    card.show_loading(QPoint(200, 200), "Rephrase")
    card.show_result("I raised the ticket.", "i raised ticket", 100)
    assert len(asked) == 1       # when it opens, not again for every update
