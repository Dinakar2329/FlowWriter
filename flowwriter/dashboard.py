"""Native premium desktop dashboard, reusable action library and local history."""
from __future__ import annotations
from dataclasses import replace
from datetime import datetime, timedelta
import sys
import threading

from PySide6.QtCore import Qt, QRectF, Signal, QSize, QTimer, QObject
from PySide6.QtGui import QPainter, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QFrame, QVBoxLayout, QHBoxLayout, QTextEdit, QLineEdit,
    QCheckBox, QStackedWidget, QKeySequenceEdit, QApplication, QBoxLayout,
)
from . import shortcuts
from .chat import Message
from .domain import (Action, Provider, DEFAULT_EXCLUDED_TITLES, MAX_ACTIONS_PER_FACE, RECOMMENDED_PROMPTS,
                     REPLY_ACTION, REPLY_NOTE, make_id, normalized_base_url)
from .history_ui import RecordView
from .labels import CUT_WARNING, METRIC_CAPTIONS, STATUS_ORDER, clock_text, day_text, status_label
from .lists import Row, RowList, RowPainter, StateRowPainter, TextRowPainter
from .theme import theme
from .icons import icon, app_icon, action_tile
from .dashboard_widgets import (BottomFade, ElideLabel, HeroCard, IconView, PaneSplitter, RecentEntry, SelectField,
                                SoftScrollArea, button, divider, icon_button, keycaps, label, option_row, options_card, page_heading, surface)
from .insights_ui import InsightsPanel
from .chat_session import ChatSession
from .chat_ui import ChatPage
from .provider import ChatClient
from .vault import api_key_for
from .dialogs import MessageBox
from .personalization import PersonalizationPanel


def scroll_page():
    area = SoftScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.viewport().setAutoFillBackground(False)
    content = QWidget()
    content.setObjectName("page")
    layout = QVBoxLayout(content)
    layout.setContentsMargins(28, 22, 28, 28)
    layout.setSpacing(18)
    layout.setAlignment(Qt.AlignTop)
    area.setWidget(content)
    return area, layout


class SearchEvents(QObject):
    """Results of the background history search, delivered on the interface thread."""
    progress = Signal(int, int, int)   # token, scanned, total
    found = Signal(int, object)        # token, ids or None when stopped


