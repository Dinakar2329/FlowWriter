"""The command window: find an action by name or type an instruction, then read the result beside your text."""
from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QPoint, QPropertyAnimation, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QCursor, QFontMetricsF, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton,
    QStackedWidget, QTextEdit, QVBoxLayout, QWidget,
)

from .dashboard_widgets import BottomFade, ElideLabel, IconView, divider, icon_button, label
from .domain import SelectionContext
from .glass import paint_shadow
from .icons import action_tile, icon, tile
from .insights import split_source
from .labels import CUT_WARNING
from .lists import Row, RowList, RowPainter, lifted
from .overlay import gap_places, mark_changes, reply_status, result_status
from .radial import screen_bounds
from .reading import PlainCopy, SummaryView
from .theme import theme

ABOUT = {
    "rephrase": "Correct the English, keep your words", "summarize": "Key points and requests",
    "refine": "Smoother wording, same meaning", "improve": "Clearer and better structured",
    "prompt": "Turn a rough idea into a clear AI prompt", "professional": "A crisp work tone",
    "concise": "Say it in fewer words", "fix grammar": "Grammar and spelling only",
    "bulletize": "Turn text into points", "friendly": "A warmer tone", "expand": "Fuller sentences",
    "reply": "Draft an answer to this message",
    "executive": "A short brief for a busy reader", "code / tech": "Clear technical wording",
}
# name, what it is for, tile, page number, shown before anything is typed
PLACES = (
    ("Chat", "Ask, draft and explain", ("chat", "blue"), 9, True),
    ("Scratchpad", "Paste or type text to work on", ("edit", "pink"), 2, True),
    ("History", "Find saved writing", ("history", "slate"), 1, True),
    ("Dashboard", "Overview, insights and settings", ("home", "grey"), 0, True),
    ("Insights", "Your writing in numbers", ("insights", "green"), 6, False),
    ("Personalization", "Theme, font and icons", ("palette", "violet"), 8, False),
    ("Edit actions", "Change what each tool tells the model", ("actions", "orange"), 3, False),
    ("Models", "Choose or add an AI model", ("providers", "blue"), 4, False),
    ("Shortcuts", "Keys for the wheel and this window", ("keyboard", "grey"), 7, False),
    ("Privacy", "History, private mode and excluded apps", ("shield", "green"), 5, False),
)
HEADINGS = {"in short": "lead", "key points": "point", "needed": "need"}


def parse_summary(text: str) -> list[tuple[str, str]] | None:
    """A summary in our own layout as (kind, line) rows, requests first. None if the reply is laid out differently."""
    parts: dict[str, list[str]] = {"lead": [], "need": [], "point": []}
    kind = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        found = re.match(r"[*#\s]*(in short|key points|needed)[*\s]*:[*\s]*(.*)", line, re.IGNORECASE)
        if found:
            kind, line = HEADINGS[found[1].lower()], found[2]
        elif not kind:
            return None
        line = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", line).replace("**", "").strip()
        if line and not (kind != "lead" and re.fullmatch(r"(none|nothing)( needed)?\.?", line, re.IGNORECASE)):
            parts[kind].append(line)
    if not parts["lead"]:
        return None
    rows = [("lead", " ".join(parts["lead"]))]
    for key, heading in (("need", "What is needed"), ("point", "Good to know")):
        if parts[key]:
            rows += [("heading", heading), *((key, line) for line in parts[key])]
    return rows


def tidy_summary(text: str) -> str:
    """The reply without its empty parts, such as "Needed: None", so what is copied matches what is shown."""
    rows = parse_summary(text)
    if rows is None:
        return text
    parts = [f"In short: {rows[0][1]}"]
    for kind, heading in (("need", "Needed"), ("point", "Key points")):
        lines = [f"- {line}" for row, line in rows if row == kind]
        if lines:
            parts.append("\n".join([f"{heading}:", *lines]))
    return "\n\n".join(parts)


