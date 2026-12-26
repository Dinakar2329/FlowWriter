"""History pages and search, speed, shared wording, providers form, shortcuts page, streaming card."""
import pytest

# Reuse the disposable-window fixtures from the main UI test module.
from test_ui_offscreen import add_history, dashboard, flush_ui, qt_app, wait_until  # noqa: F401


def fill_history(window, count):
    for i in range(count):
        window.store.log_action(
            "Polish" if i % 2 else "Summarize", source_app=f"App {i}", input_text=f"input {i}",
            output_text="rare-needle here" if i == 7 else f"output {i}", instruction="Do it.",
            status="replaced" if i % 4 == 0 else "generated",
        )


def history_rows_text(window):
    from PySide6.QtCore import Qt
    rows = [window.history_list.item(i).data(Qt.UserRole) for i in range(window.history_list.count())]
    return [row.name for row in rows if not row.heading]


def test_history_pages_cover_every_entry_without_gaps(dashboard, qt_app):
    fill_history(dashboard, 25)
    dashboard.navigate(1)
    flush_ui(qt_app)
    assert dashboard.history_count.text() == "25 saved items, page 1 of 2"
    assert dashboard.history_older.isEnabled() and not dashboard.history_newer.isEnabled()
    seen = history_rows_text(dashboard)
    dashboard.history_older.click()
    seen += history_rows_text(dashboard)
    assert len(seen) == 25 and len(set(seen)) == 25          # the old screen drew 120 of "800"
    assert dashboard.history_count.text() == "25 saved items, page 2 of 2"
    assert dashboard.history_newer.isEnabled() and not dashboard.history_older.isEnabled()


def test_history_search_covers_old_entries_and_pages_the_matches(dashboard, qt_app):
    fill_history(dashboard, 25)
    dashboard.navigate(1)
    dashboard.history_search.setText("rare-needle")
    wait_until(lambda: dashboard.history_count.text() == "1 matching item")
    assert history_rows_text(dashboard) == ["rare-needle here"]
    assert not dashboard.history_older.isVisible()
    dashboard.history_search.setText("output")
    wait_until(lambda: dashboard.history_count.text() == "24 matching items, page 1 of 2")
    dashboard.go_to_history_page(1)
    flush_ui(qt_app)
    assert len(history_rows_text(dashboard)) == 4
    dashboard.history_filter.setCurrentIndex(dashboard.history_filter.findData("replaced"))
    wait_until(lambda: dashboard.history_count.text() == "7 matching items")   # entries 0, 4, 8 ... 24
    assert dashboard._history_page == 0                       # a new filter starts again from page 1


def test_page_is_clamped_after_deleting_the_last_entry_on_it(dashboard, qt_app, monkeypatch):
    from flowwriter.dialogs import MessageBox
    fill_history(dashboard, 21)
    dashboard.navigate(1)
    dashboard.go_to_history_page(1)
    flush_ui(qt_app)
    assert len(history_rows_text(dashboard)) == 1
    monkeypatch.setattr(MessageBox, "question", classmethod(lambda cls, *a, **k: MessageBox.Yes))
    dashboard.delete_history_row(dashboard.store.history_page(limit=1, offset=20)[0])
    flush_ui(qt_app)
    assert dashboard._history_page == 0 and len(history_rows_text(dashboard)) == 20   # clamped, not blank


def test_status_names_are_the_same_everywhere(dashboard, qt_app):
    from PySide6.QtWidgets import QLabel
    from flowwriter.labels import STATUS_LABELS
    labels = [dashboard.history_filter.itemText(i) for i in range(dashboard.history_filter.count())]
    assert labels == ["All statuses"] + list(STATUS_LABELS.values())
    texts = [item.text() for item in dashboard.home_rail.findChildren(QLabel)]
    assert "Replaced in source" in texts and "Discarded" in texts and "Applied to source" not in texts
    dashboard.store.log_action("Polish", input_text="a", output_text="b", status="rejected")
    dashboard.navigate(1)
    flush_ui(qt_app)
    dashboard.open_in_history(dashboard.store.recent()[0])
    assert dashboard.history_detail.facts["Status"].text() == "Discarded"


def test_navigation_names_match_page_headings(dashboard, qt_app):
    from PySide6.QtWidgets import QLabel
    for index, name in enumerate(dashboard.page_names):
        if name in ("Home", "History", "Chat"):
            continue                                            # Home greets; History and Chat use the room for their list
        dashboard.navigate(index)
        headings = [item.text() for item in dashboard.pages.currentWidget().widget().findChildren(QLabel)
                    if item.objectName() == "h1"]
        assert headings[0] == name, (name, headings)


