"""Native premium desktop dashboard, reusable action library and local history."""
from __future__ import annotations
from dataclasses import replace
from datetime import datetime, timedelta
import threading

from PySide6.QtCore import Qt, QRectF, Signal, QSize, QTimer, QObject
from PySide6.QtGui import QPainter, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QFrame, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
    QScrollArea, QTextEdit, QLineEdit, QListWidget,
    QCheckBox, QStackedWidget, QSplitter, QKeySequenceEdit,
    QPlainTextEdit, QApplication, QBoxLayout,
)
from . import shortcuts
from .domain import (Action, Provider, DEFAULT_EXCLUDED_TITLES, MAX_ACTIONS_PER_FACE, RECOMMENDED_PROMPTS,
                     make_id, normalized_base_url)
from .labels import METRIC_CAPTIONS, STATUS_ORDER, status_label, when
from .theme import theme
from .icons import icon, app_icon, action_tile
from .dashboard_widgets import (ElideLabel, HeroCard, IconView, RecentEntry, ReadableText, SelectField,
                                SelectionDelegate, Pager, SoftScrollArea, button, divider, icon_button, label, surface)
from .insights_ui import InsightsPanel
from .dialogs import ThemedDialog, MessageBox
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


def section_heading(title, sub=None):
    box = QVBoxLayout()
    box.setSpacing(3)
    box.addWidget(label(title, "h1"))
    if sub:
        box.addWidget(label(sub, "muted", True))
    return box


def truncated(text, size=185):
    text = " ".join((text or "").split())
    return text[:size] + ("..." if len(text) > size else "")


time_text = when  # one date format everywhere (see labels.py)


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


class HistoryDialog(ThemedDialog):
    def __init__(self, record, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Transformation details")
        self.resize(850, 610)
        self.record = record
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 22, 24, 22)
        main.setSpacing(15)
        header = QHBoxLayout()
        header.addWidget(ElideLabel(record["action"], "h2"), 1)
        header.addWidget(label(status_label(record["status"]), "chip"))
        main.addLayout(header)
        main.addWidget(ElideLabel(f"{time_text(record['created_at'])}, {record['provider_name']}, {record['model']}", "muted"))
        parts = QSplitter(Qt.Horizontal)
        for title, text in (("Original", record["input_text"]), ("Result", record["output_text"])):
            box = QWidget()
            layout = QVBoxLayout(box)
            layout.setContentsMargins(1, 1, 1, 1)
            layout.addWidget(label(title, "fieldLabel"))
            edit = QPlainTextEdit()
            edit.setReadOnly(True)
            edit.setPlainText(text)
            layout.addWidget(edit, 1)
            parts.addWidget(box)
        main.addWidget(parts, 1)
        main.addWidget(label("Instruction: " + truncated(record["instruction"], 400), "muted", True))
        foot = QHBoxLayout()
        copy_btn = button("Copy transformed text", icon_name="copy")
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(record["output_text"]))
        foot.addWidget(copy_btn)
        foot.addStretch()
        close_btn = button("Close", primary=True)
        close_btn.clicked.connect(self.accept)
        foot.addWidget(close_btn)
        main.addLayout(foot)