class KeyButton(QPushButton):
    """A text button in the bottom bar with the keys that do the same thing drawn after it."""

    def __init__(self, text: str, keys: str = "", main: bool = False):
        super().__init__(text)
        self.keys, self.main = keys.split("+") if keys else [], main
        self.setObjectName("textButton")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setFixedHeight(32)

    def _parts(self):
        text_font, key_font = theme.font(13, 600 if self.main else 500), theme.font(11.5, 500)
        keys = [(key, QFontMetricsF(key_font).horizontalAdvance(key) + 12) for key in self.keys]
        return text_font, key_font, QFontMetricsF(text_font).horizontalAdvance(self.text()), keys

    def sizeHint(self):
        _text, _key, width, keys = self._parts()
        return QSize(int(width + sum(w + 4 for _k, w in keys) + (4 if keys else 0)) + 18, 32)

    minimumSizeHint = sizeHint

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        text_font, key_font, width, keys = self._parts()
        if self.underMouse() or self.hasFocus():
            painter.setPen(QPen(theme.color("acc"), 1) if self.hasFocus() else Qt.NoPen)
            painter.setBrush(lifted(.07))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 8, 8)
        painter.setFont(text_font)
        painter.setPen(theme.color("off" if not self.isEnabled() else "ink" if self.main else "mut"))
        painter.drawText(QRectF(8, 0, width + 2, self.height()), Qt.AlignVCenter | Qt.TextSingleLine, self.text())
        x = 8 + width + 8
        painter.setFont(key_font)
        for key, wide in keys:
            painter.setPen(Qt.NoPen)
            painter.setBrush(lifted(.11))
            painter.drawRoundedRect(QRectF(x, 6, wide, 20), 5, 5)
            painter.setPen(theme.color("ink" if self.main else "mut"))
            painter.drawText(QRectF(x, 6, wide, 20), Qt.AlignCenter, key)
            x += wide + 4