def test_overview_refresh_does_not_decrypt_the_whole_history(dashboard, qt_app, monkeypatch):
    fill_history(dashboard, 80)
    decrypted = []
    real = dashboard.store._decrypt
    monkeypatch.setattr(dashboard.store, "_decrypt", lambda data: decrypted.append(1) or real(data))
    dashboard.refresh()
    flush_ui(qt_app)
    assert len(decrypted) <= 40                                # one page of 10; was ~1,300 on every refresh
    assert sum(dashboard.activity_chart.series) == 80


def test_scratchpad_run_refreshes_the_dashboard_once(dashboard, monkeypatch):
    calls = []
    real = dashboard.store.stats
    monkeypatch.setattr(dashboard.store, "stats", lambda: calls.append(1) or real())
    dashboard.scratch_complete("done")
    assert len(calls) == 1


def test_date_label_follows_the_calendar(dashboard):
    from datetime import datetime
    dashboard.home_date.setText("An old date")
    dashboard._tick()
    assert dashboard.home_date.text() == f"{datetime.now():%A} {datetime.now().day} {datetime.now():%B}"


def test_recent_rows_say_which_day(dashboard, qt_app):
    from PySide6.QtWidgets import QLabel
    from flowwriter.dashboard_widgets import RecentEntry
    add_history(dashboard)
    dashboard.refresh()
    flush_ui(qt_app)
    row = dashboard.findChildren(RecentEntry)[0]
    stamp = next(item.text() for item in row.findChildren(QLabel) if item.objectName() == "muted")
    assert stamp.startswith("Polish in A very long") and "Today" in stamp and ("AM" in stamp or "PM" in stamp)


def test_date_format_is_shared():
    from datetime import datetime, timedelta, timezone
    from flowwriter.labels import when
    now = datetime(2026, 11, 14, 15, 0).astimezone()

    def at(days, hour, minute):
        return (now - timedelta(days=days)).replace(hour=hour, minute=minute).astimezone(timezone.utc).isoformat()

    assert when(at(0, 12, 54), now) == "Today 12:54 PM"
    assert when(at(1, 9, 5), now) == "Yesterday 9:05 AM"
    assert when(at(5, 18, 30), now) == "Nov 9, 6:30 PM"
    assert "2025" in when(at(400, 8, 0), now)
    assert when("not a date", now) == "not a date"


def test_providers_page_keeps_unsaved_edits_and_asks_before_dropping_them(dashboard, qt_app, monkeypatch):
    from flowwriter.dialogs import MessageBox
    dashboard.navigate(4)
    dashboard.provider_model.setText("typed-model")
    dashboard.provider_model.textEdited.emit("typed-model")
    dashboard.navigate(0)
    dashboard.navigate(4)
    assert dashboard.provider_model.text() == "typed-model"       # coming back no longer wipes the form
    asked = []
    monkeypatch.setattr(MessageBox, "question", classmethod(lambda cls, *a, **k: asked.append(a[1]) or MessageBox.No))
    dashboard.new_profile()
    assert asked == ["Unsaved changes"] and dashboard.provider_model.text() == "typed-model"
    monkeypatch.setattr(MessageBox, "question", classmethod(lambda cls, *a, **k: MessageBox.Yes))
    dashboard.new_profile()
    assert dashboard.provider_model.text() == "" and not dashboard._provider_dirty


def test_saved_api_key_is_not_loaded_into_the_form_until_asked(dashboard, qt_app, monkeypatch):
    from flowwriter.dialogs import MessageBox
    profile = dashboard.store.profiles()[0]
    dashboard.vault.put("provider-" + profile.id, "sk-secret")
    dashboard.navigate(4)
    flush_ui(qt_app)
    assert dashboard.provider_key.text() == ""                    # nothing readable sits in the widget
    assert "saved" in dashboard.provider_key.placeholderText().lower()
    assert not dashboard.remove_key_button.isHidden()
    dashboard.provider_show_key.setChecked(True)
    assert dashboard.provider_key.text() == "sk-secret"
    dashboard.provider_show_key.setChecked(False)
    assert dashboard.provider_key.text() == ""
    dashboard.save_profile()                                      # an empty box keeps the saved key
    assert dashboard.vault.get("provider-" + profile.id) == "sk-secret"
    monkeypatch.setattr(MessageBox, "question", classmethod(lambda cls, *a, **k: MessageBox.Yes))
    dashboard.remove_saved_key()
    assert dashboard.vault.get("provider-" + profile.id) == ""