class MainWindow(QMainWindow):
    RECENT_MIN, RECENT_MAX = 5, 10    # rows on Home; a taller window shows more
    RAIL_WIDTH = 272
    ACTION_ROW = 38
    scratchpad_requested = Signal(str, str, str)
    scratch_copied = Signal(str)
    provider_test_requested = Signal(object, str)
    action_changed = Signal()
    provider_changed = Signal(str)
    privacy_changed = Signal()
    shortcuts_changed = Signal()
    HISTORY_PAGE_SIZE = 10

    def __init__(self, store, vault):
        super().__init__()
        self.store, self.vault = store, vault
        self._provider_dirty = False
        self._keep_alive_status: dict[str, str] = {}
        self._history_page = 0
        self._history_ids = None          # ids of a text search, or None when browsing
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
                           "Personalization"]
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
        self._make_home()
        self._make_history()
        self._make_scratchpad()
        self._make_actions()
        self._make_providers()
        self._make_privacy()
        self._make_shortcuts()
        self.personal_layout.addLayout(section_heading("Personalization", "Changes apply straight away."))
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
        self.nav_icons = {0: "home", 2: "edit", 1: "history", 6: "insights",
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
        self.private_button.setToolTip("While this is on, new results are not saved to History.")
        self.private_button.clicked.connect(self.toggle_private)
        private_row = QHBoxLayout()
        private_row.setContentsMargins(10, 4, 6, 0)
        private_row.addWidget(self.private_button)
        layout.addLayout(private_row)
        parent.addWidget(sidebar)

    def navigate(self, index):
        self.pages.setCurrentIndex(index)
        self.nav_buttons[index].setFocus(Qt.OtherFocusReason)
        for i, btn in enumerate(self.nav_buttons):
            btn.setChecked(i == index)
            btn.setObjectName("navActive" if i == index else "navButton")
            btn.setIcon(icon(self.nav_icons[i], "ink" if i == index else "mut", "fill" if i == index else "regular"))
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if index in (0, 1):
            self.refresh()
        if index == 3:
            self.load_actions()
        if index == 4 and not self._provider_dirty:
            self.load_profiles()  # never throw away edits that are not saved yet
        if index == 5:
            self.load_privacy()
        if index == 6:
            self.insights_panel.refresh()
        if index == 7:
            self.load_shortcuts()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "home_columns"):
            self._adapt_home()
        if hasattr(self, "action_columns"):
            compact = self.width() < 1000
            self.action_columns.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight)
            self._fit_action_list()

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
        text.addWidget(self.start_writing, 0, Qt.AlignLeft)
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
        self.history_layout.addLayout(section_heading("History", "Find, revisit and reuse your past writing."))
        toolbar = QHBoxLayout()
        self.history_search = QLineEdit()
        self.history_search.setPlaceholderText("Search text, actions, models...")
        self.history_search.addAction(icon("search", "mut"), QLineEdit.LeadingPosition)
        self.history_search.setClearButtonEnabled(True)
        self._history_search_timer = QTimer(self)
        self._history_search_timer.setSingleShot(True)
        self._history_search_timer.setInterval(250)
        self._history_search_timer.timeout.connect(self._history_query_changed)
        self.history_search.textChanged.connect(lambda _value: self._history_search_timer.start())
        toolbar.addWidget(self.history_search, 1)
        self.history_filter = SelectField()
        self.history_filter.addItem("All statuses", "All")
        for key in STATUS_ORDER:
            self.history_filter.addItem(status_label(key), key)
        self.history_filter.setAccessibleName("Filter by status")
        self.history_filter.currentIndexChanged.connect(lambda _index: self._history_query_changed())
        toolbar.addWidget(self.history_filter)
        self.history_layout.addLayout(toolbar)
        self.history_count = label("", "muted")
        self.history_layout.addWidget(self.history_count)
        self.history_cards = QVBoxLayout()
        self.history_cards.setSpacing(12)
        self.history_layout.addLayout(self.history_cards)
        self.history_pager = Pager()
        self.history_pager.page_requested.connect(self.go_to_history_page)
        self.history_layout.addWidget(self.history_pager)
        self.history_layout.addStretch()

    def _make_scratchpad(self):
        self.scratch_layout.addLayout(section_heading("Scratchpad", "Transform text without leaving your writing workspace."))
        top, v = surface(22)
        row = QHBoxLayout()
        row.addWidget(label("Action", "h3"))
        self.scratch_action = SelectField()
        self.scratch_action.setMinimumWidth(220)
        row.addWidget(self.scratch_action)
        row.addStretch()
        v.addLayout(row)
        v.addWidget(label("Original text", "fieldLabel"))
        self.scratch_input = QTextEdit()
        self.scratch_input.setPlaceholderText("Paste or type the text you want to transform...")
        self.scratch_input.setMinimumHeight(165)
        v.addWidget(self.scratch_input)
        v.addWidget(label("Custom instruction (optional; replaces preset instruction)", "fieldLabel"))
        self.scratch_instruction = QLineEdit()
        self.scratch_instruction.setPlaceholderText("e.g. Make this more concise and formal")
        v.addWidget(self.scratch_instruction)
        go = button("Transform text", True, icon_name="sparkles")
        go.setMinimumHeight(43)
        go.clicked.connect(self.submit_scratchpad)
        v.addWidget(go)
        self.scratch_layout.addWidget(top)
        result, v = surface(22)
        title_row = QHBoxLayout()
        title_row.addWidget(label("AI result", "h2"))
        title_row.addStretch()
        self.scratch_state = label("Ready", "statusGood")
        title_row.addWidget(self.scratch_state)
        v.addLayout(title_row)
        self.scratch_result = QTextEdit()
        self.scratch_result.setPlaceholderText("Your transformed text will appear here. You can edit it before copying.")
        self.scratch_result.setMinimumHeight(200)
        v.addWidget(self.scratch_result)
        b = QHBoxLayout()
        copy = button("Copy result", icon_name="copy")
        copy.clicked.connect(self.copy_scratchpad_result)
        b.addWidget(copy)
        use = button("Use result as input", icon_name="reuse")
        use.clicked.connect(lambda: self.scratch_input.setPlainText(self.scratch_result.toPlainText()))
        b.addWidget(use)
        b.addStretch()
        v.addLayout(b)
        self.scratch_layout.addWidget(result)
        self.scratch_layout.addStretch()
        self.reload_scratch_actions()

    def _make_actions(self):
        self.actions_layout.addLayout(section_heading("Actions", "The tools on your wheel and what each one tells the model."))
        card, v = surface(22)
        row = QBoxLayout(QBoxLayout.LeftToRight)
        self.action_columns = row
        self.action_list = QListWidget()
        self.action_list.setItemDelegate(SelectionDelegate(self.action_list))
        self.action_list.setMinimumWidth(220)
        self.action_list.setIconSize(QSize(26, 26))
        self.action_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.action_list.currentRowChanged.connect(self.action_selected)
        row.addWidget(self.action_list, 2, Qt.AlignTop)
        right = QVBoxLayout()
        right.addWidget(label("Action name", "fieldLabel"))
        self.action_name = QLineEdit()
        right.addWidget(self.action_name)
        prompt_row = QHBoxLayout()
        prompt_row.addWidget(label("Instruction", "fieldLabel"))
        prompt_row.addStretch()
        self.action_swap = button("Use tested instruction")
        self.action_swap.clicked.connect(self.swap_instruction)
        self.action_swap.hide()
        prompt_row.addWidget(self.action_swap)
        right.addLayout(prompt_row)
        self.action_prompt = QTextEdit()
        self.action_prompt.setMinimumHeight(260)
        right.addWidget(self.action_prompt)
        right.addWidget(label("Side of the wheel", "fieldLabel"))
        self.action_face = SelectField()
        self.action_face.addItems(["Front", "Back"])
        right.addWidget(self.action_face)
        foot = QHBoxLayout()
        new = button("New action", icon_name="plus")
        new.clicked.connect(self.new_action)
        foot.addWidget(new)
        delete = button("Delete", icon_name="trash")
        delete.clicked.connect(self.delete_action)
        foot.addWidget(delete)
        foot.addStretch()
        save = button("Save action", True, icon_name="check")
        save.clicked.connect(self.save_action)
        foot.addWidget(save)
        right.addLayout(foot)
        row.addLayout(right, 5)
        v.addLayout(row)
        v.addWidget(label("Every action uses the active model. Scroll on the wheel to switch between its front and back.", "muted", True))
        self.actions_layout.addWidget(card)
        self.actions_layout.addStretch()
        self._actions_cache = []

    def _make_providers(self):
        self.providers_layout.addLayout(section_heading("Models", "Bring any OpenAI-compatible API endpoint or a local model, such as Ollama."))
        card, v = surface(22)
        row = QHBoxLayout()
        row.addWidget(label("Saved provider", "h3"))
        self.provider_picker = SelectField()
        self.provider_picker.setMinimumWidth(240)
        self.provider_picker.setAccessibleName("Saved provider")
        self.provider_picker.currentIndexChanged.connect(self._provider_picked)
        row.addWidget(self.provider_picker)
        row.addStretch()
        new = button("Add provider", icon_name="plus")
        new.clicked.connect(self.new_profile)
        row.addWidget(new)
        v.addLayout(row)
        v.addSpacing(8)
        v.addWidget(label("Provider name", "fieldLabel"))
        self.provider_name = QLineEdit()
        v.addWidget(self.provider_name)
        v.addWidget(label("OpenAI-compatible API base URL", "fieldLabel"))
        self.provider_url = QLineEdit()
        self.provider_url.setPlaceholderText("https://api.example.com/v1")
        v.addWidget(self.provider_url)
        v.addWidget(label("Model identifier", "fieldLabel"))
        self.provider_model = QLineEdit()
        self.provider_model.setPlaceholderText("Any model ID your endpoint accepts")
        v.addWidget(self.provider_model)
        v.addWidget(label("API key (if required)", "fieldLabel"))
        keyrow = QHBoxLayout()
        self.provider_key = QLineEdit()
        self.provider_key.setEchoMode(QLineEdit.Password)
        self.provider_key.setPlaceholderText("Stored in the operating system keychain")
        keyrow.addWidget(self.provider_key, 1)
        self.provider_show_key = QCheckBox("Show")
        self.provider_show_key.toggled.connect(self._show_key_toggled)
        keyrow.addWidget(self.provider_show_key)
        self.remove_key_button = button("Remove saved key", icon_name="trash")
        self.remove_key_button.clicked.connect(self.remove_saved_key)
        keyrow.addWidget(self.remove_key_button)
        v.addLayout(keyrow)
        self.provider_stream = QCheckBox("Show the reply as it is written (streaming)")
        self.provider_stream.setChecked(True)
        v.addWidget(self.provider_stream)
        self.provider_keep_alive = QCheckBox("Keep model warm in the background")
        self.provider_keep_alive.setToolTip(
            "Sends a small test request about every two minutes while FlowWriter runs. "
            "Hosted providers may charge for these requests."
        )
        v.addWidget(self.provider_keep_alive)
        self.keep_alive_status = label("", "muted", True)
        self.keep_alive_status.hide()
        v.addWidget(self.keep_alive_status)
        v.addWidget(label("Keys are never stored in SQLite. HTTP endpoints on the LAN support keyless local models; API keys require HTTPS or localhost.", "muted", True))
        for edit in (self.provider_name, self.provider_url, self.provider_model, self.provider_key):
            edit.textEdited.connect(self._mark_provider_dirty)
        self.provider_stream.clicked.connect(self._mark_provider_dirty)
        self.provider_keep_alive.clicked.connect(self._mark_provider_dirty)
        self.provider_keep_alive.toggled.connect(self._show_keep_alive_status)
        foot = QHBoxLayout()
        self.test_button = button("Test connection", icon_name="test")
        self.test_button.clicked.connect(self.test_profile)
        foot.addWidget(self.test_button)
        delete = button("Delete provider", icon_name="trash")
        delete.clicked.connect(self.delete_profile)
        foot.addWidget(delete)
        foot.addStretch()
        save = button("Save and activate", True, icon_name="check")
        save.clicked.connect(self.save_profile)
        foot.addWidget(save)
        v.addLayout(foot)
        self.provider_status = label("", "muted", True)
        v.addWidget(self.provider_status)
        self.providers_layout.addWidget(card)
        self.providers_layout.addStretch()
        self._profiles_cache = []
        self._profile_id = ""
        self._key_shown_from_vault = False

    def _make_privacy(self):
        self.privacy_layout.addLayout(section_heading("Privacy", "You control what is stored and when the assistant is active."))
        card, v = surface(23)
        v.addWidget(label("Local history", "h2"))
        self.history_enabled = QCheckBox("Save transformation history")
        self.history_enabled.toggled.connect(lambda enabled: self._privacy_set("save_history", enabled))
        v.addWidget(self.history_enabled)
        self.private_toggle = QCheckBox("Private mode: never save new transformations")
        self.private_toggle.toggled.connect(lambda enabled: self._privacy_set("private_mode", enabled))
        v.addWidget(self.private_toggle)
        self.privacy_encryption = label("", "muted", True)
        v.addWidget(self.privacy_encryption)
        v.addWidget(label("Excluded window titles (comma-separated)", "fieldLabel"))
        exclude_row = QHBoxLayout()
        self.excluded_titles = QLineEdit()
        self.excluded_titles.setPlaceholderText("e.g. Password manager, Banking Portal")
        exclude_row.addWidget(self.excluded_titles, 1)
        save_excludes = button("Save exclusions")
        save_excludes.clicked.connect(self.save_exclusions)
        exclude_row.addWidget(save_excludes)
        v.addLayout(exclude_row)
        v.addWidget(label("Selection capture is skipped when a source window title contains one of these phrases. Common password managers are listed until you change this. It is not a guarantee against sensitive fields in other apps.", "muted", True))
        v.addWidget(label("Storage location", "fieldLabel"))
        v.addWidget(ElideLabel(str(self.store.path), "muted", Qt.ElideMiddle))
        self.privacy_layout.addWidget(card)
        delete_card, p = surface(23)
        p.addWidget(label("Delete history", "h2"))
        p.addWidget(label("Remove all saved transformations on this device. This action cannot be undone.", "muted", True))
        clear = button("Delete all history", icon_name="trash")
        clear.clicked.connect(self.clear_history)
        p.addWidget(clear, 0, Qt.AlignLeft)
        self.privacy_layout.addWidget(delete_card)
        self.privacy_layout.addStretch()

    def _make_shortcuts(self):
        self.shortcuts_layout.addLayout(section_heading("Shortcuts", "Choose how you open the action wheel and the command window."))
        card, v = surface(23)
        v.addWidget(label("Action wheel", "h2"))
        v.addWidget(label("Hold keys and drag-select text", "fieldLabel"))
        self.drag_choice = SelectField()
        self.drag_choice.setAccessibleName("Hold keys and drag-select text")
        for text, mods in shortcuts.drag_choices():
            self.drag_choice.addItem(text, "+".join(sorted(mods)))
        self.drag_choice.setMaximumWidth(260)
        v.addWidget(self.drag_choice)
        v.addWidget(label("Pick keys other apps do not use with the mouse. Alt + drag selects columns in many editors.", "muted", True))
        v.addSpacing(10)
        v.addWidget(label("Command window", "h2"))
        v.addWidget(label("Global shortcut, with or without selected text", "fieldLabel"))
        row = QHBoxLayout()
        self.hotkey_edit = QKeySequenceEdit()
        self.hotkey_edit.setMaximumSequenceLength(1)
        self.hotkey_edit.setAccessibleName("Global shortcut")
        self.hotkey_edit.setMaximumWidth(260)
        row.addWidget(self.hotkey_edit)
        turn_off = button("Turn off")
        turn_off.clicked.connect(self.hotkey_edit.clear)
        row.addWidget(turn_off)
        row.addStretch()
        v.addLayout(row)
        v.addWidget(label("Click the box, then press the keys you want. Use two modifier keys (for example Ctrl + Alt) with a letter, number or Space, or one modifier with an F key.", "muted", True))
        v.addSpacing(6)
        self.skip_special = QCheckBox("Do not read text in terminals, file managers or on the desktop")
        v.addWidget(self.skip_special)
        self._shortcut_error = ""
        # Every change is saved as soon as it is made, so nothing is lost by forgetting "Save shortcuts".
        self.hotkey_edit.editingFinished.connect(lambda: self.save_shortcuts(auto=True))
        self.drag_choice.currentIndexChanged.connect(lambda _i: self.save_shortcuts(auto=True))
        self.skip_special.toggled.connect(lambda _on: self.save_shortcuts(auto=True))
        v.addWidget(label("The app copies your selection with Ctrl + C (Cmd + C on a Mac). In a terminal that stops the running program, and in a file manager it copies files.", "muted", True))
        v.addSpacing(8)
        foot = QHBoxLayout()
        reset = button("Reset to defaults")
        reset.clicked.connect(self.reset_shortcuts)
        foot.addWidget(reset)
        foot.addStretch()
        save = button("Save shortcuts", True, icon_name="check")
        save.clicked.connect(self.save_shortcuts)
        foot.addWidget(save)
        v.addLayout(foot)
        self.shortcut_status = label("", "muted", True)
        v.addWidget(self.shortcut_status)
        v.addWidget(label("Changes apply straight away. Esc closes both. On a Mac, allow Accessibility access for mouse and key shortcuts.", "muted", True))
        self.shortcuts_layout.addWidget(card)
        self.shortcuts_layout.addStretch()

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
        self.shortcut_status.setText(self._shortcut_error or value.describe())
        self._show_shortcut_hint()

    def show_shortcut_status(self, text, ok=True):
        """Show the result of applying shortcuts. A failure stays visible until the next successful apply."""
        self._shortcut_error = "" if ok else text
        self.shortcut_status.setText(text)
        self._show_shortcut_hint()
        if not ok:
            self.statusBar().showMessage(text, 8000)

    def save_shortcuts(self, auto=False):
        text = self.hotkey_edit.keySequence().toString(QKeySequence.PortableText)
        try:
            hotkey = shortcuts.validate_hotkey(text) if text else ""
        except ValueError as exc:
            self.shortcut_status.setText(str(exc))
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
            "History content is encrypted; the encryption key is kept in your OS keychain."
            if self.store.cipher else
            "The system keychain is unavailable. History saving is paused to avoid storing private text unencrypted."
        )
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
        """The sidebar switch reads as a switch: filled and amber when on."""
        self.private_button.setChecked(on)

    def save_exclusions(self):
        self.store.set_pref("excluded_titles", self.excluded_titles.text().strip())
        MessageBox.information(self, "Exclusions saved", "These window titles will be ignored during selection capture.")

    def toggle_private(self):
        self._privacy_set("private_mode", self.store.get_pref("private_mode") != "true")
        self.load_privacy()

    def clear_history(self):
        answer = MessageBox.question(self, "Delete all history", "Permanently remove all saved transformation history?", MessageBox.Yes | MessageBox.No, MessageBox.No)
        if answer != MessageBox.Yes:
            return
        self.store.clear_history()
        self.refresh()

    def reload_scratch_actions(self):
        previous = self.scratch_action.currentData()
        self.scratch_action.clear()
        for action in self.store.actions():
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

    def scratch_complete(self, text):
        self.scratch_result.setPlainText(text)
        self._set_scratch_state("Done", "statusGood")
        self.refresh()

    def scratch_error(self, message):
        self._set_scratch_state("Error", "statusError")
        MessageBox.warning(self, "Transformation failed", message)

    def _set_scratch_state(self, text, style):
        self.scratch_state.setText(text)
        self.scratch_state.setObjectName(style)
        self.scratch_state.style().unpolish(self.scratch_state)
        self.scratch_state.style().polish(self.scratch_state)

    def load_actions(self):
        self._actions_cache = self.store.actions()
        self.action_list.blockSignals(True)
        oldid = self.action_list.currentItem().data(Qt.UserRole) if self.action_list.currentItem() else ""
        self.action_list.clear()
        selected_idx = 0
        for i, item in enumerate(self._actions_cache):
            from PySide6.QtWidgets import QListWidgetItem
            entry = QListWidgetItem(action_tile(item.name), item.name)
            entry.setData(Qt.UserRole, item.id)
            entry.setSizeHint(QSize(0, self.ACTION_ROW))      # Windows' own style draws much taller rows
            self.action_list.addItem(entry)
            if item.id == oldid:
                selected_idx = i
        self.action_list.blockSignals(False)
        self._fit_action_list()
        if self._actions_cache:
            self.action_list.setCurrentRow(selected_idx)
        self.reload_scratch_actions()

    def _fit_action_list(self):
        """Show whole rows only: every action when there is room beside the form, five when stacked above it."""
        rows = max(self.action_list.count(), 1)
        self.action_list.setFixedHeight((min(rows, 5) if self.width() < 1000 else rows) * self.ACTION_ROW)

    def action_selected(self, index):
        if 0 <= index < len(self._actions_cache):
            item = self._actions_cache[index]
            self.action_name.setText(item.name)
            self.action_prompt.setPlainText(item.prompt)
            self.action_face.setCurrentIndex(item.face)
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
        index = self.action_list.currentRow()
        if not (0 <= index < len(self._actions_cache)):
            return
        item = self._actions_cache[index]
        tested, key = RECOMMENDED_PROMPTS[item.id], "previous_prompt:" + item.id
        if item.prompt == tested:
            prompt = self.store.get_pref(key)
        else:
            prompt = tested
            # Keep what the editor shows, so edits that were not saved yet are not lost either.
            self.store.set_pref(key, self.action_prompt.toPlainText().strip() or item.prompt)
        self.store.save_action(replace(item, prompt=prompt))
        self.load_actions()
        self.action_changed.emit()

    def new_action(self):
        self.action_list.clearSelection()
        self.action_list.setCurrentRow(-1)
        self.action_swap.hide()
        self.action_name.clear()
        self.action_prompt.clear()
        self.action_face.setCurrentIndex(0)
        self.action_name.setFocus()

    def save_action(self):
        name = self.action_name.text().strip()
        prompt = self.action_prompt.toPlainText().strip()
        if not name or not prompt:
            MessageBox.warning(self, "Invalid action", "Action name and instruction are required.")
            return
        index = self.action_list.currentRow()
        action_id = self._actions_cache[index].id if 0 <= index < len(self._actions_cache) else make_id()
        face = self.action_face.currentIndex()
        count = len([a for a in self.store.actions() if a.face == face and a.id != action_id])
        if count >= MAX_ACTIONS_PER_FACE:
            MessageBox.warning(self, "Action limit", f"Each side of the wheel holds {MAX_ACTIONS_PER_FACE} actions. Move or delete another action first.")
            return
        old = next((a for a in self._actions_cache if a.id == action_id), None)
        position = old.position if old and old.face == face else count
        self.store.save_action(Action(action_id, name, prompt, face, position))
        self.load_actions()
        self.action_changed.emit()

    def delete_action(self):
        index = self.action_list.currentRow()
        if not (0 <= index < len(self._actions_cache)):
            return
        item = self._actions_cache[index]
        if MessageBox.question(self, "Delete action", f"Delete '{item.name}'?", MessageBox.Yes | MessageBox.No, MessageBox.No) != MessageBox.Yes:
            return
        self.store.delete_action(item.id)
        self.load_actions()
        self.action_changed.emit()

    def load_profiles(self):
        self._profiles_cache = self.store.profiles()
        self.provider_picker.blockSignals(True)
        self.provider_picker.clear()
        for p in self._profiles_cache:
            self.provider_picker.addItem(p.name, p.id)
        ix = self.provider_picker.findData(self._profile_id or self.store.get_pref("active_profile"))
        self.provider_picker.setCurrentIndex(max(ix, 0))
        self.provider_picker.blockSignals(False)
        self.profile_selected(self.provider_picker.currentIndex())

    def _mark_provider_dirty(self, *_):
        self._provider_dirty = True

    def _confirm_discard(self) -> bool:
        if not self._provider_dirty:
            return True
        return MessageBox.question(
            self, "Unsaved changes", "Discard the changes you made to this provider?",
            MessageBox.Yes | MessageBox.No, MessageBox.No) == MessageBox.Yes

    def _provider_picked(self, index):
        """The user chose another saved provider; do not silently drop unsaved edits."""
        if not self._confirm_discard():
            self.provider_picker.blockSignals(True)
            self.provider_picker.setCurrentIndex(max(self.provider_picker.findData(self._profile_id), 0))
            self.provider_picker.blockSignals(False)
            return
        self.profile_selected(index)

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
            else "Stored in the operating system keychain")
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
        self.provider_status.setText("Saved key removed.")

    def profile_selected(self, index):
        if not (0 <= index < len(self._profiles_cache)):
            return
        p = self._profiles_cache[index]
        self._profile_id = p.id
        self.provider_name.setText(p.name)
        self.provider_url.setText(p.base_url)
        self.provider_model.setText(p.model)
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
        self.provider_status.setText("Active" if p.id == self.store.get_pref("active_profile") else "Saved provider")

    def new_profile(self):
        if not self._confirm_discard():
            return
        self._profile_id = ""
        self.provider_picker.blockSignals(True)
        self.provider_picker.setCurrentIndex(-1)
        self.provider_picker.blockSignals(False)
        self.provider_name.clear()
        self.provider_url.setText("https://api.example.com/v1")
        self.provider_model.clear()
        self.provider_key.clear()
        self._key_shown_from_vault = False
        self.provider_stream.setChecked(True)
        self.provider_keep_alive.setChecked(False)
        self._show_keep_alive_status()
        self._refresh_key_controls()
        self._provider_dirty = False
        self.provider_status.setText("New provider")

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
            self.provider_status.setText("Saved & active." + (" API key is session-only (keychain unavailable)." if typed and not persisted else ""))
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
            self.provider_status.setText("Testing connection...")
            self.test_button.setEnabled(False)
            self.provider_test_requested.emit(p, key)
        except ValueError as exc:
            MessageBox.warning(self, "Invalid configuration", str(exc))

    def test_finished(self, message, ok):
        self.test_button.setEnabled(True)
        self.provider_status.setText(message)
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
            entry.opened.connect(lambda row=r: HistoryDialog(row, self).exec())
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
        self._show_history_page()
        self.history.verticalScrollBar().setValue(0)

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
        self._render_history(records, total, page_count, start)

    def _render_history(self, records, total, page_count, start):
        searching = self._history_ids is not None
        self._clear_layout(self.history_cards)
        self.history_count.setText(f"{total:,} " + ("matching entries" if searching else "saved entries"))
        if not records:
            self.history_cards.addWidget(label("No matching records. Your future transformations will appear here.", "muted", True))
        for record in records:
            card, v = surface(17)
            heading = QHBoxLayout()
            heading.setSpacing(10)
            heading.addWidget(IconView(action_tile(record["action"]), 26))
            heading.addWidget(ElideLabel(record["action"], "h3"), 1)
            heading.addWidget(label(status_label(record["status"]), "chip"))
            heading.addWidget(label(time_text(record["created_at"]), "muted"))
            v.addLayout(heading)
            excerpt = ReadableText(truncated(record["output_text"] or record["input_text"], 300))
            excerpt.setObjectName("body")
            v.addWidget(excerpt)
            footer = QHBoxLayout()
            footer.addWidget(ElideLabel(record["source_app"], "muted"), 1)
            inspect = button("View", icon_name="arrow-up")
            inspect.clicked.connect(lambda checked=False, r=record: HistoryDialog(r, self).exec())
            footer.addWidget(inspect)
            reuse = button("Reuse", icon_name="reuse")
            reuse.clicked.connect(lambda checked=False, r=record: self.reuse_history(r))
            footer.addWidget(reuse)
            copy = button("Copy", icon_name="copy")
            copy.clicked.connect(lambda checked=False, r=record: QApplication.clipboard().setText(r["output_text"]))
            footer.addWidget(copy)
            star = icon_button("star", "Remove from favorites" if record["is_favorite"] else "Add to favorites")
            if record["is_favorite"]:
                star.setIcon(icon("star", "acc", "fill"))
            star.setCheckable(True)
            star.setChecked(bool(record["is_favorite"]))
            star.clicked.connect(lambda checked=False, r=record: self.toggle_favorite(r))
            footer.addWidget(star)
            delete = icon_button("trash", "Delete this history entry")
            delete.clicked.connect(lambda checked=False, r=record: self.delete_history_row(r))
            footer.addWidget(delete)
            v.addLayout(footer)
            self.history_cards.addWidget(card)
        self.history_pager.set_state(self._history_page, page_count, start + 1, start + len(records), total)

    def toggle_favorite(self, record):
        self.store.favorite(record["id"], not record["is_favorite"])
        self.refresh()

    def delete_history_row(self, record):
        if MessageBox.question(self, "Delete entry", "Delete this history entry?", MessageBox.Yes | MessageBox.No, MessageBox.No) == MessageBox.Yes:
            self.store.delete_history(record["id"])
            self.refresh()

    def reuse_history(self, record):
        self.navigate(2)
        self.scratch_input.setPlainText(record["input_text"])
        self.scratch_instruction.setText(record["instruction"])
        index = self.scratch_action.findText(record["action"])
        if index >= 0:
            self.scratch_action.setCurrentIndex(index)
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
