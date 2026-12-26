"""Every page must be readable: nothing cut, overlapping or scrolling sideways, in any look or window size."""
import pytest

from test_ui_offscreen import dashboard, flush_ui, qt_app  # noqa: F401
from ui_audit import layout_faults

LONG = "Pneumonoultramicroscopic"
SAMPLES = (
    ("Rephrase", "Inbox - Sample - Outlook", "I raised the ticket yesterday, but there is still no response from them.", "replaced"),
    ("Summarize", "Weekly plan | Team | Microsoft Teams", "In short: the sync failed at three branches and is needed by 28 Dec. " * 4, "copied"),
    ("A very long action name the user typed in one go", "A long window title that goes on and on " * 4 + "- Word", LONG * 8, "rejected"),
    ("Code / Tech", "main.py - Visual Studio Code", "Run `npm ci`.\n\nThen retry.", "failed"),
)


@pytest.fixture
def filled(dashboard, qt_app):
    from flowwriter.domain import Action
    from flowwriter.theme import DEFAULTS, theme
    for i in range(24):
        name, app, text, status = SAMPLES[i % 4]
        dashboard.store.log_action(name, source_app=app, provider_name="A long provider name for testing",
                                   model="organisation/a-very-long-model-name-26b-instruct:latest", instruction="Do it. " * 30,
                                   input_text="before " + text, output_text=text, status=status)
    dashboard.store.save_action(Action("long", SAMPLES[2][0], "Do it.", 1, 6))
    yield dashboard
    theme.choice.update(DEFAULTS)
    theme.apply()


def every_page(window, app):
    from PySide6.QtTest import QTest
    faults = []
    for index, name in enumerate(window.page_names):
        window.navigate(index)
        flush_ui(app)
        if name == "Insights":
            QTest.qWait(80)
            for tab in range(window.insights_panel.tabs.count()):
                window.insights_panel.tabs.setCurrentIndex(tab)
                QTest.qWait(40)                       # nested cards settle over a few passes
                flush_ui(app)
                faults += [f"{name} tab {tab}: {fault}" for fault in layout_faults(window)]
            window.insights_panel.tabs.setCurrentIndex(0)
            flush_ui(app)
        faults += [f"{name}: {fault}" for fault in layout_faults(window)]
    return faults


@pytest.mark.parametrize("font", ["inter", "geist", "segoe"])
@pytest.mark.parametrize("size", [(920, 620), (1180, 780), (1900, 1000)])
def test_no_page_cuts_or_overlaps_anything(filled, qt_app, font, size):
    from flowwriter.theme import theme
    theme.set(filled.store, "font", font)
    theme.set(filled.store, "mode", "dark" if font == "geist" else "light")
    theme.set(filled.store, "icons", "quiet" if font == "segoe" else "colour")
    filled.resize(*size)
    faults = every_page(filled, qt_app)
    assert not faults, "\n".join(dict.fromkeys(faults))


def test_empty_app_and_warnings_fit_the_smallest_window(dashboard, qt_app):
    dashboard.resize(920, 620)
    dashboard.show_shortcut_status("Ctrl+Alt+Space is already used by another app. Choose another shortcut.", ok=False)
    dashboard.scratch_slow()
    dashboard.set_keep_alive_status(dashboard._profile_id, "Background check failed. Model request timed out. The server may still be loading.")
    dashboard.provider_keep_alive.setChecked(True)
    faults = every_page(dashboard, qt_app)
    assert not faults, "\n".join(dict.fromkeys(faults))
    assert dashboard.shortcut_hint.isVisible()


@pytest.mark.parametrize("width", [920, 1180])
def test_the_action_list_shows_every_row_whole(filled, qt_app, width):
    filled.resize(width, 720)
    filled.navigate(3)
    flush_ui(qt_app)
    area = filled.action_list
    assert area.count() == 16 and area.verticalScrollBar().maximum() == 0        # 14 actions and two headings
    assert area.viewport().height() >= area.visualItemRect(area.item(area.count() - 1)).bottom()


def test_every_history_entry_fits(filled, qt_app):
    filled.resize(920, 620)
    filled.navigate(1)
    assert layout_faults(filled) == []
    for record in filled.store.recent()[:4]:
        filled.open_in_history(record)
        flush_ui(qt_app)
        flush_ui(qt_app)
        assert filled.history_detail.isVisible()
        assert layout_faults(filled) == []


def test_the_checker_really_finds_faults(dashboard, qt_app):
    """A checker that never complains would prove nothing."""
    from flowwriter.dashboard_widgets import button, label
    from PySide6.QtWidgets import QWidget
    box = QWidget(dashboard)
    box.setGeometry(300, 200, 200, 120)
    text = label("This sentence is much too long for the space", "h2")
    text.setParent(box)
    text.setGeometry(0, 0, 90, 20)
    press = button("A long button name", icon_name="copy")
    press.setParent(box)
    press.setGeometry(0, 10, 60, 34)
    outside = label("x")
    outside.setParent(box)
    outside.setGeometry(190, 100, 40, 40)
    wrapped = label("several words that need more than a single line of height", "", True)
    wrapped.setParent(box)
    wrapped.setGeometry(0, 60, 100, 18)
    box.show()
    found = " | ".join(layout_faults(box))
    for expected in ("text cut: ", "button text cut", "outside its box", "text cut at the bottom", "overlap"):
        assert expected in found, (expected, found)