def test_provider_keep_alive_can_be_enabled_and_disabled_in_the_form(dashboard):
    dashboard.navigate(4)
    assert not dashboard.provider_keep_alive.isChecked()
    dashboard.new_profile()
    assert not dashboard.provider_keep_alive.isChecked()
    dashboard.provider_name.setText("Local test server")
    dashboard.provider_url.setText("http://localhost:11434/v1")
    dashboard.provider_model.setText("test-model")
    dashboard.provider_keep_alive.click()
    assert dashboard._provider_dirty
    dashboard.save_profile()
    assert dashboard.store.active_profile().keep_alive
    dashboard.navigate(0)
    dashboard.navigate(4)
    assert dashboard.provider_keep_alive.isChecked()
    dashboard.provider_keep_alive.click()
    dashboard.save_profile()
    assert not dashboard.store.active_profile().keep_alive


def test_default_wheel_shows_every_action_of_each_side(dashboard):
    from flowwriter.radial import RadialMenuWindow

    wheel = RadialMenuWindow()
    wheel.set_actions(dashboard.store.actions())
    assert [s.label for s in wheel.active_slices] == ["Summarize", "Rephrase", "Refine", "Prompt", "Professional", "Concise", "Reply"]
    wheel.is_back_face = True
    assert len(wheel.active_slices) == 6


def test_closing_the_window_hides_it_but_never_blocks_a_system_shutdown(dashboard, qt_app, monkeypatch):
    from PySide6.QtGui import QCloseEvent, QGuiApplication
    dashboard.close()
    assert not dashboard.isVisible()                              # tray behaviour is unchanged
    dashboard.show()
    monkeypatch.setattr(QGuiApplication, "isSavingSession", lambda self: True)
    event = QCloseEvent()
    event.ignore()
    dashboard.closeEvent(event)
    assert event.isAccepted()                                     # Windows can finish shutting down


def test_private_mode_is_a_switch_that_follows_the_setting(dashboard, qt_app):
    from PySide6.QtWidgets import QCheckBox
    switch = dashboard.private_button
    assert isinstance(switch, QCheckBox) and not switch.isChecked()
    switch.click()
    assert switch.isChecked() and dashboard.store.get_pref("private_mode") == "true"
    dashboard.toggle_private()
    assert not switch.isChecked() and dashboard.store.get_pref("private_mode") == "false"


def test_shortcuts_page_saves_validates_and_resets(dashboard, qt_app, monkeypatch):
    from PySide6.QtGui import QKeySequence
    from PySide6.QtTest import QSignalSpy
    from flowwriter import shortcuts
    from flowwriter.dialogs import MessageBox
    warned = []
    monkeypatch.setattr(MessageBox, "warning", classmethod(lambda cls, *a, **k: warned.append(a[2])))
    dashboard.navigate(7)
    flush_ui(qt_app)
    assert dashboard.drag_choice.currentData() == shortcuts.PRIMARY     # Ctrl on Windows/Linux, Cmd on a Mac
    assert dashboard.hotkey_edit.keySequence().toString(QKeySequence.PortableText) == "Ctrl+Alt+Space"
    changed = QSignalSpy(dashboard.shortcuts_changed)
    dashboard.hotkey_edit.setKeySequence(QKeySequence("Ctrl+C"))
    dashboard.save_shortcuts()
    assert changed.count() == 0 and warned and "two modifier" in warned[0]      # refused, nothing saved
    assert shortcuts.load(dashboard.store).hotkey == "Ctrl+Alt+Space"
    dashboard.drag_choice.setCurrentIndex(dashboard.drag_choice.findData("alt"))
    dashboard.hotkey_edit.clear()
    dashboard.save_shortcuts()
    saved = shortcuts.load(dashboard.store)
    assert changed.count() >= 1 and saved.drag == frozenset({"alt"}) and saved.hotkey == ""   # the drag change also saved by itself
    assert shortcuts.drag_label({"alt"}) in dashboard.shortcut_status.text()      # "Alt", or "Option" on a Mac
    dashboard.reset_shortcuts()
    assert shortcuts.load(dashboard.store) == shortcuts.Shortcuts()
    assert dashboard.hotkey_edit.keySequence().toString(QKeySequence.PortableText) == "Ctrl+Alt+Space"


def test_excluded_titles_default_lists_password_managers(dashboard, qt_app):
    dashboard.navigate(5)
    assert "KeePass" in dashboard.excluded_titles.text() and "1Password" in dashboard.excluded_titles.text()
    dashboard.store.set_pref("excluded_titles", "")
    dashboard.load_privacy()
    assert dashboard.excluded_titles.text() == ""                 # clearing the list is respected