class ActivityBars(QWidget):
    """The last seven days: the count above each bar and the weekday below it."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(126)
        self.series = [0] * 7

    def set_series(self, values):
        self.series = values[:7]
        description = f"Last 7 days: {sum(self.series)} transformations. " + ", ".join(str(v) for v in self.series)
        self.setAccessibleName(description)
        self.setToolTip(description)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        font = theme.font(12)
        p.setFont(font)
        slot, room = self.width() / 7, self.height() - 44
        peak = max(max(self.series, default=0), 1)
        today = datetime.now().astimezone().date()
        for i, value in enumerate(self.series):
            tall = 3 + (room - 3) * value / peak
            left, top = i * slot, 20 + room - tall
            p.setPen(Qt.NoPen)
            p.setBrush(theme.color("acc" if value else "edge"))
            p.drawRoundedRect(QRectF(left + slot / 2 - 8, top, 16, tall), min(4, tall / 2), min(4, tall / 2))
            p.setPen(theme.color("mut"))
            p.drawText(QRectF(left, top - 19, slot, 16), Qt.AlignCenter, f"{value:,}")
            p.drawText(QRectF(left, self.height() - 19, slot, 18), Qt.AlignCenter, f"{today - timedelta(days=6 - i):%a}"[:1])
        p.end()


class MainWindow(QMainWindow):
    RECENT_MIN, RECENT_MAX = 5, 10    # rows on Home; a taller window shows more
    RAIL_WIDTH = 272
    EDITOR_LIST = 220                 # the list beside the Actions and Models forms
    scratchpad_requested = Signal(str, str, str)
    scratch_copied = Signal(str)
    provider_test_requested = Signal(object, str)
    action_changed = Signal()
    provider_changed = Signal(str)
    privacy_changed = Signal()
    shortcuts_changed = Signal()
    HISTORY_PAGE_SIZE = 20

    def __init__(self, store, vault, client=None):
        super().__init__()
        self.store, self.vault = store, vault
        self._provider_dirty = False
        self._keep_alive_status: dict[str, str] = {}
        self._history_page = 0
        self._history_ids = None          # ids of a text search, or None when browsing
        self._history_records = {}        # the page on screen, by id
        self._history_selected = None     # stays selected when the list is refreshed
        self._history_open = False        # is the reading pane open
        self._history_token = 0
        self._search_cancel = threading.Event()
        self.search_events = SearchEvents()
        self.search_events.progress.connect(self._search_progress)
        self.search_events.found.connect(self._search_found)
        self.setWindowTitle("FlowWriter Studio")
        self.setWindowIcon(app_icon())
        self.resize(1180, 780)
        self.setMinimumSize(920, 620)
        theme.load(store)
        theme.changed.connect(self._theme_changed)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        wrapper = QHBoxLayout(root)
        wrapper.setContentsMargins(0, 0, 0, 0)
        wrapper.setSpacing(0)
        self.page_names = ["Home", "History", "Scratchpad", "Actions", "Models", "Privacy", "Insights", "Shortcuts",
                           "Personalization", "Chat"]
        self._build_sidebar(wrapper)
        workspace = QFrame()
        workspace.setObjectName("workspace")
        workspace_layout = QVBoxLayout(workspace)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        self.pages = QStackedWidget()
        workspace_layout.addWidget(self.pages)
        wrapper.addWidget(workspace, 1)
        self.home, self.home_layout = scroll_page()
        self.history, self.history_layout = scroll_page()
        self.scratchpad, self.scratch_layout = scroll_page()
        self.actionpage, self.actions_layout = scroll_page()
        self.providerspage, self.providers_layout = scroll_page()
        self.privacypage, self.privacy_layout = scroll_page()
        self.insights, self.insights_layout = scroll_page()
        self.shortcutspage, self.shortcuts_layout = scroll_page()
        self.personalpage, self.personal_layout = scroll_page()
        self.insights_panel = InsightsPanel(self.store)
        self.insights_layout.addWidget(self.insights_panel)
        for page in (self.home, self.history, self.scratchpad, self.actionpage, self.providerspage,
                     self.privacypage, self.insights, self.shortcutspage, self.personalpage):
            self.pages.addWidget(page)
        self.chat = ChatPage(store, ChatSession(store, client or ChatClient(), lambda profile: api_key_for(profile, vault)))
        self.pages.addWidget(self.chat)
        self._make_home()
        self._make_history()
        self._make_scratchpad()
        self._make_actions()
        self._make_providers()
        self._make_privacy()
        self._make_shortcuts()
        self.personal_layout.addLayout(page_heading("Personalization", "Changes apply straight away."))
        self.personal_layout.addWidget(PersonalizationPanel(self.store))
        self.navigate(0)
        self.refresh()
        # A tray app can run for days: keep the date and the 7-day chart current.
        self._clock = QTimer(self)
        self._clock.setInterval(60_000)
        self._clock.timeout.connect(self._tick)
        self._clock.start()

    def showEvent(self, event):
        super().showEvent(event)
        self._style_caption()

    def _style_caption(self):
        if QApplication.platformName() == "windows":
            from .windows import apply_titlebar
            apply_titlebar(int(self.winId()), theme.dark, theme.hex("nav"), theme.hex("mut"), theme.hex("line"))

    def _theme_changed(self):
        self._style_caption()
        self.update()

    def _build_sidebar(self, parent):
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(212)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(10, 14, 10, 12)
        layout.setSpacing(1)
        brand = QHBoxLayout()
        brand.setContentsMargins(10, 0, 0, 0)
        brand.setSpacing(10)
        brand.addWidget(IconView(icon("brand"), 24))
        brand.addWidget(label("FlowWriter", "logo"), 1)
        layout.addLayout(brand)
        layout.addSpacing(12)
        self.nav_icons = {0: "home", 9: "chat", 2: "edit", 1: "history", 6: "insights",
                          8: "palette", 3: "actions", 4: "providers", 7: "keyboard", 5: "shield"}
        self.nav_buttons = [None] * len(self.page_names)
        for index, icon_name in self.nav_icons.items():
            if index == 8:
                heading = label("Settings", "navHeading")
                heading.setContentsMargins(10, 12, 0, 4)
                layout.addWidget(heading)
            name = self.page_names[index]
            btn = button("  " + name, icon_name=icon_name)
            btn.setIconSize(QSize(20, 20))
            btn.setAccessibleName(name)
            btn.setCheckable(True)
            btn.setFixedHeight(34)
            btn.setObjectName("navButton")
            btn.clicked.connect(lambda checked=False, j=index: self.navigate(j))
            self.nav_buttons[index] = btn
            layout.addWidget(btn)
        layout.addStretch()
        # Shown only when the global shortcut could not be registered.
        self.shortcut_hint = label("", "muted", True)
        self.shortcut_hint.setContentsMargins(10, 0, 6, 8)
        self.shortcut_hint.hide()
        layout.addWidget(self.shortcut_hint)
        self.private_button = QCheckBox("Private mode")
        self.private_button.setCursor(Qt.PointingHandCursor)
        self.private_button.setToolTip("While this is on, new results and chats are not saved.")
        self.private_button.clicked.connect(self.toggle_private)
        private_row = QHBoxLayout()
        private_row.setContentsMargins(10, 4, 6, 0)
        private_row.addWidget(self.private_button)
        layout.addLayout(private_row)
        parent.addWidget(sidebar)

    def navigate(self, index):
        if index == 1 and self.pages.currentIndex() != 1:       # History starts as a plain list
            self._history_open, self._history_selected = False, None
            self.history_detail.hide()
        self.pages.setCurrentIndex(index)
        self.nav_buttons[index].setFocus(Qt.OtherFocusReason)
        for i, btn in enumerate(self.nav_buttons):
            btn.setChecked(i == index)
            btn.setObjectName("navActive" if i == index else "navButton")
            btn.setIcon(icon(self.nav_icons[i], "ink" if i == index else "mut", "fill" if i == index else "regular"))
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if index == 9:
            (self.chat.wide_list if self.chat.browser.isVisible() else self.chat.input).setFocus()
        if index in (0, 1):
            self.refresh()
        if index == 3 and not self._action_unsaved():
            self.load_actions()  # never throw away edits that are not saved yet
        if index == 4 and not self._provider_dirty:
            self.load_profiles()  # never throw away edits that are not saved yet
        if index == 5:
            self.load_privacy()
        if index == 6:
            self.insights_panel.refresh()
        if index == 7:
            self.load_shortcuts()

    def open_chat(self, messages=None, text="", style=None):
        """Show the Chat page with a new chat, about some text or starting with a question if they are given."""
        self.navigate(9)
        self.chat.start(messages, text, style)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "home_columns"):
            self._adapt_home()

    def _adapt_home(self):
        # Stack the summary cards below the list when the window is narrow.
        wide = self.width() >= 1000
        self.home_columns.setDirection(QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom)
        self.home_rail.setMinimumWidth(self.RAIL_WIDTH if wide else 0)
        self.home_rail.setMaximumWidth(self.RAIL_WIDTH if wide else 16777215)
        if self._recent_room() != getattr(self, "_recent_count", self._recent_room()):
            self._load_recent()

    def _make_home(self):
        heading = QVBoxLayout()
        heading.setSpacing(3)
        heading.addWidget(label("Welcome back", "h1"))
        self.home_date = label("", "muted")
        heading.addWidget(self.home_date)
        self._update_date()
        self.home_layout.addLayout(heading)

        self.home_columns = QBoxLayout(QBoxLayout.LeftToRight)
        self.home_columns.setSpacing(18)
        left = QVBoxLayout()
        left.setSpacing(12)
        hero = HeroCard()
        text = QVBoxLayout(hero)
        text.setContentsMargins(24, 20, 24, 20)
        text.setSpacing(4)
        text.addWidget(label("Good ideas. Better words.", "heroText", True))
        text.addWidget(label("Make your next sentence a great one.", "heroSub", True))
        text.addSpacing(12)
        self.start_writing = button("Start writing")
        self.start_writing.setIcon(icon("edit", "#16203F"))
        self.start_writing.setIconSize(QSize(18, 18))
        self.start_writing.setObjectName("heroButton")
        self.start_writing.clicked.connect(lambda: self.navigate(2))
        self.new_chat = button("New chat")
        self.new_chat.setIcon(icon("chat", "#FFFFFF"))
        self.new_chat.setIconSize(QSize(18, 18))
        self.new_chat.setObjectName("heroGhost")
        self.new_chat.clicked.connect(lambda: self.open_chat())
        starts = QHBoxLayout()
        starts.setSpacing(8)
        starts.addWidget(self.start_writing)
        starts.addWidget(self.new_chat)
        starts.addStretch()
        text.addLayout(starts)
        left.addWidget(hero)

        recent_heading = QHBoxLayout()
        recent_heading.setContentsMargins(0, 6, 0, 0)
        recent_heading.addWidget(label("Recent", "h2"))
        recent_heading.addStretch()
        self.see_all = button("View history")
        self.see_all.setObjectName("textButton")
        self.see_all.clicked.connect(lambda: self.navigate(1))
        recent_heading.addWidget(self.see_all)
        left.addLayout(recent_heading)
        recent_card, rv = surface(0)
        rv.setSpacing(0)
        # Empty state (built once, shown only when there is no saved history).
        self.home_empty = QWidget()
        content = QVBoxLayout(self.home_empty)
        content.setContentsMargins(20, 20, 20, 20)
        content.setSpacing(6)
        content.addWidget(label("Nothing saved yet", "h2"))
        content.addWidget(label("Select text in any app and open the wheel, or start in Scratchpad. Your results will appear here.", "muted", True))
        content.addSpacing(6)
        start = button("Open Scratchpad", icon_name="edit")
        start.clicked.connect(lambda: self.navigate(2))
        content.addWidget(start, 0, Qt.AlignLeft)
        rv.addWidget(self.home_empty)
        self.home_recent = QVBoxLayout()
        self.home_recent.setSpacing(0)
        rv.addLayout(self.home_recent)
        left.addWidget(recent_card)
        left.addStretch()
        self.home_columns.addLayout(left, 1)

        self.home_rail = QWidget()
        rail = QVBoxLayout(self.home_rail)
        rail.setContentsMargins(0, 0, 0, 0)
        rail.setSpacing(14)
        metrics, metric_box = surface(18)
        metric_box.setSpacing(12)
        metric_box.addWidget(label("Your writing", "h2"))
        self.metric_labels = {}
        for key, title in METRIC_CAPTIONS.items():
            row = QHBoxLayout()
            row.addWidget(label(title, "muted"), 1)
            count = label("0", "bigMetric")
            self.metric_labels[key] = count
            row.addWidget(count)
            metric_box.addLayout(row)
        rail.addWidget(metrics)

        activity, activity_box = surface(18)
        activity_box.addWidget(label("This week", "h2"))
        self.activity_chart = ActivityBars()
        activity_box.addWidget(self.activity_chart)
        rail.addWidget(activity)

        privacy_row = QHBoxLayout()
        privacy_row.setContentsMargins(4, 0, 4, 0)
        privacy_row.setSpacing(12)
        privacy_row.addWidget(IconView(icon("shield", "mut"), 20), 0, Qt.AlignTop)
        privacy_text = QVBoxLayout()
        privacy_text.setSpacing(2)
        self.home_privacy_status = label("Encrypted local history", "h3", True)
        privacy_text.addWidget(self.home_privacy_status)
        self.home_privacy_detail = label("Saved writing stays on this device. You choose your AI provider.", "muted", True)
        privacy_text.addWidget(self.home_privacy_detail)
        privacy_row.addLayout(privacy_text, 1)
        rail.addLayout(privacy_row)
        rail.addStretch()
        self.home_columns.addWidget(self.home_rail)
        self.home_layout.addLayout(self.home_columns)

    def _make_history(self):
        """The saved results. Choosing one opens it in a pane at the right, which can be resized and closed."""
        self.history_layout.setAlignment(Qt.Alignment())        # fill the height of the window
        self.history_layout.setContentsMargins(0, 0, 0, 0)
        self.history_panes = PaneSplitter(self.store, "history")
        side = QWidget()
        side.setMinimumWidth(330)
        left = QVBoxLayout(side)
        left.setContentsMargins(0, 14, 0, 0)
        left.setSpacing(6)
        tools = QHBoxLayout()
        tools.setContentsMargins(12, 0, 12, 0)
        self.history_search = QLineEdit()
        self.history_search.setPlaceholderText("Search history")
        self.history_search.setAccessibleName("Search history")
        self.history_search.addAction(icon("search", "mut"), QLineEdit.LeadingPosition)
        self.history_search.setClearButtonEnabled(True)
        self._history_search_timer = QTimer(self)
        self._history_search_timer.setSingleShot(True)
        self._history_search_timer.setInterval(250)
        self._history_search_timer.timeout.connect(self._history_query_changed)
        self.history_search.textChanged.connect(lambda _value: self._history_search_timer.start())
        tools.addWidget(self.history_search, 1)
        self.history_filter = SelectField()
        self.history_filter.addItem("All statuses", "All")
        for key in STATUS_ORDER:
            self.history_filter.addItem(status_label(key), key)
        self.history_filter.setAccessibleName("Filter by status")
        self.history_filter.currentIndexChanged.connect(lambda _index: self._history_query_changed())
        tools.addWidget(self.history_filter)
        left.addLayout(tools)
        rows = QVBoxLayout()
        rows.setContentsMargins(8, 0, 6, 0)
        self.history_empty = label("", "muted", True)
        self.history_empty.setContentsMargins(10, 14, 10, 0)
        self.history_empty.setAlignment(Qt.AlignTop)
        rows.addWidget(self.history_empty, 1)
        self.history_list = RowList(TextRowPainter, "Saved results")
        self.history_list.currentItemChanged.connect(self._history_row_changed)
        self.history_list.itemClicked.connect(self._open_history_pane)
        self.history_list.itemActivated.connect(self._open_history_pane)        # Enter
        BottomFade(self.history_list)
        rows.addWidget(self.history_list, 1)
        left.addLayout(rows, 1)
        left.addWidget(divider())
        foot = QHBoxLayout()
        foot.setContentsMargins(14, 0, 10, 6)
        foot.setSpacing(2)
        self.history_count = label("", "muted")
        foot.addWidget(self.history_count, 1)
        self.history_newer = icon_button("chevron-left", "Newer results")
        self.history_newer.clicked.connect(lambda: self.go_to_history_page(self._history_page - 1))
        foot.addWidget(self.history_newer)
        self.history_older = icon_button("chevron", "Older results")
        self.history_older.clicked.connect(lambda: self.go_to_history_page(self._history_page + 1))
        foot.addWidget(self.history_older)
        left.addLayout(foot)
        self.history_panes.addWidget(side)
        self.history_detail = RecordView()
        self.history_detail.copy_requested.connect(lambda record: QApplication.clipboard().setText(record["output_text"]))
        self.history_detail.reuse_requested.connect(self.reuse_history)
        self.history_detail.favorite_requested.connect(self.toggle_favorite)
        self.history_detail.delete_requested.connect(self.delete_history_row)
        self.history_detail.close_requested.connect(self.close_history_pane)
        self.history_detail.setMinimumWidth(366)
        self.history_detail.hide()
        self.history_panes.addWidget(self.history_detail)
        self.history_panes.setStretchFactor(1, 1)       # a wider window gives the reading pane the room
        self.history_layout.addWidget(self.history_panes)
        QShortcut(QKeySequence("Esc"), self.history_panes, activated=self.close_history_pane,
                  context=Qt.WidgetWithChildrenShortcut)

    def _open_history_pane(self, *_args):
        if self.history_list.current_key() is None:
            return
        self._history_open = True
        self._history_row_changed()
        self.history_list.scrollToItem(self.history_list.currentItem())

    def close_history_pane(self):
        self._history_open = False
        self.history_detail.hide()
        self.history_list.setFocus()

    def _make_scratchpad(self):
        self.scratch_layout.setAlignment(Qt.Alignment())        # the two boxes use the height of the window
        self.scratch_action = SelectField()
        self.scratch_action.setMinimumWidth(150)
        self.scratch_action.setAccessibleName("Action")
        self.scratch_run = button("Run", True)
        self.scratch_run.clicked.connect(self.submit_scratchpad)
        self.scratch_layout.addLayout(page_heading(
            "Scratchpad", "Work on text without leaving FlowWriter.", self.scratch_action, self.scratch_run))
        panes = QHBoxLayout()
        panes.setSpacing(14)

        def pane(title, hint):
            card, v = surface(18)
            v.setSpacing(8)
            head = QHBoxLayout()
            name = label(title, "eyebrow")
            name.setMinimumHeight(22)       # the same with and without the state beside it
            head.addWidget(name)
            head.addStretch()
            v.addLayout(head)
            box = QTextEdit()
            box.setObjectName("reading")
            box.setAcceptRichText(False)
            box.setAccessibleName(title)
            box.setPlaceholderText(hint)
            box.document().setDocumentMargin(0)
            box.setMinimumHeight(170)
            v.addWidget(box, 1)
            panes.addWidget(card, 1)
            return head, box, v

        _head, self.scratch_input, _body = pane("Your text", "Paste or type your text")
        head, self.scratch_result, body = pane("Result", "Your result appears here")
        self.scratch_state = label("", "statusGood")
        self.scratch_state.hide()
        head.addWidget(self.scratch_state)
        self.scratch_warning = label(CUT_WARNING, "error", True)
        self.scratch_warning.hide()
        body.addWidget(self.scratch_warning)
        foot = QHBoxLayout()
        copy = button("Copy", icon_name="copy")
        copy.clicked.connect(self.copy_scratchpad_result)
        foot.addWidget(copy)
        use = button("Use result as input")
        use.setObjectName("textButton")
        use.clicked.connect(lambda: self.scratch_input.setPlainText(self.scratch_result.toPlainText()))
        foot.addWidget(use)
        foot.addStretch()
        body.addLayout(foot)
        self.scratch_layout.addLayout(panes, 1)
        own = QVBoxLayout()
        own.setSpacing(6)
        own.addWidget(label("Your own instruction (optional, replaces the action)", "fieldLabel"))
        self.scratch_instruction = QLineEdit()
        self.scratch_instruction.setAccessibleName("Your own instruction")
        self.scratch_instruction.setPlaceholderText("e.g. Make this shorter and more formal")
        self.scratch_instruction.returnPressed.connect(self.submit_scratchpad)
        own.addWidget(self.scratch_instruction)
        self.scratch_layout.addLayout(own)
        self.reload_scratch_actions()

    def _editor_columns(self, rows, page, name):
        """A list and, beside it, a form with its buttons. Each scrolls by itself; the buttons are always in view.

        Returns the layouts for the form and for what stays below it.
        """
        page.setAlignment(Qt.Alignment())               # fill the height of the window
        page.setContentsMargins(28, 22, 28, 20)
        panes = PaneSplitter(self.store, name, line=False, gap=18)
        rows.setMinimumWidth(180)
        BottomFade(rows)
        panes.addWidget(rows)
        card, outer = surface(0)
        card.setMinimumWidth(380)
        outer.setContentsMargins(1, 1, 1, 14)
        outer.setSpacing(0)
        area = SoftScrollArea("pane")
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setAccessibleName(name.capitalize() + " settings")
        content = QWidget()
        content.setObjectName("page")
        form = QVBoxLayout(content)
        form.setContentsMargins(18, 17, 18, 10)
        form.setSpacing(9)
        area.setWidget(content)
        outer.addWidget(area, 1)
        outer.addWidget(divider())
        foot = QVBoxLayout()
        foot.setContentsMargins(18, 12, 18, 0)
        outer.addLayout(foot)
        panes.addWidget(card)
        panes.setStretchFactor(1, 1)
        panes.place(self.EDITOR_LIST)
        page.addWidget(panes, 1)
        return form, foot

    def _make_actions(self):
        new = button("New action", icon_name="plus")
        new.clicked.connect(self.new_action)
        self.actions_layout.addLayout(page_heading("Actions", "The tools on your wheel and in the command window.", new))
        self.action_list = RowList(RowPainter, "Actions")
        self.action_list.currentItemChanged.connect(self._action_picked)
        form, below = self._editor_columns(self.action_list, self.actions_layout, "actions")
        form.addWidget(label("Name", "fieldLabel"))
        self.action_name = QLineEdit()
        self.action_name.setAccessibleName("Name")
        form.addWidget(self.action_name)
        prompt_row = QHBoxLayout()
        prompt_row.setContentsMargins(0, 6, 0, 0)
        prompt_row.addWidget(label("Instruction", "fieldLabel"))
        prompt_row.addStretch()
        self.action_swap = button("Use tested instruction")
        self.action_swap.setObjectName("textButton")
        self.action_swap.clicked.connect(self.swap_instruction)
        self.action_swap.hide()
        prompt_row.addWidget(self.action_swap)
        form.addLayout(prompt_row)
        self.action_prompt = QTextEdit()
        self.action_prompt.setAcceptRichText(False)
        self.action_prompt.setTabChangesFocus(True)
        self.action_prompt.setAccessibleName("Instruction")
        self.action_prompt.setMinimumHeight(180)
        BottomFade(self.action_prompt, "field")
        form.addWidget(self.action_prompt, 1)
        self.action_note = label("With this instruction, Reply opens a card that shows what a message asks. "
                                 "With your own instruction it runs like any other action.", "muted", True)
        self.action_note.hide()
        form.addWidget(self.action_note)
        side = label("Side of the wheel", "fieldLabel")
        side.setContentsMargins(0, 6, 0, 0)
        form.addWidget(side)
        self.action_face = SelectField()
        self.action_face.setAccessibleName("Side of the wheel")
        self.action_face.addItems(["Front", "Back"])
        self.action_face.setMinimumWidth(110)
        form.addWidget(self.action_face, 0, Qt.AlignLeft)
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.action_delete = button("Delete")
        self.action_delete.setObjectName("danger")
        self.action_delete.clicked.connect(self.delete_action)
        foot.addWidget(self.action_delete)
        foot.addStretch()
        save = button("Save action", True)
        save.clicked.connect(self.save_action)
        foot.addWidget(save)
        below.addLayout(foot)
        self._actions_cache = []
        self._action_id = None          # the action in the form; None for a new one
        self._action_filled = self._action_form()

    def _make_providers(self):
        new = button("Add provider", icon_name="plus")
        new.clicked.connect(self.new_profile)
        self.providers_layout.addLayout(page_heading(
            "Models", "Where your text is sent. Any OpenAI-compatible server works, including Ollama.", new))
        self.provider_list = RowList(StateRowPainter, "Saved providers")
        self.provider_list.currentItemChanged.connect(self._provider_picked)
        form, below = self._editor_columns(self.provider_list, self.providers_layout, "models")
        self.provider_name, self.provider_url, self.provider_model, self.provider_key = (QLineEdit() for _ in range(4))
        self.provider_url.setPlaceholderText("https://api.example.com/v1")
        self.provider_model.setPlaceholderText("Any model name your server accepts")
        self.provider_key.setEchoMode(QLineEdit.Password)
        for title, edit in (("Name", self.provider_name), ("Server address", self.provider_url), ("Model", self.provider_model)):
            form.addWidget(label(title, "fieldLabel"))
            edit.setAccessibleName(title)
            form.addWidget(edit)
            form.addSpacing(4)
        key_head = QHBoxLayout()
        key_head.addWidget(label("API key, if needed", "fieldLabel"))
        key_head.addStretch()
        self.remove_key_button = button("Remove saved key")
        self.remove_key_button.setObjectName("textButton")
        self.remove_key_button.clicked.connect(self.remove_saved_key)
        key_head.addWidget(self.remove_key_button)
        form.addLayout(key_head)
        key_row = QHBoxLayout()
        key_row.setSpacing(12)
        self.provider_key.setAccessibleName("API key")
        key_row.addWidget(self.provider_key, 1)
        self.provider_show_key = QCheckBox("Show")
        self.provider_show_key.toggled.connect(self._show_key_toggled)
        key_row.addWidget(self.provider_show_key)
        form.addLayout(key_row)
        form.addWidget(label("A key needs an HTTPS address, or a model on this computer. It is kept in your system's keychain.", "muted", True))
        form.addSpacing(6)
        self.provider_stream = QCheckBox()
        self.provider_stream.setChecked(True)
        self.provider_keep_alive = QCheckBox()
        form.addWidget(options_card(
            option_row("Show the reply as it is written", "", self.provider_stream),
            option_row("Keep the model warm", "Sends a small request about every two minutes. Paid services may charge for it.",
                       self.provider_keep_alive)))
        self.keep_alive_status = label("", "muted", True)
        self.keep_alive_status.hide()
        form.addWidget(self.keep_alive_status)
        for edit in (self.provider_name, self.provider_url, self.provider_model, self.provider_key):
            edit.textEdited.connect(self._mark_provider_dirty)
        self.provider_stream.clicked.connect(self._mark_provider_dirty)
        self.provider_keep_alive.clicked.connect(self._mark_provider_dirty)
        self.provider_keep_alive.toggled.connect(self._show_keep_alive_status)
        form.addStretch()
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.provider_delete = button("Delete")
        self.provider_delete.setObjectName("danger")
        self.provider_delete.clicked.connect(self.delete_profile)
        foot.addWidget(self.provider_delete)
        self.test_button = button("Test connection")
        self.test_button.clicked.connect(self.test_profile)
        foot.addWidget(self.test_button)
        foot.addStretch()
        save = button("Save and use", True)
        save.clicked.connect(self.save_profile)
        foot.addWidget(save)
        self.provider_status = label("", "muted", True)
        self.provider_status.hide()
        below.addWidget(self.provider_status)
        below.addLayout(foot)
        self._profiles_cache = []
        self._profile_id = ""
        self._key_shown_from_vault = False

    def _make_privacy(self):
        page = self.privacy_layout
        page.addLayout(page_heading("Privacy", "What is saved on this computer, and where FlowWriter stays out."))
        self.history_enabled = QCheckBox()
        self.history_enabled.toggled.connect(lambda enabled: self._privacy_set("save_history", enabled))
        self.private_toggle = QCheckBox()
        self.private_toggle.toggled.connect(lambda enabled: self._privacy_set("private_mode", enabled))
        self.privacy_encryption = label("", "muted", True)
        page.addWidget(options_card(
            option_row("Save history and chats", self.privacy_encryption, self.history_enabled),
            option_row("Private mode", "Never save new writing or chats", self.private_toggle)))
        ignore = QVBoxLayout()
        ignore.setSpacing(6)
        ignore.addWidget(label("Ignore windows with these words in the title", "h2"))
        row = QHBoxLayout()
        self.excluded_titles = QLineEdit()
        self.excluded_titles.setAccessibleName("Words in window titles to ignore, separated by commas")
        self.excluded_titles.setPlaceholderText("e.g. Password manager, Banking")
        self.excluded_titles.returnPressed.connect(self.save_exclusions)
        row.addWidget(self.excluded_titles, 1)
        save = button("Save")
        save.clicked.connect(self.save_exclusions)
        row.addWidget(save)
        ignore.addLayout(row)
        ignore.addWidget(label("Separate them with commas. FlowWriter never reads text there. It cannot recognise password boxes in other windows.", "muted", True))
        page.addLayout(ignore)
        saved = QVBoxLayout()
        saved.setSpacing(8)
        saved.addWidget(label("Saved writing", "h2"))
        self.clear_button = button("Delete all")
        self.clear_button.setObjectName("danger")
        self.clear_button.clicked.connect(self.clear_history)
        self.privacy_count = label("", "h3")
        saved.addWidget(options_card(option_row(self.privacy_count, "This cannot be undone", self.clear_button)))
        where = QHBoxLayout()
        where.addWidget(label("Kept in", "muted"))
        where.addWidget(ElideLabel(str(self.store.path), "muted", Qt.ElideMiddle), 1)
        saved.addLayout(where)
        page.addLayout(saved)
        page.addStretch()

    def _make_shortcuts(self):
        page = self.shortcuts_layout
        page.addLayout(page_heading("Shortcuts", "How you open FlowWriter on selected text. Changes are saved straight away."))
        self.drag_choice = SelectField()
        for text, mods in shortcuts.drag_choices():
            self.drag_choice.addItem(text, "+".join(sorted(mods)))
        self.drag_choice.setMinimumWidth(170)
        self.hotkey_edit = QKeySequenceEdit()
        self.hotkey_edit.setMaximumSequenceLength(1)
        self.hotkey_edit.setAccessibleName("Open the command window")
        self.hotkey_edit.setFixedWidth(170)
        self.hotkey_off = button("Turn off")
        self.hotkey_off.setObjectName("textButton")
        self.hotkey_off.clicked.connect(self._turn_hotkey_off)
        keys = QWidget()
        row = QHBoxLayout(keys)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.hotkey_off)
        row.addWidget(self.hotkey_edit)
        self.skip_special = QCheckBox()
        page.addWidget(options_card(
            option_row("Open the wheel", "Hold these keys and drag over text", self.drag_choice),
            option_row("Open the command window", "Click the box and press the keys. Works with or without selected text", keys),
            option_row("Stay out of terminals, file managers and the desktop",
                       "Reading text there could stop a program or copy files", self.skip_special)))
        self.shortcut_status = label("", "muted", True)
        page.addWidget(self.shortcut_status)
        self._shortcut_error = ""
        # Every change is saved as soon as it is made.
        self.hotkey_edit.editingFinished.connect(lambda: self.save_shortcuts(auto=True))
        self.drag_choice.currentIndexChanged.connect(lambda _i: self.save_shortcuts(auto=True))
        self.skip_special.toggled.connect(lambda _on: self.save_shortcuts(auto=True))
        inside = QVBoxLayout()
        inside.setSpacing(8)
        inside.addWidget(label("In FlowWriter", "h2"))
        page.addLayout(inside)
        inside.addWidget(options_card(
            option_row("Replace the selected text", "", keycaps("Ctrl", "Enter")),
            option_row("Run one of the first five actions", "In the command window", keycaps("Ctrl", "1 to 5")),
            option_row("Close", "", keycaps("Esc"))))
        reset = button("Reset to defaults")
        reset.clicked.connect(self.reset_shortcuts)
        page.addWidget(reset, 0, Qt.AlignLeft)
        if sys.platform == "darwin":
            page.addWidget(label("Allow Accessibility access for FlowWriter, or these shortcuts cannot work.", "muted", True))
        page.addStretch()

    def _turn_hotkey_off(self):
        self.hotkey_edit.clear()        # clearing the box does not count as editing it, so save here
        self.save_shortcuts(auto=True)

    def _show_shortcut_hint(self):
        self.shortcut_hint.setText(
            "Your global shortcut is not active. Open Shortcuts to choose another." if self._shortcut_error else "")
        self.shortcut_hint.setVisible(bool(self._shortcut_error))

    def load_shortcuts(self, value=None):
        value = value or shortcuts.load(self.store)
        widgets = (self.drag_choice, self.hotkey_edit, self.skip_special)
        for widget in widgets:
            widget.blockSignals(True)          # filling the form is not a user change
        index = self.drag_choice.findData("+".join(sorted(value.drag)))
        self.drag_choice.setCurrentIndex(max(index, 0))
        self.hotkey_edit.setKeySequence(QKeySequence(value.hotkey))
        self.skip_special.setChecked(value.skip_special_windows)
        for widget in widgets:
            widget.blockSignals(False)
        self._set_shortcut_status(self._shortcut_error or value.describe(), not self._shortcut_error)
        self._show_shortcut_hint()

    def show_shortcut_status(self, text, ok=True):
        """Show the result of applying shortcuts. A failure stays visible until the next successful apply."""
        self._shortcut_error = "" if ok else text
        self._set_shortcut_status(text, ok)
        self._show_shortcut_hint()
        if not ok:
            self.statusBar().showMessage(text, 8000)

    def _set_shortcut_status(self, text, ok):
        self.shortcut_status.setText(text)
        self.shortcut_status.setObjectName("muted" if ok else "error")
        self.shortcut_status.style().polish(self.shortcut_status)

    def save_shortcuts(self, auto=False):
        text = self.hotkey_edit.keySequence().toString(QKeySequence.PortableText)
        try:
            hotkey = shortcuts.validate_hotkey(text) if text else ""
        except ValueError as exc:
            self._set_shortcut_status(str(exc), False)
            MessageBox.warning(self, "Shortcut not saved", str(exc))
            if not auto:
                return
            # An automatic save keeps the other changes and puts the last good key back in the box.
            hotkey = shortcuts.load(self.store).hotkey
            self.hotkey_edit.blockSignals(True)
            self.hotkey_edit.setKeySequence(QKeySequence(hotkey))
            self.hotkey_edit.blockSignals(False)
        value = shortcuts.Shortcuts(
            frozenset(m for m in (self.drag_choice.currentData() or "").split("+") if m),
            hotkey,
            self.skip_special.isChecked(),
        )
        shortcuts.save(self.store, value)
        self.show_shortcut_status(value.describe())
        self.shortcuts_changed.emit()  # the controller may replace the status with a registration error

    def reset_shortcuts(self):
        self.load_shortcuts(shortcuts.Shortcuts())
        self.save_shortcuts()

    def load_privacy(self):
        for item, key in ((self.history_enabled, "save_history"), (self.private_toggle, "private_mode")):
            item.blockSignals(True)
            item.setChecked(self.store.get_pref(key, "true" if key == "save_history" else "false") == "true")
            item.blockSignals(False)
        self.privacy_encryption.setText(
            "Saved text is encrypted and stays on this computer"
            if self.store.cipher else
            "Paused: your system's keychain is not available, so text cannot be encrypted"
        )
        count, chats = self.store.history_count(), len(self.chat.session.listed())
        self.privacy_count.setText(f"{count:,} result{'' if count == 1 else 's'} in History and "
                                   f"{chats:,} chat{'' if chats == 1 else 's'}")
        self.clear_button.setEnabled(count + chats > 0)
        self._show_private_state(self.private_toggle.isChecked())
        if hasattr(self, "home_privacy_status"):
            private = self.private_toggle.isChecked()
            saving = self.history_enabled.isChecked()
            self.home_privacy_status.setText(
                "Private mode is on" if private else
                "History saving is paused" if not saving or not self.store.cipher else
                "Encrypted local history"
            )
            self.home_privacy_detail.setText(
                "New transformations are not saved on this device."
                if private or not saving or not self.store.cipher else
                "Saved writing stays on this device. You choose your AI provider."
            )
        self.excluded_titles.setText(self.store.get_pref("excluded_titles", DEFAULT_EXCLUDED_TITLES))

    def _privacy_set(self, key, enabled):
        self.store.set_pref(key, "true" if enabled else "false")
        self.load_privacy()
        self.privacy_changed.emit()
        if self.pages.currentIndex() == 6:
            self.insights_panel.refresh()

    def _show_private_state(self, on):
        self.private_button.setChecked(on)

    def save_exclusions(self):
        self.store.set_pref("excluded_titles", self.excluded_titles.text().strip())
        MessageBox.information(self, "Exclusions saved", "These window titles will be ignored during selection capture.")

    def toggle_private(self):
        self._privacy_set("private_mode", self.store.get_pref("private_mode") != "true")
        self.load_privacy()

    def clear_history(self):
        answer = MessageBox.question(self, "Delete all saved writing", "Permanently delete everything in History and all your chats?", MessageBox.Yes | MessageBox.No, MessageBox.No)
        if answer != MessageBox.Yes:
            return
        self.store.clear_history()
        self.chat.session.forget_all()
        self.refresh()

    def reload_scratch_actions(self):
        previous = self.scratch_action.currentData()
        self.scratch_action.clear()
        for action in self.store.actions():
            if action.prompt != REPLY_ACTION[1]:        # that one works on a message selected in another app
                self.scratch_action.addItem(action.name, action.id)
        ix = self.scratch_action.findData(previous)
        self.scratch_action.setCurrentIndex(max(ix, 0))

    def submit_scratchpad(self):
        text = self.scratch_input.toPlainText()
        if not text.strip():
            MessageBox.information(self, "No text", "Enter some text to transform first.")
            return
        action_id = self.scratch_action.currentData()
        action = next((a for a in self.store.actions() if a.id == action_id), None)
        if action is None:
            return
        instruction = self.scratch_instruction.text().strip() or action.prompt
        self._set_scratch_state("Working…", "statusWarn")
        self.scratchpad_requested.emit(text, action.name, instruction)

    def copy_scratchpad_result(self):
        text = self.scratch_result.toPlainText()
        if text:
            QApplication.clipboard().setText(text)
            self.scratch_copied.emit(text)

    def scratch_slow(self):
        self._set_scratch_state("The model may be loading…", "statusWarn")

    def scratch_thinking(self):
        if not self.scratch_result.toPlainText():
            self._set_scratch_state("Thinking…", "statusWarn")

    def scratch_progress(self, text):
        self.scratch_result.setPlainText(text)
        bar = self.scratch_result.verticalScrollBar()
        bar.setValue(bar.maximum())  # follow the newest words
        self._set_scratch_state("Writing…", "statusWarn")

    def scratch_complete(self, text, cut=False):
        self.scratch_result.setPlainText(text)
        self._set_scratch_state("May be incomplete" if cut else "Done", "statusWarn" if cut else "statusGood")
        self.scratch_state.setToolTip(CUT_WARNING if cut else "")
        self.scratch_warning.setVisible(cut)
        self.refresh()

    def scratch_error(self, message):
        self._set_scratch_state("Error", "statusError")
        MessageBox.warning(self, "Transformation failed", message)

    def _set_scratch_state(self, text, style):
        self.scratch_warning.hide()
        self.scratch_state.setText(text)
        self.scratch_state.show()
        self.scratch_state.setObjectName(style)
        self.scratch_state.style().unpolish(self.scratch_state)
        self.scratch_state.style().polish(self.scratch_state)

    def load_actions(self):
        self._actions_cache = self.store.actions()
        selected = self._action_id
        rows = []
        for face, title in enumerate(("Front of wheel", "Back of wheel")):
            group = [a for a in self._actions_cache if a.face == face]
            rows.append(Row(f"{title}, {len(group)} of {MAX_ACTIONS_PER_FACE}", heading=True))
            rows += [Row(" ".join(a.name.split()), picture=action_tile(a.name), key=a.id) for a in group]
        self.action_list.blockSignals(True)
        self.action_list.fill(rows)
        if not self.action_list.select(selected) and self.action_list.keys():
            self.action_list.select(self.action_list.keys()[0])
        self.action_list.blockSignals(False)
        self.action_selected()
        self.reload_scratch_actions()

    def _current_action(self):
        """The saved action in the form, or None while a new one is being written."""
        return next((a for a in self._actions_cache if a.id == self._action_id), None)

    def _action_form(self):
        return self.action_name.text(), self.action_prompt.toPlainText(), self.action_face.currentIndex()

    def _action_unsaved(self) -> bool:
        return self._action_form() != self._action_filled

    def _confirm_discard_action(self) -> bool:
        if not self._action_unsaved():
            return True
        name = self.action_name.text().strip() or "this action"
        return MessageBox.question(self, "Unsaved changes", f"Discard the changes you made to {name}?",
                                   MessageBox.Yes | MessageBox.No, MessageBox.No) == MessageBox.Yes

    def _action_picked(self, *_args):
        """The user chose another action; do not silently drop unsaved edits."""
        if self.action_list.current_key() in (None, self._action_id):
            return
        if not self._confirm_discard_action():
            # Go back once this change has finished, or the list would keep the new row highlighted.
            QTimer.singleShot(0, self._reselect_action)
            return
        self.action_selected()

    def _reselect_action(self):
        self.action_list.blockSignals(True)
        if self._action_id is None or not self.action_list.select(self._action_id):
            self.action_list.setCurrentRow(-1)
        self.action_list.blockSignals(False)

    def action_selected(self, *_args):
        self._action_id = self.action_list.current_key()
        item = self._current_action()
        self.action_delete.setEnabled(item is not None)
        if item is None:
            return
        self.action_name.setText(item.name)
        self.action_prompt.setPlainText(item.prompt)
        self.action_face.setCurrentIndex(item.face)
        self.action_note.setVisible(item.id == "built-in-reply")
        self._action_filled = self._action_form()
        tested = RECOMMENDED_PROMPTS.get(item.id)
        saved = self.store.get_pref("previous_prompt:" + item.id)
        self.action_swap.setVisible(bool(tested and (item.prompt != tested or saved)))
        if item.prompt == tested:
            self.action_swap.setText("Restore my instruction")
            self.action_swap.setToolTip("Bring back the instruction you used before.")
        else:
            self.action_swap.setText("Use tested instruction")
            self.action_swap.setToolTip("Switch to FlowWriter's own instruction. Yours is kept, so you can restore it.")

    def swap_instruction(self):
        """Switch a built-in action between the user's instruction and the tested one."""
        item = self._current_action()
        if item is None:
            return
        tested, key = RECOMMENDED_PROMPTS[item.id], "previous_prompt:" + item.id
        name, shown, face = self._action_form()
        if item.prompt == tested:
            if shown != self._action_filled[1] and not self._confirm_discard_action():
                return
            prompt = self.store.get_pref(key)
        else:
            prompt = tested
            # Keep what the editor shows, so edits that were not saved yet are not lost either.
            self.store.set_pref(key, shown.strip() or item.prompt)
        self.store.save_action(replace(item, prompt=prompt))
        self.load_actions()
        self.action_name.setText(name)              # only the instruction was switched; these may not be saved yet
        self.action_face.setCurrentIndex(face)
        self.action_changed.emit()

    def new_action(self):
        if not self._confirm_discard_action():
            return
        self._action_id = None
        self._reselect_action()
        self.action_delete.setEnabled(False)
        self.action_note.hide()
        self.action_swap.hide()
        self.action_name.clear()
        self.action_prompt.clear()
        self.action_face.setCurrentIndex(0)
        self._action_filled = self._action_form()
        self.action_name.setFocus()

    def save_action(self):
        name = self.action_name.text().strip()
        prompt = self.action_prompt.toPlainText().strip()
        if not name or not prompt:
            MessageBox.warning(self, "Invalid action", "Action name and instruction are required.")
            return
        old = self._current_action()
        action_id = old.id if old else make_id()
        face = self.action_face.currentIndex()
        count = len([a for a in self.store.actions() if a.face == face and a.id != action_id])
        if count >= MAX_ACTIONS_PER_FACE:
            MessageBox.warning(self, "Action limit", f"Each side of the wheel holds {MAX_ACTIONS_PER_FACE} actions. Move or delete another action first.")
            return
        position = old.position if old and old.face == face else count
        self.store.save_action(Action(action_id, name, prompt, face, position))
        self._action_id = action_id
        self.load_actions()
        self.action_changed.emit()

    def delete_action(self):
        item = self._current_action()
        if item is None:
            return
        if MessageBox.question(self, "Delete action", f"Delete '{item.name}'?", MessageBox.Yes | MessageBox.No, MessageBox.No) != MessageBox.Yes:
            return
        self.store.delete_action(item.id)
        self.load_actions()
        self.action_changed.emit()

    def load_profiles(self):
        self._profiles_cache = self.store.profiles()
        active = self.store.get_pref("active_profile")
        self.provider_list.blockSignals(True)
        self.provider_list.fill([Row(p.name, "In use" if p.id == active else "Not in use", hint="on" if p.id == active else "", key=p.id)
                                 for p in self._profiles_cache])
        if not self.provider_list.select(self._profile_id or active) and self._profiles_cache:
            self.provider_list.select(self._profiles_cache[0].id)
        self.provider_list.blockSignals(False)
        self.profile_selected()

    def _mark_provider_dirty(self, *_):
        self._provider_dirty = True

    def _confirm_discard(self) -> bool:
        if not self._provider_dirty:
            return True
        return MessageBox.question(
            self, "Unsaved changes", "Discard the changes you made to this provider?",
            MessageBox.Yes | MessageBox.No, MessageBox.No) == MessageBox.Yes

    def _provider_picked(self, *_args):
        """The user chose another saved provider; do not silently drop unsaved edits."""
        if self.provider_list.current_key() is None:
            return
        if not self._confirm_discard():
            # Go back once this change has finished, or the list would keep the new row highlighted.
            QTimer.singleShot(0, self._reselect_provider)
            return
        self.profile_selected()

    def _reselect_provider(self):
        self.provider_list.blockSignals(True)
        self.provider_list.select(self._profile_id)
        self.provider_list.blockSignals(False)

    def _show_provider_status(self, text):
        self.provider_status.setText(text)
        self.provider_status.setVisible(bool(text))

    def _show_key_toggled(self, checked):
        self.provider_key.setEchoMode(QLineEdit.Normal if checked else QLineEdit.Password)
        if checked and not self.provider_key.text() and self._profile_id:
            # The saved key is read only when the user asks to see it.
            self.provider_key.setText(self.vault.get("provider-" + self._profile_id))
            self._key_shown_from_vault = True
        elif not checked and self._key_shown_from_vault:
            self.provider_key.clear()
            self._key_shown_from_vault = False

    def _refresh_key_controls(self):
        saved = bool(self._profile_id and self.vault.get("provider-" + self._profile_id))
        self.provider_key.setPlaceholderText(
            "A key is saved in the keychain. Leave empty to keep it." if saved
            else "Leave empty for most local models")
        self.remove_key_button.setVisible(saved)

    def remove_saved_key(self):
        if not self._profile_id:
            return
        if MessageBox.question(self, "Remove saved key", "Remove the saved API key for this provider?",
                               MessageBox.Yes | MessageBox.No, MessageBox.No) != MessageBox.Yes:
            return
        self.vault.remove("provider-" + self._profile_id)
        self.provider_key.clear()
        self._key_shown_from_vault = False
        self._refresh_key_controls()
        self.provider_changed.emit(self._profile_id)
        self._show_provider_status("Saved key removed.")

    def profile_selected(self):
        """Fill the form with the selected provider. This does not start using it; Save and use does."""
        key = self.provider_list.current_key()
        p = next((p for p in self._profiles_cache if p.id == key), None)
        if p is None:
            return
        self._profile_id = p.id
        self.provider_name.setText(p.name)
        self.provider_url.setText(p.base_url)
        self.provider_model.setText(p.model)
        for box in (self.provider_name, self.provider_url, self.provider_model):
            box.setCursorPosition(0)       # a long address shows its start
        self.provider_key.clear()          # the saved key stays in the keychain until asked for
        self._key_shown_from_vault = False
        self.provider_show_key.blockSignals(True)
        self.provider_show_key.setChecked(False)
        self.provider_show_key.blockSignals(False)
        self.provider_key.setEchoMode(QLineEdit.Password)
        self.provider_stream.setChecked(p.stream)
        self.provider_keep_alive.setChecked(p.keep_alive)
        self._show_keep_alive_status()
        self._refresh_key_controls()
        self._provider_dirty = False
        self.provider_delete.setEnabled(True)
        self._show_provider_status("")

    def new_profile(self):
        if not self._confirm_discard():
            return
        self._profile_id = ""
        self.provider_list.blockSignals(True)
        self.provider_list.setCurrentRow(-1)
        self.provider_list.blockSignals(False)
        self.provider_delete.setEnabled(False)
        self.provider_name.clear()
        self.provider_url.clear()
        self.provider_model.clear()
        self.provider_key.clear()
        self._key_shown_from_vault = False
        self.provider_stream.setChecked(True)
        self.provider_keep_alive.setChecked(False)
        self._show_keep_alive_status()
        self._refresh_key_controls()
        self._provider_dirty = False
        self._show_provider_status("")
        self.provider_name.setFocus()

    def _form_profile(self):
        name = self.provider_name.text().strip()
        model = self.provider_model.text().strip()
        if not name or not model:
            raise ValueError("Enter a provider name and a model identifier.")
        return Provider(
            self._profile_id or make_id(), name, normalized_base_url(self.provider_url.text()), model,
            self.provider_stream.isChecked(), self.provider_keep_alive.isChecked(),
        )

    def set_keep_alive_status(self, profile_id: str, message: str) -> None:
        if message:
            self._keep_alive_status[profile_id] = message
        else:
            self._keep_alive_status.pop(profile_id, None)
        if self._profile_id == profile_id:
            self._show_keep_alive_status()

    def _show_keep_alive_status(self) -> None:
        message = self._keep_alive_status.get(self._profile_id, "") if self.provider_keep_alive.isChecked() else ""
        self.keep_alive_status.setText(message)
        self.keep_alive_status.setVisible(bool(message))

    def save_profile(self):
        try:
            p = self._form_profile()
            from .domain import permits_key_transport
            typed = self.provider_key.text().strip()
            key = typed or (self.vault.get("provider-" + p.id) if self._profile_id else "")
            if key and not permits_key_transport(p.base_url):
                raise ValueError("API keys require HTTPS or a localhost URL. Keyless LAN models may use HTTP.")
            persisted = True
            if typed:  # an empty box keeps the saved key; use Remove saved key to delete it
                persisted = self.vault.put("provider-" + p.id, typed)
            self.store.save_profile(p)
            self.store.set_pref("active_profile", p.id)
            self._profile_id = p.id
            self._provider_dirty = False
            self.load_profiles()
            self.provider_changed.emit(p.id)
            self._show_provider_status("Saved and in use." + (" API key is session-only (keychain unavailable)." if typed and not persisted else ""))
        except ValueError as exc:
            MessageBox.warning(self, "Invalid configuration", str(exc))

    def delete_profile(self):
        if not self._profile_id:
            return
        if MessageBox.question(self, "Delete provider", "Remove this provider and its saved key?", MessageBox.Yes | MessageBox.No, MessageBox.No) != MessageBox.Yes:
            return
        try:
            self.store.delete_profile(self._profile_id)
        except ValueError as exc:
            MessageBox.warning(self, "Cannot delete", str(exc))
            return
        removed_id = self._profile_id
        self.vault.remove("provider-" + removed_id)
        self._profile_id = ""
        self._provider_dirty = False
        self.load_profiles()
        self.provider_changed.emit(removed_id)

    def test_profile(self):
        try:
            p = self._form_profile()
            key = self.provider_key.text().strip() or (self.vault.get("provider-" + self._profile_id) if self._profile_id else "")
            self._show_provider_status("Testing connection...")
            self.test_button.setEnabled(False)
            self.provider_test_requested.emit(p, key)
        except ValueError as exc:
            MessageBox.warning(self, "Invalid configuration", str(exc))

    def test_finished(self, message, ok):
        self.test_button.setEnabled(True)
        self._show_provider_status(message)
        if not ok:
            MessageBox.warning(self, "Connection test failed", message)

    def _update_date(self) -> bool:
        text = f"{datetime.now():%A} {datetime.now().day} {datetime.now():%B}"
        changed = text != self.home_date.text()
        if changed:
            self.home_date.setText(text)
        return changed

    def _tick(self):
        if self._update_date():  # midnight passed: relabel rows ("Today" -> "Yesterday") and the chart
            self.refresh()

    def refresh(self):
        self.load_privacy()
        self._update_date()
        stats = self.store.stats()
        for k, widget in self.metric_labels.items():
            widget.setText(f"{stats[k]:,}")
        self._load_recent()
        counts = self.store.daily_counts(7)  # timestamps only: nothing is decrypted for the chart
        today = datetime.now().astimezone().date()
        self.activity_chart.set_series([counts.get(today - timedelta(days=d), 0) for d in range(6, -1, -1)])
        # History is read only while it is on screen; navigating to it refreshes it.
        if self.pages.currentIndex() == 1:
            self.refresh_history()
        if self.pages.currentIndex() == 6:
            self.insights_panel.refresh()

    def _recent_room(self) -> int:
        return max(self.RECENT_MIN, min((self.height() - 340) // 54, self.RECENT_MAX))

    def _load_recent(self):
        """The newest results. Everything older is one click away in History."""
        self._recent_count = self._recent_room()
        records = self.store.history_page(limit=self._recent_count)
        self._clear_layout(self.home_recent)
        for i, r in enumerate(records):
            if i:
                self.home_recent.addWidget(divider())
            entry = RecentEntry(r)
            entry.opened.connect(lambda row=r: self.open_in_history(row))
            entry.copied.connect(lambda row=r: QApplication.clipboard().setText(row["output_text"]))
            self.home_recent.addWidget(entry)
        self.home_empty.setVisible(not records)
        self.see_all.setVisible(bool(records))

    @staticmethod
    def _clear_layout(layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                MainWindow._clear_layout(item.layout())

    # -- history: numbered pages, filters in SQL, text search on a background thread ------
    def _history_filters(self):
        query = self.history_search.text().strip() if hasattr(self, "history_search") else ""
        status = (self.history_filter.currentData() or "All") if hasattr(self, "history_filter") else "All"
        return query, status

    def _history_query_changed(self):
        self._history_page = 0
        self.refresh_history()

    def refresh_history(self):
        if not hasattr(self, "history_search"):
            return
        query, status = self._history_filters()
        self._search_cancel.set()  # stop an older scan that is still running
        if not query:
            self._history_ids = None
            self._show_history_page()
            return
        self._history_token += 1
        token, cancel = self._history_token, threading.Event()
        self._search_cancel = cancel
        self.history_count.setText("Searching…")

        def work():
            try:
                ids = self.store.search_history_ids(
                    query, status, cancel, lambda done, total: self.search_events.progress.emit(token, done, total))
            except Exception:  # the store may have closed while quitting
                ids = None
            self.search_events.found.emit(token, ids)

        threading.Thread(target=work, name="flowwriter-history-search", daemon=True).start()

    def _search_progress(self, token, done, total):
        if token == self._history_token and total:
            self.history_count.setText(f"Searching… {done:,} of {total:,} entries")

    def _search_found(self, token, ids):
        if token != self._history_token or ids is None:
            return
        self._history_ids = ids
        self._show_history_page()

    def go_to_history_page(self, page):
        self._history_page = max(0, int(page))
        self._history_selected = None       # start at the top of the new page
        self._show_history_page()

    def open_in_history(self, record):
        """Show one of the newest results in History, whatever was searched for there before."""
        for control in (self.history_search, self.history_filter):
            control.blockSignals(True)
        self.history_search.clear()
        self.history_filter.setCurrentIndex(0)
        for control in (self.history_search, self.history_filter):
            control.blockSignals(False)
        self._history_page = 0
        self.navigate(1)
        self.history_list.select(record["id"])
        self._open_history_pane()
        self.history_list.setFocus()

    def _show_history_page(self):
        size = self.HISTORY_PAGE_SIZE
        _query, status = self._history_filters()
        searching = self._history_ids is not None
        total = len(self._history_ids) if searching else self.store.history_count(status)
        page_count = max(1, -(-total // size))
        self._history_page = min(self._history_page, page_count - 1)
        start = self._history_page * size
        if searching:
            records = self.store.history_rows(self._history_ids[start:start + size])
        else:
            records = self.store.history_page(limit=size, offset=start, status=status) if total else []
        self._render_history(records, total, page_count)

    def _render_history(self, records, total, page_count):
        searching = self._history_ids is not None
        _query, status = self._history_filters()
        text = f"{total:,} {'matching' if searching or status != 'All' else 'saved'} item{'' if total == 1 else 's'}"
        self.history_count.setText(text + (f", page {self._history_page + 1:,} of {page_count:,}" if page_count > 1 else ""))
        for control, usable in ((self.history_newer, self._history_page > 0),
                                (self.history_older, self._history_page < page_count - 1)):
            control.setVisible(page_count > 1)
            control.setEnabled(usable)
        self.history_empty.setText("Nothing matches. Try another word or status." if searching or status != "All" else
                                   "Nothing saved yet. Your results will appear here.")
        self.history_empty.setVisible(not records)
        self.history_list.setVisible(bool(records))
        rows, day = [], ""
        for record in records:
            if (new_day := day_text(record["created_at"])) != day:
                day = new_day
                rows.append(Row(day, heading=True))
            words = " ".join((record["output_text"] or record["input_text"])[:400].split())
            rows.append(Row(words, picture=action_tile(record["action"]), hint=clock_text(record["created_at"]), key=record["id"]))
        self._history_records = {record["id"]: record for record in records}
        keys, before = self.history_list.keys(), self._history_selected
        selected = before
        if self._history_open and records and selected not in self._history_records:
            # A deleted entry: take the one that moved into its place. Otherwise start at the top.
            place = keys.index(before) if before in keys else 0
            selected = records[min(place, len(records) - 1)]["id"]
        position = self.history_list.verticalScrollBar().value()
        self.history_list.blockSignals(True)
        self.history_list.fill(rows)
        self.history_list.select(selected)
        if before in self._history_records and before in keys:
            self.history_list.verticalScrollBar().setValue(position)
        elif rows and selected in (None, records[0]["id"]):
            self.history_list.scrollToTop()
        self.history_list.blockSignals(False)
        self._history_row_changed()

    def _history_row_changed(self, *_args):
        self._history_selected = self.history_list.current_key()
        if self._history_open:
            self.history_detail.show_record(self._history_records.get(self._history_selected))
            if self._history_selected is None:              # nothing matches the search
                self.history_detail.hide()
            elif self.history_detail.isHidden():
                self.history_panes.place(self.history_panes.width() * .42)
                self.history_detail.show()

    def toggle_favorite(self, record):
        self.store.favorite(record["id"], not record["is_favorite"])
        self.refresh()

    def delete_history_row(self, record):
        if MessageBox.question(self, "Delete entry", "Delete this history entry?", MessageBox.Yes | MessageBox.No, MessageBox.No) == MessageBox.Yes:
            self.store.delete_history(record["id"])
            self.refresh()

    def reuse_history(self, record):
        """Put an earlier text back in the Scratchpad with the same action."""
        if record["instruction"].startswith(REPLY_NOTE):        # a reply is about a message, so it goes to Chat
            self.open_chat([Message("source", record["input_text"], record["source_app"])], style="email")
            return
        self.navigate(2)
        self.scratch_input.setPlainText(record["input_text"])
        index = self.scratch_action.findText(record["action"])
        if index >= 0:
            self.scratch_action.setCurrentIndex(index)
        # The box replaces the action's own instruction, so fill it only when there is no such action.
        self.scratch_instruction.setText("" if index >= 0 else record["instruction"])
        self.scratch_input.setFocus()

    def closeEvent(self, event):
        # Windows asks every window to close when it shuts down or signs out. Refusing
        # would make it wait for this app, so let that close through.
        app = QGuiApplication.instance()
        if app is not None and app.isSavingSession():
            event.accept()
            return
        # Otherwise remain available in the system tray.
        self.hide()
        event.ignore()