class CommandWindow(QWidget):
    action_chosen = Signal(str, str)    # label, prompt
    page_requested = Signal(int)
    chat_requested = Signal(str)        # a new chat about the selected text, with this question if any
    continue_requested = Signal(str)    # take this result into a chat
    reply_requested = Signal()          # answer the message that was summarized
    approved = Signal(str)
    copied = Signal(str)
    retry_requested = Signal()
    cancelled = Signal()                # a running request or an unused result was dismissed

    CARD = QSize(860, 560)
    MARGIN = 24                         # transparent edge that holds the shadow
    RADIUS = 14

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("FlowWriter")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.ClickFocus)
        self._state = "list"            # list | loading | streaming | result | error
        self._reply = False             # the result answers the selected message, so it is never put in its place
        self._latency: int | None = None
        self._context: SelectionContext | None = None
        self._note = ""
        self._actions: list = []
        self._rows: list[Row] = []
        self._name = ""
        self._model = ""
        self._text = ""
        self._places: list = []
        self._was_active = False
        self._drag: QPoint | None = None
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(110)
        self._build()
        theme.changed.connect(self.update)
        for keys, action in (("Esc", self.dismiss), ("Ctrl+Return", self._replace), ("Alt+Left", self.back), ("Ctrl+J", self._continue)):
            QShortcut(QKeySequence(keys), self, activated=action)
        for number in range(1, 6):
            QShortcut(QKeySequence(f"Ctrl+{number}"), self, activated=lambda n=number: self._run_numbered(n))

    # -- building ----------------------------------------------------------------
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(self.MARGIN, self.MARGIN, self.MARGIN, self.MARGIN)
        self.card = QWidget()
        outer.addWidget(self.card)
        body = QVBoxLayout(self.card)
        body.setContentsMargins(1, 1, 1, 1)
        body.setSpacing(0)
        self.top = QStackedWidget()
        self.top.setFixedHeight(56)
        self.top.addWidget(self._build_search())
        self.top.addWidget(self._build_header())
        body.addWidget(self.top)
        self.progress = QProgressBar()
        self.progress.setObjectName("waiting")
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(2)
        self.line = divider()
        body.addWidget(self.progress)
        body.addWidget(self.line)
        self.pages = QStackedWidget()
        self.summary_view = SummaryView()
        for page in (self._build_list(), self._build_split(), self.summary_view):
            self.pages.addWidget(page)
        body.addWidget(self.pages, 1)
        self.error_label = label("", "error", True)
        self.error_label.setContentsMargins(22, 6, 22, 10)
        body.addWidget(self.error_label)
        body.addWidget(divider())
        body.addWidget(self._build_footer())
        self.fades = [BottomFade(area) for area in (self.list, self.original_box, self.preview_box, self.summary_view)]

    def _build_search(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(20, 0, 20, 0)
        row.setSpacing(14)
        row.addWidget(IconView(icon("search", "mut"), 22))
        self.search = QLineEdit()
        self.search.setObjectName("ask")
        self.search.setPlaceholderText("Choose an action or type an instruction")
        self.search.setAccessibleName("Choose an action or type an instruction")
        self.search.textChanged.connect(self._fill)
        self.search.returnPressed.connect(self._run_current)
        self.search.installEventFilter(self)
        row.addWidget(self.search, 1)
        return page

    def _build_header(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(12, 0, 14, 0)
        row.setSpacing(10)
        self.back_btn = icon_button("chevron-left", "Back to all actions (Alt+Left)")
        self.back_btn.clicked.connect(self.back)
        row.addWidget(self.back_btn)
        self.tile = IconView(action_tile("Custom"), 28)
        row.addWidget(self.tile)
        self.title_label = QLabel()
        self.title_label.setObjectName("h3")
        self.title_label.setTextFormat(Qt.PlainText)
        row.addWidget(self.title_label)
        self.where_label = ElideLabel("", "muted")
        row.addWidget(self.where_label, 1)
        self.show_changes = QCheckBox("Show changes")
        self.show_changes.setChecked(True)
        self.show_changes.toggled.connect(self._mark)
        row.addWidget(self.show_changes)
        self.close_btn = icon_button("close", "Close (Esc)")
        self.close_btn.clicked.connect(self.dismiss)
        row.addWidget(self.close_btn)
        return page

    def _build_list(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(10, 8, 10, 0)
        column.setSpacing(4)
        self.picked = QFrame()
        self.picked.setObjectName("picked")
        self.picked.setFixedHeight(38)
        row = QHBoxLayout(self.picked)
        row.setContentsMargins(12, 0, 12, 0)
        row.setSpacing(12)
        row.addWidget(IconView(icon("cursor", "mut"), 18))
        self.picked_text = ElideLabel()
        row.addWidget(self.picked_text, 1)
        self.picked_app = label("", "muted")
        row.addWidget(self.picked_app)
        column.addWidget(self.picked)
        self.list = RowList(RowPainter, "Actions")
        self.list.setFocusPolicy(Qt.NoFocus)        # typing always stays in the search box
        self.list.itemEntered.connect(lambda item: item.data(Qt.UserRole).run and self.list.setCurrentItem(item))
        self.list.itemClicked.connect(lambda item: self._run(item.data(Qt.UserRole)))
        self.list.currentItemChanged.connect(self._name_enter_key)
        column.addWidget(self.list, 1)
        return page

    def _text_area(self, heading: str, box: QTextEdit) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setContentsMargins(22, 14, 10, 8)
        column.setSpacing(6)
        box.heading = label(heading, "eyebrow")
        column.addWidget(box.heading)
        box.setAcceptRichText(False)
        box.setTabChangesFocus(True)
        box.setAccessibleName(heading)
        box.document().setDocumentMargin(0)
        box.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        column.addWidget(box, 1)
        return column

    def _build_split(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.original_box = PlainCopy()
        self.original_box.setObjectName("original")
        self.original_box.setReadOnly(True)
        row.addLayout(self._text_area("Your text", self.original_box), 86)
        line = QFrame()
        line.setObjectName("divider")
        line.setFixedWidth(1)
        row.addWidget(line)
        self.preview_box = PlainCopy()
        self.preview_box.setObjectName("reading")
        self.preview_box.textChanged.connect(self._mark_gaps)
        row.addLayout(self._text_area("Result", self.preview_box), 100)
        return page

    def _build_footer(self) -> QWidget:
        bar = QWidget()
        bar.setFixedHeight(46)
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 0, 8, 0)
        row.setSpacing(4)
        row.addWidget(IconView(icon("brand", "mut"), 18))
        row.addSpacing(5)
        self.status_label = ElideLabel("", "muted")
        row.addWidget(self.status_label, 1)
        self.chat_btn = KeyButton("Chat")
        self.chat_btn.setToolTip("Continue in chat (Ctrl+J)")
        self.chat_btn.setAccessibleName("Continue in chat")
        self.chat_btn.clicked.connect(self._continue)
        self.reply_btn = KeyButton("Reply")
        self.reply_btn.setToolTip("Draft an answer to this message")
        self.reply_btn.clicked.connect(self._answer)
        self.again_btn = KeyButton("Try again")
        self.again_btn.clicked.connect(self.retry_requested)
        self.copy_btn = KeyButton("Copy")
        self.copy_btn.clicked.connect(self._copy)
        self.primary_btn = KeyButton("Replace", "Ctrl+Enter", main=True)
        self.primary_btn.clicked.connect(self._replace)
        self.run_btn = KeyButton("", "Enter", main=True)
        self.run_btn.clicked.connect(self._run_current)
        self.cancel_btn = KeyButton("Close", "Esc")
        self.cancel_btn.clicked.connect(self.dismiss)
        for control in (self.chat_btn, self.reply_btn, self.again_btn, self.copy_btn, self.primary_btn, self.run_btn, self.cancel_btn):
            row.addWidget(control)
        return bar

    # -- the list ------------------------------------------------------------------
    def set_context(self, context: SelectionContext | None, actions=None, model: str = "", note: str = "") -> None:
        """The selected text to work on. `note` says why there is none."""
        self._context = context
        self._note = note or "No text selected. Select text first to run an action on it."
        self._model = model
        if actions is not None:
            self._actions = sorted(actions, key=lambda a: a.name.strip().casefold() != "rephrase")  # the most used first

    @property
    def _app_name(self) -> str:
        return split_source(self._context.app_name)[0] if self._context and self._context.app_name else ""

    def show_list(self) -> None:
        self._state = "list"
        self.picked_text.setText(self._context.text[:600] if self._context else self._note)
        self.picked_text.setObjectName("body" if self._context else "muted")
        self.picked_text.style().polish(self.picked_text)
        self.picked_app.setText(f"Selected in {self._app_name}" if self._app_name else "")
        self.picked_app.setVisible(bool(self._app_name))
        self.status_label.setText(self._model)
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._show_parts(page=0, run=True)
        self._fill()
        self.cancel_btn.setText("Close")
        self._present()
        self.search.setFocus()

    def _fill(self, *_args) -> None:
        typed = " ".join(self.search.text().split())
        find = typed.casefold()
        matches = lambda row: find in row.name.casefold()
        actions, own = [], []
        if self._context:
            for number, action in enumerate(self._actions, 1):
                name = " ".join(action.name.split())
                actions.append(Row(name, ABOUT.get(name.casefold(), "Your own action"), action_tile(name), f"Ctrl {number}" if number <= 5 else "",
                                   lambda a=action: self.action_chosen.emit(a.name, a.prompt)))
            if typed:
                own = [Row(typed, "Run this as an instruction", action_tile("Custom"), "", lambda: self.action_chosen.emit("Custom", typed))]
        if typed:
            own.append(Row(typed, "Ask this in chat", tile("chat", "blue"), "", lambda: self._chat(typed)))
        places = [Row(name, about, tile(*picture), "", (lambda: self._chat("")) if page == 9 else lambda p=page: self._go(p)) for name, about, picture, page, first in PLACES if find or first]
        if find:
            actions, places = [r for r in actions if matches(r)], [r for r in places if matches(r)]
        self._rows = []
        for heading, rows in (("Actions", actions), ("Go to", places), ("Your words", own)):
            if rows:
                self._rows += [Row(heading, heading=True), *rows]
        self.list.fill(self._rows)
        self._move(1, start=-1)

    def _move(self, by: int, start: int | None = None) -> None:
        """Select the next row in a direction, stepping over headings and stopping at the ends."""
        index = (self.list.currentRow() if start is None else start) + by
        while 0 <= index < len(self._rows):
            if self._rows[index].run:
                self.list.setCurrentRow(index)
                top = index - 1 if index and not self._rows[index - 1].run else index
                self.list.scrollToItem(self.list.item(top))
                self.list.scrollToItem(self.list.item(index))
                return
            index += by

    def _name_enter_key(self, item, _before=None) -> None:
        row = item.data(Qt.UserRole) if item else None
        name = row.name if row and row.run else ""
        self.run_btn.setText(name if len(name) <= 24 else name[:23] + "…")
        self.run_btn.setVisible(self._state == "list" and bool(name))
        self.run_btn.updateGeometry()

    def _run(self, row: Row | None) -> None:
        if self._state == "list" and row and row.run:
            row.run()

    def _run_current(self) -> None:
        item = self.list.currentItem()
        self._run(item.data(Qt.UserRole) if item else None)

    def _run_numbered(self, number: int) -> None:
        if self._state == "list" and self._context and number <= len(self._actions):
            action = self._actions[number - 1]
            self.action_chosen.emit(action.name, action.prompt)

    def _chat(self, question: str) -> None:
        self.hide()
        self.chat_requested.emit(question)

    def _continue(self) -> None:
        if self._state == "result":
            self.continue_requested.emit(self.result_text())

    def _answer(self) -> None:
        if self._state == "result":
            self.reply_requested.emit()

    def _go(self, page: int) -> None:
        self.hide()
        self.page_requested.emit(page)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.search and event.type() == QEvent.KeyPress:
            step = {Qt.Key_Down: 1, Qt.Key_Up: -1}.get(event.key())
            if step:
                self._move(step)
                return True
        return super().eventFilter(watched, event)

    # -- running and results: the same calls as the small card ----------------------------
    def _show_parts(self, page: int, *, progress=False, changes=False, error=False, result=False, run=False, again=False) -> None:
        self.top.setCurrentIndex(0 if page == 0 else 1)
        self.pages.setCurrentIndex(page)
        self.progress.setVisible(progress)
        self.line.setVisible(not progress)
        self.show_changes.setVisible(changes)
        self.error_label.setVisible(error)
        self.chat_btn.setVisible(result)
        self.reply_btn.setVisible(result and page == 2)
        self.copy_btn.setVisible(result and not self._reply)
        self.primary_btn.setVisible(result)
        self.again_btn.setVisible(result or again)
        self.run_btn.setVisible(run)
        self.cancel_btn.setVisible(not result)

    @property
    def _page(self) -> int:
        return 2 if self._name.strip().casefold() == "summarize" else 1

    def _set_title(self, name: str) -> None:
        self._name = name
        shown = " ".join(name.split())
        self.title_label.setText("Summary" if self._page == 2 else shown if len(shown) <= 40 else shown[:39] + "…")
        self.tile.picture = action_tile(name)
        self.tile.update()
        self.where_label.setText(" ".join(self._context.app_name.split()) if self._context and self._context.app_name else "")

    def show_loading(self, _anchor: QPoint, name: str) -> None:
        self._state = "loading"
        self._set_title(name)
        self.status_label.setText("Waiting for the model")
        self.original_box.setPlainText(self._context.text if self._context else "")
        self._set_text("")
        self.cancel_btn.setText("Cancel")
        self._show_parts(self._page, progress=True)
        self._present()
        self.setFocus()

    def show_slow(self) -> None:
        if self._state == "loading":
            self.status_label.setText("The model may be loading. This can take a minute or two.")

    def show_thinking(self) -> None:
        if self._state == "loading":
            self.status_label.setText("Thinking")

    def show_stream(self, text: str) -> None:
        if self._state not in ("loading", "streaming"):
            return
        self._state = "streaming"
        self.status_label.setText("Writing")
        self.preview_box.setReadOnly(True)
        self._set_text(text)
        area = self.summary_view if self._page == 2 else self.preview_box
        area.verticalScrollBar().setValue(area.verticalScrollBar().maximum())

    def show_result(self, text: str, source: str = "", latency_ms: int | None = None, cut: bool = False, reply: bool = False) -> None:
        self._state, self._reply, self._latency = "result", reply, latency_ms
        self.original_box.heading.setText("Message" if reply else "Your text")
        self.preview_box.setReadOnly(False)
        self._set_text(text)
        status, self._places = result_status(self._name, source, text, latency_ms)
        self.status_label.setText(status + (". Check names and dates." if self._page == 2 else ""))
        self._mark()
        self._mark_gaps()
        self.primary_btn.setEnabled(True)
        self.primary_btn.setText("Copy" if reply else "Replace anyway" if cut else "Replace")
        self.primary_btn.updateGeometry()
        self.error_label.setText(CUT_WARNING)
        self._show_parts(self._page, result=True, changes=bool(self._places), error=cut)
        self._scroll_to_top()
        self._present()
        self.setFocus()

    def show_finished(self, name: str, text: str, source: str, cut: bool = False, reply: bool = False) -> None:
        """Take over a finished result from the small card."""
        self._set_title(name)
        self.original_box.setPlainText(source)
        self.show_result(text, source, cut=cut, reply=reply)

    def show_replace_failed(self, reason: str = "", retry: bool = False) -> None:
        self.status_label.setText("Not replaced")
        self.error_label.setText(reason or "The original text changed or lost focus. Your result is safe: copy it instead.")
        self.error_label.show()
        self.primary_btn.setText("Try Replace again" if retry else "Replace")
        self.primary_btn.setEnabled(retry)
        self.primary_btn.updateGeometry()

    def show_error(self, message: str) -> None:
        self._state = "error"
        self.status_label.setText("Could not finish")
        self.error_label.setText(message)
        self.cancel_btn.setText("Close")
        self._show_parts(self._page, error=True, again=True)
        self._present()
        self.setFocus()

    def result_text(self) -> str:
        """The result as it is now, with the user's edits. A summary is read-only."""
        return self._text if self._page == 2 else self.preview_box.toPlainText()

    def _set_text(self, text: str) -> None:
        self._text, self._places = text, []
        if self._page == 2:
            self.summary_view.show_rows(parse_summary(text) or ([("point", text.strip())] if text.strip() else []))
        else:
            self.preview_box.setExtraSelections([])
            self.preview_box.setPlainText(text)

    def _mark(self, *_args) -> None:
        mark_changes(self.preview_box, self._places if self.show_changes.isChecked() else [])

    def _mark_gaps(self) -> None:
        """Show what is still to be filled in, also while the user is filling it in."""
        if self._state == "result" and self._reply:
            text = self.preview_box.toPlainText()
            mark_changes(self.preview_box, gap_places(text))
            self.status_label.setText(reply_status(text, self._latency))

    def _scroll_to_top(self) -> None:
        for area in (self.preview_box, self.original_box, self.summary_view):
            area.verticalScrollBar().setValue(0)

    # -- leaving -------------------------------------------------------------------
    def _copy(self) -> None:
        if self._state == "result":
            self.copied.emit(self.result_text())
            self.hide()

    def _replace(self) -> None:
        if self._reply:
            self._copy()
        elif self._state == "result" and self.primary_btn.isEnabled() and self.result_text().strip():
            self.approved.emit(self.result_text())

    def back(self) -> None:
        if self._state != "list":
            self.cancelled.emit()
            self.show_list()

    def dismiss(self) -> None:
        busy = self._state != "list"
        self.hide()
        if busy:
            self.cancelled.emit()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange:
            if self.isActiveWindow():
                self._was_active = True
            elif self._was_active and self._state == "list" and self.isVisible():
                self.hide()         # like a menu: a click elsewhere closes the list, but never a result

    # -- placement and painting ---------------------------------------------------------
    def _present(self) -> None:
        if self.isVisible():
            return
        bounds = screen_bounds(QCursor.pos())
        width, height = min(self.CARD.width(), bounds.width() - 24), min(self.CARD.height(), bounds.height() - 16)
        box = QRect(bounds.x() + (bounds.width() - width) // 2, bounds.y() + (bounds.height() - height) // 2, width, height)
        m = self.MARGIN
        self.setGeometry(box.adjusted(-m, -m, m, m))
        self._was_active = False
        self.setWindowOpacity(0.0)
        self.show()
        self._fade.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        self.raise_()
        self.activateWindow()

    def paintEvent(self, _event) -> None:
        """The same background as the dashboard, with a soft shadow around it."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        box = QRectF(self.card.geometry())
        paint_shadow(painter, box, self.RADIUS)
        painter.setBrush(theme.color("win"))
        painter.setPen(QPen(theme.color("edge"), 1))
        painter.drawRoundedRect(box.adjusted(.5, .5, -.5, -.5), self.RADIUS, self.RADIUS)

    # -- drag to move ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:
        if self._drag is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _event) -> None:
        self._drag = None