def test_card_streams_text_and_only_allows_replace_when_finished(qt_app):
    from PySide6.QtCore import QPoint
    from flowwriter.overlay import PreviewPopupCard
    card = PreviewPopupCard()
    card.show_loading(QPoint(400, 200), "Polish")
    assert card.progress.isVisible() and not card.preview_box.isVisible()
    card.show_thinking()
    assert card.status_label.text().startswith("Thinking")
    card.show_stream("First words")
    assert card.status_label.text().startswith("Writing") and card.preview_box.toPlainText() == "First words"
    assert card.preview_box.isVisible() and card.progress.isVisible()
    assert not card.primary_btn.isVisible() and not card.copy_btn.isVisible() and card.cancel_btn.isVisible()
    card.show_stream("word " * 400)
    assert card.preview_box.height() <= card.PREVIEW_MAX_H
    card.show_result("Final")
    assert card.primary_btn.isVisible() and card.primary_btn.isEnabled() and not card.progress.isVisible()
    assert not card.preview_box.isReadOnly()
    card.show_stream("late chunk")                                # a stray late chunk must not undo the result
    assert card.preview_box.toPlainText() == "Final"
    card.hide()
    card.deleteLater()
    flush_ui(qt_app)


def test_switch_pictures_show_on_and_off_in_both_themes(dashboard):
    import re
    from PySide6.QtGui import QImage
    from flowwriter.styles import checkbox_rules, stylesheet
    from flowwriter.theme import DEFAULTS, theme
    try:
        for mode in ("light", "dark"):
            theme.set(dashboard.store, "mode", mode)
            rules = checkbox_rules()
            assert rules and rules in stylesheet()
            image = {state: QImage(re.search(state + r' \{ image: url\("([^"]+)"', rules).group(1))
                     for state in ("unchecked", ":checked")}
            assert all(picture.width() == 34 for picture in image.values())
            assert image[":checked"].pixelColor(25, 10).lightness() > 240     # the knob is on the right when on
            assert image["unchecked"].pixelColor(9, 10).lightness() > 240     # and on the left when off
            assert image[":checked"].pixelColor(8, 10).blue() > 200           # over a blue track
    finally:
        theme.choice.update(DEFAULTS)
        theme.apply()


def test_personalization_applies_at_once_and_is_remembered(dashboard, qt_app, tmp_path):
    from flowwriter.personalization import PersonalizationPanel
    from flowwriter.theme import DEFAULTS, theme
    panel = dashboard.findChild(PersonalizationPanel)
    try:
        dashboard.navigate(8)
        flush_ui(qt_app)
        light = dashboard.grab().toImage().pixelColor(700, 600).lightness()
        panel.choices["mode", "dark"].click()
        panel.choices["font", "geist"].click()
        panel.choices["icons", "quiet"].click()
        flush_ui(qt_app)
        assert light > 230 and dashboard.grab().toImage().pixelColor(700, 600).lightness() < 60
        assert dashboard.start_writing.font().families()[0] == "Geist"
        theme.choice.update(DEFAULTS)
        theme.load(dashboard.store)                                # a restart reads the saved choices
        assert theme.choice == {"mode": "dark", "font": "geist", "icons": "quiet"}
        assert [key for key, item in panel.choices.items() if item.isChecked()] == [
            ("mode", "dark"), ("font", "geist"), ("icons", "quiet")]
        dashboard.store.set_pref("ui_font", "comic")               # a damaged value falls back
        theme.load(dashboard.store)
        assert theme.choice["font"] == "inter"
    finally:
        theme.choice.update(DEFAULTS)
        theme.apply()


def test_text_is_readable_on_every_background_in_both_themes():
    from PySide6.QtGui import QColor
    from flowwriter.theme import COLORS

    def light(value):
        parts = [channel / 12.92 if channel <= .03928 else ((channel + .055) / 1.055) ** 2.4
                 for channel in (QColor(value).redF(), QColor(value).greenF(), QColor(value).blueF())]
        return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]

    def contrast(one, two):
        high, low = sorted((light(one), light(two)), reverse=True)
        return (high + .05) / (low + .05)

    for name, colors in COLORS.items():
        for text, back in (("ink", "win"), ("ink", "sel"), ("mut", "win"), ("mut", "nav"), ("mut", "pane"), ("mut", "key"),
                           ("on_btn", "btn"), ("ok", "ok_bg"), ("warn", "warn_bg"), ("bad", "bad_bg")):
            assert contrast(colors[text], colors[back]) >= 4.5, (name, text, back, round(contrast(colors[text], colors[back]), 2))


def test_writing_sources_lists_apps_and_opens_details_in_place(qt_app):
    from datetime import date
    from flowwriter.insights import InsightRecord, UsageSummary
    from flowwriter.sources_ui import SourcesCard, AppRow
    from PySide6.QtWidgets import QPushButton
    summary = UsageSummary(date.today())
    stamp = __import__("datetime").datetime.now().astimezone().isoformat()
    for i, title in enumerate(["Q3.xlsx - Excel", "Budget.xlsx - Excel", "Inbox - Alex - Outlook"]):
        summary.add(InsightRecord(i, stamp, "Polish", "copied", title, 6))
    card = SourcesCard()
    card.set_summary(summary)
    rows = card.list_page.findChildren(AppRow)
    assert [r.accessibleName().split(":")[0] for r in rows] == ["Excel", "Outlook"]
    rows[0].click()
    assert card.currentWidget() is card.detail_page
    texts = [w.text() for w in card.detail_page.findChildren(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel)]
    assert "Excel" in texts and "2" in texts and "Q3.xlsx" in texts and "Budget.xlsx" in texts
    back = next(b for b in card.detail_page.findChildren(QPushButton) if b.text() == "All apps")
    back.click()
    assert card.currentWidget() is card.list_page
    card.open_app(summary.apps["excel"])
    card.set_summary(summary)                       # a refresh keeps the open app open
    assert card.currentWidget() is card.detail_page


def test_icon_buttons_keep_an_even_gap_and_normal_size(qt_app):
    from flowwriter.dashboard_widgets import AppButton, button
    plain = button("Save", True)
    with_icon = button("Save", True, icon_name="check")
    from flowwriter.styles import stylesheet
    for item in (plain, with_icon):
        item.setStyleSheet(stylesheet())            # sizes are measured as in the app
    assert isinstance(with_icon, AppButton)
    assert with_icon.sizeHint().width() > plain.sizeHint().width() + with_icon.iconSize().width()   # room for the 8 px gap
    with_icon.resize(with_icon.sizeHint())
    assert not with_icon.grab().isNull()            # paints without error


def test_every_icon_draws_visible_pixels_and_actions_have_icons(qt_app):
    """QtSvg silently skips markup it does not understand, so check real pixels, not just names."""
    from PySide6.QtCore import QSize
    from flowwriter import icons
    from flowwriter.domain import PRESETS, PROMPT_ACTION
    for name in icons.NAMES:
        for weight in icons.WEIGHTS:
            image = icons.icon(name, "ink", weight).pixmap(QSize(24, 24)).toImage()
            painted = sum(1 for x in range(image.width()) for y in range(image.height()) if image.pixelColor(x, y).alpha() > 40)
            assert painted > 20, f"icon '{name}' {weight} draws almost nothing"
    for action_name, _prompt in [*PRESETS, PROMPT_ACTION]:
        assert icons.action_icon_name(action_name) in icons.NAMES and icons.action_icon_name(action_name) != "actions"
    assert icons.action_icon_name("My own action") == "actions"       # user-made actions fall back to the bolt


def test_switching_to_the_tested_instruction_keeps_the_users_own(dashboard, qt_app):
    from dataclasses import replace
    from flowwriter.domain import REPHRASE_PROMPT

    def stored():
        return next(a for a in dashboard.store.actions() if a.id == "built-in-1").prompt

    action = next(a for a in dashboard.store.actions() if a.id == "built-in-1")
    dashboard.store.save_action(replace(action, prompt="My long instruction"))
    dashboard.navigate(3)
    dashboard.load_actions()
    dashboard.action_list.select("built-in-1")
    flush_ui(qt_app)
    assert dashboard.action_swap.isVisible() and dashboard.action_swap.text() == "Use tested instruction"
    dashboard.action_prompt.setPlainText("My long instruction, edited")      # not saved yet
    dashboard.action_swap.click()
    assert stored() == REPHRASE_PROMPT == dashboard.action_prompt.toPlainText()
    assert dashboard.action_swap.text() == "Restore my instruction"
    dashboard.action_swap.click()
    assert stored() == "My long instruction, edited"
    dashboard.action_list.select("built-in-0")                               # an untouched built-in needs no button
    assert not dashboard.action_swap.isVisible()


def test_every_icon_name_used_in_the_code_exists():
    """A wrong name raises while a page is being drawn, which would leave it blank."""
    import ast
    from pathlib import Path
    from flowwriter import icons
    used = set()
    for path in (Path(icons.__file__).parent).glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            values = [node.args[0]] if name in ("icon", "icon_button") and node.args else []
            values += [word.value for word in node.keywords if word.arg == "icon_name"]
            used |= {(path.name, part.value) for value in values for part in ast.walk(value)
                     if isinstance(part, ast.Constant) and isinstance(part.value, str)}
    assert len(used) > 15
    assert not {item for item in used if item[1] not in icons.NAMES}


def test_saving_and_deleting_touch_the_selected_action_and_no_other(dashboard, qt_app, monkeypatch):
    """The list has headings between the actions, so a position in it is not a position in the data."""
    from flowwriter.dialogs import MessageBox
    before = {a.id: (a.name, a.prompt) for a in dashboard.store.actions()}
    target = next(a for a in dashboard.store.actions() if a.name == "Bulletize")       # on the back
    dashboard.navigate(3)
    dashboard.action_list.select(target.id)
    assert dashboard.action_name.text() == "Bulletize" and dashboard.action_face.currentText() == "Back"
    dashboard.action_prompt.setPlainText("My points")
    dashboard.save_action()
    after = {a.id: (a.name, a.prompt) for a in dashboard.store.actions()}
    assert after == before | {target.id: ("Bulletize", "My points")}
    assert dashboard.action_list.current_key() == target.id
    asked = []
    monkeypatch.setattr(MessageBox, "question", classmethod(lambda cls, *a, **k: asked.append(a[2]) or MessageBox.Yes))
    dashboard.delete_action()
    assert asked == ["Delete 'Bulletize'?"]
    assert {a.id for a in dashboard.store.actions()} == set(before) - {target.id}
    dashboard.new_action()                                      # nothing is selected now, so nothing can be deleted
    assert not dashboard.action_delete.isEnabled()
    dashboard.delete_action()
    assert len(asked) == 1
    dashboard.action_name.setText("Shout")
    dashboard.action_prompt.setPlainText("Use capitals.")
    dashboard.save_action()
    assert dashboard.action_name.text() == "Shout" and len(dashboard.store.actions()) == len(before)


def answers(monkeypatch, *replies):
    """Answer the questions the app asks, in order. Returns what was asked."""
    from flowwriter.dialogs import MessageBox
    asked, left = [], list(replies)
    monkeypatch.setattr(MessageBox, "question", classmethod(
        lambda cls, *a, **k: asked.append(a[2]) or (MessageBox.Yes if left.pop(0) else MessageBox.No)))
    return asked


def test_unsaved_action_edits_survive_leaving_the_page(dashboard, monkeypatch):
    asked = answers(monkeypatch)
    dashboard.navigate(3)
    dashboard.action_list.select("built-in-1")
    dashboard.action_name.setText("My rephrase")
    dashboard.action_prompt.setPlainText("My unsaved words")
    dashboard.action_face.setCurrentIndex(1)
    dashboard.navigate(0)
    dashboard.navigate(3)
    assert dashboard._action_form() == ("My rephrase", "My unsaved words", 1) and dashboard.action_list.current_key() == "built-in-1"
    dashboard.save_action()
    saved = next(a for a in dashboard.store.actions() if a.id == "built-in-1")
    assert (saved.name, saved.prompt, saved.face) == ("My rephrase", "My unsaved words", 1)
    dashboard.navigate(0)
    dashboard.navigate(3)                                        # saved now, so nothing is asked and the list is read again
    dashboard.action_list.select("built-in-2")
    assert asked == [] and dashboard.action_name.text() == "Refine"


def test_a_half_written_new_action_survives_leaving_the_page(dashboard, monkeypatch):
    asked = answers(monkeypatch, False, True)
    dashboard.navigate(3)
    before = len(dashboard.store.actions())
    dashboard.new_action()
    dashboard.action_prompt.setPlainText("Half an idea")
    dashboard.navigate(0)
    dashboard.navigate(3)
    assert dashboard.action_prompt.toPlainText() == "Half an idea" and dashboard.action_list.current_key() is None
    assert not dashboard.action_delete.isEnabled()
    dashboard.action_list.select("built-in-1")                   # "No": stay with the new one
    wait_until(lambda: dashboard.action_list.current_key() is None)
    assert dashboard.action_prompt.toPlainText() == "Half an idea"
    dashboard.action_name.setText("Idea")
    dashboard.save_action()
    assert len(dashboard.store.actions()) == before + 1
    dashboard.action_name.setText("Other")
    dashboard.new_action()                                      # "Yes": start again
    assert dashboard._action_form() == ("", "", 0)
    assert asked == ["Discard the changes you made to this action?", "Discard the changes you made to Other?"]


def test_choosing_another_action_asks_before_dropping_edits(dashboard, monkeypatch):
    asked = answers(monkeypatch, False, True)
    dashboard.navigate(3)
    dashboard.action_list.select("built-in-1")
    dashboard.action_prompt.setPlainText("Mine")
    dashboard.action_list.select("built-in-2")
    wait_until(lambda: dashboard.action_list.current_key() == "built-in-1")
    assert dashboard.action_prompt.toPlainText() == "Mine" and len(asked) == 1
    dashboard.action_list.select("built-in-2")
    assert dashboard.action_name.text() == "Refine" and len(asked) == 2 and not dashboard._action_unsaved()


def test_switching_the_instruction_keeps_other_unsaved_edits(dashboard, monkeypatch):
    from flowwriter.domain import RECOMMENDED_PROMPTS
    asked = answers(monkeypatch, False)
    dashboard.navigate(3)
    dashboard.action_list.select("built-in-1")
    dashboard.action_prompt.setPlainText("Mine")
    dashboard.save_action()
    dashboard.action_name.setText("Polish")
    dashboard.action_prompt.setPlainText("Mine, better")
    dashboard.swap_instruction()
    assert dashboard.action_name.text() == "Polish" and dashboard._action_unsaved()
    assert dashboard.action_prompt.toPlainText() == RECOMMENDED_PROMPTS["built-in-1"]
    dashboard.action_prompt.setPlainText("Changed again")
    dashboard.swap_instruction()                                # "No": the edited words stay
    assert len(asked) == 1 and dashboard.action_prompt.toPlainText() == "Changed again"
    dashboard.action_prompt.setPlainText(RECOMMENDED_PROMPTS["built-in-1"])
    dashboard.swap_instruction()
    assert dashboard.action_prompt.toPlainText() == "Mine, better" and dashboard.action_name.text() == "Polish"


def test_choosing_a_provider_shows_it_without_using_it_and_protects_edits(dashboard, qt_app, monkeypatch):
    from dataclasses import replace
    from PySide6.QtCore import Qt
    from flowwriter.dialogs import MessageBox
    first = dashboard.store.active_profile()
    dashboard.store.save_profile(replace(first, id="second", name="Second", model="other"))
    dashboard.navigate(4)
    rows = lambda: {dashboard.provider_list.item(i).data(Qt.UserRole).name: dashboard.provider_list.item(i).data(Qt.UserRole).about
                    for i in range(dashboard.provider_list.count())}
    assert rows() == {first.name: "In use", "Second": "Not in use"}
    dashboard.provider_list.select("second")
    assert dashboard.provider_url.cursorPosition() == 0          # a long address shows its start
    assert dashboard.provider_model.text() == "other" and dashboard.store.active_profile().id == first.id
    dashboard.provider_model.setText("typed")
    dashboard.provider_model.textEdited.emit("typed")
    monkeypatch.setattr(MessageBox, "question", classmethod(lambda cls, *a, **k: MessageBox.No))
    dashboard.provider_list.select(first.id)
    wait_until(lambda: dashboard.provider_list.current_key() == "second")        # went back to the edited one
    assert dashboard.provider_model.text() == "typed"
    dashboard.save_profile()
    assert dashboard.store.active_profile().model == "typed" and rows()["Second"] == "In use"


def test_turning_the_shortcut_off_is_saved(dashboard, qt_app):
    from flowwriter import shortcuts
    dashboard.navigate(7)
    dashboard.hotkey_off.click()
    assert shortcuts.load(dashboard.store).hotkey == ""


def test_history_keeps_your_place_when_a_new_result_arrives(dashboard, qt_app):
    fill_history(dashboard, 12)
    dashboard.navigate(1)
    reading = dashboard.store.recent()[5]
    dashboard.open_in_history(reading)
    dashboard.store.log_action("Polish", input_text="new", output_text="new")
    dashboard.refresh()
    assert dashboard.history_list.current_key() == dashboard.history_detail.record["id"] == reading["id"]
    dashboard.store.delete_history(reading["id"])               # deleting moves on to the entry that took its place
    dashboard.refresh()
    assert dashboard.history_detail.record["id"] == reading["id"] - 1


def test_failed_and_empty_history_say_so(dashboard, qt_app):
    dashboard.navigate(1)
    assert "Nothing saved yet" in dashboard.history_empty.text() and not dashboard.history_detail.isVisible()
    dashboard.store.log_action("Rephrase", input_text="my text", output_text="", status="failed")
    dashboard.refresh()
    dashboard.open_in_history(dashboard.store.recent()[0])
    detail = dashboard.history_detail
    assert not detail.copy.isEnabled() and not detail.missing.isHidden() and detail.result.isHidden()
    assert detail.original.toPlainText() == "my text" and detail.facts["Model"].text() == "Not recorded"


def test_reopening_text_uses_the_action_and_not_a_copy_of_its_instruction(dashboard, qt_app):
    from flowwriter.domain import SUMMARIZE_PROMPT
    dashboard.store.log_action("Summarize", input_text="a", output_text="b", instruction=SUMMARIZE_PROMPT)
    dashboard.store.log_action("Custom", input_text="c", output_text="d", instruction="Make it rhyme")
    custom, summary = dashboard.store.recent()
    dashboard.reuse_history(summary)
    assert dashboard.scratch_action.currentText() == "Summarize" and dashboard.scratch_instruction.text() == ""
    dashboard.reuse_history(custom)
    assert dashboard.scratch_instruction.text() == "Make it rhyme"


def test_the_history_pane_opens_on_a_click_and_closes_again(dashboard, qt_app):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    fill_history(dashboard, 12)
    dashboard.navigate(1)
    flush_ui(qt_app)
    rows, pane = dashboard.history_list, dashboard.history_detail
    QTest.keyClick(rows, Qt.Key_Down)                           # moving through the list does not open it, Enter does
    assert not pane.isVisible()
    QTest.keyClick(rows, Qt.Key_Return)
    assert pane.isVisible() and pane.record["id"] == rows.current_key()
    QTest.keyClick(rows, Qt.Key_Down)                           # once open it follows the list
    assert pane.record["id"] == rows.current_key()
    pane.close_button.click()
    assert not pane.isVisible()
    QTest.keyClick(rows, Qt.Key_Return)
    assert pane.isVisible()
    pane.result.setFocus()
    QTest.keyClick(pane.result, Qt.Key_Escape)
    assert not pane.isVisible()
    dashboard.refresh()                                         # a new result must not bring it back
    assert not pane.isVisible()
    QTest.mouseClick(rows.viewport(), Qt.LeftButton, pos=rows.visualItemRect(rows.item(3)).center())
    assert pane.isVisible()
    dashboard.history_search.setText("no such words")
    wait_until(lambda: not pane.isVisible())
    dashboard.history_search.clear()
    wait_until(lambda: pane.isVisible())
    dashboard.navigate(0)
    dashboard.navigate(1)
    assert not pane.isVisible()


def test_a_dragged_pane_width_is_kept_after_a_restart(dashboard, qt_app):
    from flowwriter.dashboard import MainWindow
    fill_history(dashboard, 3)
    dashboard.resize(1280, 700)
    dashboard.open_in_history(dashboard.store.recent()[0])
    flush_ui(qt_app)
    panes = dashboard.history_panes
    panes.setSizes([520, 500])
    panes.splitterMoved.emit(520, 1)
    wait_until(lambda: dashboard.store.get_pref("pane_width:history") == str(panes.sizes()[0]))
    again = MainWindow(dashboard.store, dashboard.vault)
    again.resize(1280, 700)
    again.show()
    again.open_in_history(dashboard.store.recent()[0])
    flush_ui(qt_app)
    assert again.history_panes.sizes()[0] == panes.sizes()[0] == 520
    again.hide()
    again.deleteLater()


@pytest.mark.parametrize("page", [3, 4])
def test_the_list_and_the_form_scroll_alone_and_save_stays_in_view(dashboard, qt_app, page):
    from dataclasses import replace
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication, QPushButton, QScrollArea
    from flowwriter.domain import Action
    profile = dashboard.store.active_profile()
    for i in range(14):
        dashboard.store.save_profile(replace(profile, id=f"p{i}", name=f"Provider {i}"))
    for i in range(2):
        dashboard.store.save_action(Action(f"x{i}", f"Mine {i}", "Do it.", i, 6))
    dashboard.resize(920, 620)
    dashboard.navigate(page)
    flush_ui(qt_app)
    outer = dashboard.pages.currentWidget()
    form = next(area for area in outer.findChildren(QScrollArea) if area.accessibleName().endswith("settings"))
    form.widget().setMinimumHeight(900)                         # more settings than fit
    rows = {3: dashboard.action_list, 4: dashboard.provider_list}[page]
    save = next(b for b in outer.findChildren(QPushButton) if b.text() in ("Save action", "Save and use"))
    wait_until(lambda: form.verticalScrollBar().maximum() > 0 and rows.verticalScrollBar().maximum() > 0)
    rows.verticalScrollBar().setValue(0)                        # it opens at the provider in use, wherever that is
    before = save.mapTo(dashboard, QPoint())

    def turn(area):
        middle = QPointF(area.viewport().rect().center())
        for _ in range(40):                                     # well past the end
            QApplication.sendEvent(area.viewport(), QWheelEvent(middle, QPointF(area.viewport().mapToGlobal(middle.toPoint())),
                                   QPoint(), QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
        return [bar.value() == bar.maximum() for bar in (form.verticalScrollBar(), rows.verticalScrollBar())]

    assert turn(form) == [True, False] and rows.verticalScrollBar().value() == 0
    form.verticalScrollBar().setValue(0)
    assert turn(rows) == [False, True] and form.verticalScrollBar().value() == 0
    assert outer.verticalScrollBar().maximum() == 0 and save.mapTo(dashboard, QPoint()) == before
    assert save.visibleRegion().boundingRect().height() == save.height()
