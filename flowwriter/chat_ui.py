"""The Chat page: your chats, the open conversation and the box to write in. `ChatSession` does the work."""
from __future__ import annotations

from datetime import datetime, timedelta
import re

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetricsF, QKeySequence, QPainter, QShortcut, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QApplication, QBoxLayout, QFrame, QHBoxLayout, QSizePolicy, QTextEdit, QVBoxLayout,
                               QWidget)

from .chat import CUT, FAILED, STOPPED, STYLES, Message
from .dashboard_widgets import (BottomFade, ElideLabel, IconView, PaneSplitter, SelectField, SoftScrollArea, button,
                                divider, icon_button, label, page_heading)
from .dialogs import MessageBox
from .icons import icon
from .insights import split_source
from .labels import clock_text, day_text, when
from .lists import Row, RowList, RowPainter
from .reading import FlowText
from .theme import theme

# What each starter puts in the box, and the style it is for.
STARTERS = (("Help me reply to an email", "email", "Help me reply to this email:\n\n"),
            ("Explain an error message", "simple", "Explain this error: "),
            ("Write a status update", "general", "Write a status update for my manager: "))
# Ready questions about a selected text. These are sent straight away.
QUESTIONS = (("Help me reply", "Help me reply to this."), ("Summarize it", "Summarize this in a few points."),
             ("Explain it", "Explain this in simple words."))
WAITING = {"waiting": "Waiting for the model…", "slow": "The model may be loading. This can take a minute or two.",
           "thinking": "Thinking…"}
ENDED = {STOPPED: "You stopped this answer.", FAILED: "This answer was interrupted, so it is not complete.",
         CUT: "The model ran out of room here, so this answer is not complete."}
GAP = re.compile(r"\[[^\[\]\n]{2,80}\]")
GREETING = re.compile(r"(hi|hello|hey|dear|good (morning|afternoon|evening))\b[^\n.!?]{0,40}[,!]?[ \t]*(\n|$)", re.IGNORECASE)


def without_fences(text: str) -> tuple[str, list[tuple[int, int]]]:
    """The text without the ``` lines around code, and where the code is."""
    lines, code, start, length = [], [], None, 0
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            if start is not None and length > start:
                code.append((start, length))
            start = length if start is None else None
            continue
        lines.append(line)
        length += len(line) + 1
    if start is not None and length > start:
        code.append((start, length))
    return "\n".join(lines), code


def group_name(iso: str) -> str:
    try:
        days = (datetime.now().astimezone().date() - datetime.fromisoformat(iso).astimezone().date()).days
    except ValueError:
        return "Older"
    return "Today" if days <= 0 else "Yesterday" if days == 1 else "Last 7 days" if days <= 7 else "Older"


class ChatRowPainter(RowPainter):
    """The name of a chat, then how long it is if there is room for that, and a note or the time at the right."""

    HEIGHT = 34

    def paint_row(self, painter, row, box):
        left, right = box.left() + 10, box.right() - 10
        if row.hint:
            painter.setFont(theme.font(12))
            painter.setPen(theme.color("mut"))
            widest = "30 Mmm 2000" if row.about else ""         # one width for all rows, so the counts line up
            wide = max(painter.fontMetrics().horizontalAdvance(text) for text in (row.hint, widest)) + 2
            painter.drawText(QRectF(right - wide, box.top(), wide, box.height()), Qt.AlignVCenter | Qt.AlignRight, row.hint)
            right -= wide + 8
        painter.setFont(theme.font(14))
        painter.setPen(theme.color("ink"))
        room = right - left - (130 if row.about else 0)
        name = painter.fontMetrics().elidedText(row.name, Qt.ElideRight, int(room))
        painter.drawText(QRectF(left, box.top(), room, box.height()), Qt.AlignVCenter | Qt.TextSingleLine, name)
        if row.about:
            painter.setFont(theme.font(13))
            painter.setPen(theme.color("mut"))
            painter.drawText(QRectF(right - 130, box.top(), 120, box.height()), Qt.AlignVCenter | Qt.AlignRight, row.about)


class WideChatRowPainter(ChatRowPainter):
    HEIGHT = 42


class Section(QWidget):
    """Half of the side panel. Clicking its name folds it to one line, so the other half gets the room."""

    toggled = Signal()

    def __init__(self, title: str, height: int, *controls):
        super().__init__()
        self.name, self.line = title, height
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        head = QWidget()
        head.setFixedHeight(height)
        row = QHBoxLayout(head)
        row.setContentsMargins(6, 0, 8, 0)
        row.setSpacing(2)
        self.fold_button = button(title)
        self.fold_button.setObjectName("sectionName")
        self.fold_button.setIconSize(QSize(14, 14))
        self.fold_button.clicked.connect(self.toggled)
        row.addWidget(self.fold_button)
        row.addStretch()
        for control in controls:
            row.addWidget(control)
        outer.addWidget(head)
        self.body = QWidget()
        outer.addWidget(self.body, 1)
        self.set_open(True)

    @property
    def open(self) -> bool:
        return not self.body.isHidden()

    def set_open(self, on: bool) -> None:
        self.body.setVisible(on)
        self.setMinimumHeight(self.line + (90 if on else 0))
        self.setMaximumHeight(16777215 if on else self.line)
        self.fold_button.setIcon(icon("chevron-down" if on else "chevron", "mut"))
        self.fold_button.setToolTip(f"{'Close' if on else 'Open'} {self.name.lower()}")


class StateDot(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(8, 18)
        self.role = "off"

    def show_role(self, role: str) -> None:
        self.role = role
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme.color(self.role))
        painter.drawEllipse(QRectF(.5, 5.5, 7, 7))


class AnswerText(FlowText):
    """An answer that can grow while it is written. Gaps to fill are marked and code is set in a code font."""

    def __init__(self, name: str = "Answer"):
        super().__init__("reading", name)
        self.plain = ""
        theme.changed.connect(self._mark)

    def show_text(self, text: str) -> None:
        plain, code = without_fences(text)
        before, self.plain = self.plain, plain
        if before and not code and plain.startswith(before):
            cursor = QTextCursor(self.document())       # adding to the end keeps a selection and does less work
            cursor.movePosition(QTextCursor.End)
            cursor.insertText(plain[len(before):])
        else:
            super().show_text(plain)
            for start, end in code:
                font = QTextCharFormat()
                font.setFontFamilies(["Cascadia Mono", "Consolas", "Menlo", "monospace"])
                self._between(start, end).mergeCharFormat(font)
        self._mark()

    def _between(self, start: int, end: int) -> QTextCursor:
        cursor = QTextCursor(self.document())
        last = self.document().characterCount() - 1
        cursor.setPosition(min(start, last))
        cursor.setPosition(min(end, last), QTextCursor.KeepAnchor)
        return cursor

    def _mark(self, *_args) -> None:
        marks = []
        for found in GAP.finditer(self.toPlainText()):
            mark = QTextEdit.ExtraSelection()
            mark.cursor = self._between(*found.span())
            mark.format.setBackground(theme.color("mark"))
            marks.append(mark)
        self.setExtraSelections(marks)


class Turn(QWidget):
    """One message: yours in a bubble at the right, an answer across the page, a draft in a card."""

    LONG = 7                            # lines shown of a longer selected text until "Show all" is chosen

    def __init__(self, message: Message):
        super().__init__()
        self.message = message
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.mine = message.role != "assistant"
        self.box = QFrame()
        self.column = QVBoxLayout(self.box)
        self.column.setSpacing(5)
        self.more = None
        if self.mine:
            self.box.setObjectName("bubble")
            self.column.setContentsMargins(14, 9, 14, 9)
            self.text = FlowText("reading", "Selected text" if message.role == "source" else "You")
            if message.role == "source":
                self.box.setProperty("source", True)
                head = QHBoxLayout()
                head.setSpacing(6)
                head.addWidget(IconView(icon("cursor", "mut"), 14))
                app = split_source(message.app)[0] if message.app else ""
                head.addWidget(ElideLabel(f"Selected in {app}" if app else "Selected text", "eyebrow"), 1)
                self.column.addLayout(head)
            self.column.addWidget(self.text)
            row.addStretch(1)
            row.addWidget(self.box)
            self.text.show_text(message.text)
        else:
            self.text = AnswerText()
            self.column.addWidget(self.text)
            row.addWidget(self.box)
            self.show_answer(message.text)
            if message.ended in ENDED:
                self.column.addWidget(label(ENDED[message.ended], "muted", True))

    def show_answer(self, text: str) -> None:
        draft = bool(GREETING.match(text))
        name = "surface" if draft else "answer"
        if self.box.objectName() != name:
            self.box.setObjectName(name)
            self.box.style().polish(self.box)
            self.column.setContentsMargins(*((16, 13, 16, 13) if draft else (2, 0, 2, 0)))
        self.text.show_text(text)

    def fit(self, room: int) -> None:
        """Make a bubble as wide as its text, up to most of the page."""
        if not self.mine:
            return
        most = int(room * .8) - 30
        self.text.ensurePolished()
        metrics = QFontMetricsF(self.text.font())
        widest = max((metrics.horizontalAdvance(line) for line in self.message.text[:6000].splitlines()), default=0)
        least = 170 if self.message.role == "source" else 12
        self.text.setFixedWidth(max(least, min(most, int(widest) + 6)))
        self._fold()

    def _fold(self) -> None:
        if self.message.role != "source":
            return
        layout, ends = self.text.document().documentLayout(), []
        block = self.text.document().begin()
        while block.isValid():
            top = layout.blockBoundingRect(block).top()
            ends += [top + block.layout().lineAt(i).rect().bottom() for i in range(block.layout().lineCount())]
            block = block.next()
        full = int(self.text.document().size().height()) + 4
        short = int(ends[self.LONG - 1]) + 2 if len(ends) > self.LONG + 2 else full     # never through a line
        if self.more is None and short < full:
            self.more = button("Show all")
            self.more.setObjectName("textButton")
            self.more.setCheckable(True)
            self.more.toggled.connect(lambda _on: self._fold())
            self.column.addWidget(self.more, 0, Qt.AlignLeft)
        if self.more is not None:
            self.more.setText("Show less" if self.more.isChecked() else "Show all")
            self.more.setVisible(short < full)
            self.text.setFixedHeight(full if self.more.isChecked() else short)


class ComposerText(QTextEdit):
    submitted = Signal()
    escaped = Signal()
    focus_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.setObjectName("composerText")
        self.setAcceptRichText(False)
        self.setTabChangesFocus(True)
        self.setPlaceholderText("Write a message")
        self.setAccessibleName("Write a message. Enter sends it, Shift and Enter starts a new line")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(self._fit)

    def _fit(self, *_args) -> None:
        line = QFontMetricsF(self.font()).height() + 1
        self.setFixedHeight(int(min(6 * line, max(line, self.document().size().height()))) + 3)

    def showEvent(self, event):
        super().showEvent(event)
        self._fit()                     # the font is only known now

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ShiftModifier:
            self.submitted.emit()
        elif event.key() == Qt.Key_Escape:
            self.escaped.emit()
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.focus_changed.emit(True)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.focus_changed.emit(False)


class ChatPage(QWidget):
    SIDE_WIDTH, DETAILS_HEIGHT = 250, 270
    READING_WIDTH = 760
    FACTS = ("Last message", "Messages", "About", "Style", "Saved")

    def __init__(self, store, session):
        super().__init__()
        self.store, self.session = store, session
        self.turns: list[Turn] = []
        self._stick = True              # stay at the end while an answer is written
        self._build()
        session.list_changed.connect(self.load_list)
        session.opened.connect(self._opened)
        session.messages_changed.connect(self._sync)
        session.progress.connect(self._grow)
        session.state_changed.connect(self._show_state)
        theme.changed.connect(self._fit_turns)
        self.load_list()
        self._opened()

    # -- building ------------------------------------------------------------------------
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.panes = PaneSplitter(self.store, "chat_side", keep=1)
        outer.addWidget(self.panes)
        self.browser = self._build_browser()
        outer.addWidget(self.browser)
        self.browser.hide()
        main = QWidget()
        main.setMinimumWidth(430)                       # room to write beside the style and Send
        self.panes.addWidget(main)
        self.side = self._build_side()
        self.panes.addWidget(self.side)
        self.panes.setStretchFactor(0, 1)
        self.panes.setStretchFactor(1, 0)
        self.panes.place(self.SIDE_WIDTH)
        body = QVBoxLayout(main)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        head = QWidget()
        head.setFixedHeight(56)
        row = QHBoxLayout(head)
        row.setContentsMargins(18, 0, 16, 0)
        row.setSpacing(8)
        self.title = ElideLabel("", "h3")
        row.addWidget(self.title, 1)
        self.dot = StateDot()
        row.addWidget(self.dot)
        self.model = label("", "muted")
        row.addWidget(self.model)
        row.addSpacing(4)
        self.new_button = icon_button("plus", "New chat")
        self.new_button.clicked.connect(lambda: self.start())
        row.addWidget(self.new_button)
        self.panel_button = icon_button("panel", "Show details and your chats")
        self.panel_button.clicked.connect(lambda: self.show_side(True))
        row.addWidget(self.panel_button)
        body.addWidget(head)
        body.addWidget(divider())

        self.empty = QWidget()
        centre = QVBoxLayout(self.empty)
        centre.setContentsMargins(20, 20, 20, 20)
        centre.setSpacing(16)
        centre.addStretch()
        heading = label("What do you want to write?", "h1", True)
        heading.setAlignment(Qt.AlignCenter)
        centre.addWidget(heading)
        self.starters = QBoxLayout(QBoxLayout.LeftToRight)
        self.starters.setSpacing(8)
        self.starters.addStretch()
        for text, style, start in STARTERS:
            item = button(text)
            item.clicked.connect(lambda _on=False, s=style, t=start: self._begin(s, t))
            self.starters.addWidget(item, 0, Qt.AlignCenter)
        self.starters.addStretch()
        centre.addLayout(self.starters)
        centre.addStretch()
        body.addWidget(self.empty, 1)

        self.area = SoftScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.area.setAccessibleName("Conversation")
        self.area.viewport().setAutoFillBackground(False)
        page = QWidget()
        page.setObjectName("page")
        across = QHBoxLayout(page)
        across.setContentsMargins(20, 18, 16, 18)
        self.sheet = QWidget()
        self.sheet.setMaximumWidth(self.READING_WIDTH)
        across.addWidget(self.sheet)
        self.column = QVBoxLayout(self.sheet)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(14)
        self.live = Turn(Message("assistant", ""))
        self.column.addWidget(self.live)
        self.wait = label("", "muted", True)
        self.column.addWidget(self.wait)
        self.error = label("", "error", True)
        self.column.addWidget(self.error)
        self.tools = QWidget()
        tools = QHBoxLayout(self.tools)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(4)
        self.copy = self._tool("Copy", "copy", self._copy)
        self.again = self._tool("Try again", "refresh", self.session.again)
        self.shorter = self._tool("Shorter", "concise", lambda: self._ask("Make it shorter."))
        for item in (self.copy, self.again, self.shorter):
            tools.addWidget(item)
        tools.addStretch()
        self.column.addWidget(self.tools)
        self.questions = QWidget()
        ready = QHBoxLayout(self.questions)
        ready.setContentsMargins(0, 0, 0, 0)
        ready.setSpacing(8)
        ready.addStretch()
        for text, question in QUESTIONS:
            item = button(text)
            item.clicked.connect(lambda _on=False, q=question: self._ask(q))
            ready.addWidget(item)
        self.column.addWidget(self.questions)
        self.column.addStretch()
        self.area.setWidget(page)
        body.addWidget(self.area, 1)
        bar = self.area.verticalScrollBar()
        bar.valueChanged.connect(lambda value: setattr(self, "_stick", value >= bar.maximum() - 8))
        bar.rangeChanged.connect(lambda _low, high: self._stick and bar.setValue(high))

        below = QVBoxLayout()
        below.setContentsMargins(16, 4, 16, 14)
        below.setSpacing(6)
        self.note = label("", "muted", True)
        below.addWidget(self.note)
        self.composer = QFrame()
        self.composer.setObjectName("composer")
        line = QHBoxLayout(self.composer)
        line.setContentsMargins(14, 7, 7, 7)
        line.setSpacing(6)
        words = QVBoxLayout()
        words.setContentsMargins(0, 7, 0, 7)        # one line sits level with the buttons
        self.input = ComposerText()
        self.input.submitted.connect(self._send)
        self.input.escaped.connect(self.session.stop)
        self.input.textChanged.connect(self._show_send)
        self.input.focus_changed.connect(self._show_focus)
        BottomFade(self.input, "field")
        words.addWidget(self.input, 0, Qt.AlignVCenter)
        line.addLayout(words, 1)
        self.style_choice = SelectField()
        self.style_choice.setObjectName("quiet")
        self.style_choice.setAccessibleName("How to answer")
        for key, style in STYLES.items():
            self.style_choice.addItem(style[0], key)
        self.style_choice.currentIndexChanged.connect(self._style_chosen)
        line.addWidget(self.style_choice, 0, Qt.AlignBottom)
        self.send_button = button("Send", True)
        self.send_button.clicked.connect(self._send)
        line.addWidget(self.send_button, 0, Qt.AlignBottom)
        self.stop_button = button("Stop")
        self.stop_button.clicked.connect(self.session.stop)
        line.addWidget(self.stop_button, 0, Qt.AlignBottom)
        below.addWidget(self.composer)
        body.addLayout(below)
        self.panel_button.setVisible(self.side.isHidden())
        self.empty.installEventFilter(self)
        self.area.viewport().installEventFilter(self)
        self._show_send()

    def _build_side(self) -> QWidget:
        """Details of the open chat above, all chats below. Either can be folded, and the whole panel closed."""
        side = QWidget()
        side.setMinimumWidth(200)
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 0, 0, 0)
        close = icon_button("close", "Close this panel")
        close.clicked.connect(lambda: self.show_side(False))
        self.close_side = close
        self.details = Section("Details", 56, close)
        self.all_button = icon_button("expand", "Show only the list of chats")
        self.all_button.clicked.connect(lambda: self.show_browser(True))
        self.chats = Section("Chats", 44, self.all_button)
        self.halves = PaneSplitter(self.store, "chat_details", orientation=Qt.Vertical)
        for section in (self.details, self.chats):
            self.halves.addWidget(section)
            section.toggled.connect(lambda s=section: self._fold(s))
        self.halves.setStretchFactor(0, 0)
        self.halves.setStretchFactor(1, 1)
        column.addWidget(self.halves)

        inside = QVBoxLayout(self.details.body)
        inside.setContentsMargins(0, 0, 0, 0)
        area = SoftScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setAccessibleName("Details of this chat")
        area.viewport().setAutoFillBackground(False)
        inside.addWidget(area)
        page = QWidget()
        page.setObjectName("page")
        area.setWidget(page)
        facts = QVBoxLayout(page)
        facts.setContentsMargins(14, 0, 14, 10)
        facts.setSpacing(3)
        self.full_title = label("", "h3", True)
        facts.addWidget(self.full_title)
        facts.addSpacing(5)
        self.facts = {}
        for name in self.FACTS:
            line = QHBoxLayout()
            line.setContentsMargins(0, 2, 0, 2)
            line.setSpacing(12)
            line.addWidget(label(name, "muted"))
            self.facts[name] = ElideLabel("", "small")
            self.facts[name].setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            line.addWidget(self.facts[name], 1)
            facts.addLayout(line)
        facts.addSpacing(8)
        self.delete_button = button("Delete chat", icon_name="trash")
        self.delete_button.setObjectName("danger")
        self.delete_button.setIcon(icon("trash", "bad"))
        self.delete_button.clicked.connect(self._delete)
        facts.addWidget(self.delete_button, 0, Qt.AlignLeft)
        facts.addStretch()

        inside = QVBoxLayout(self.chats.body)
        inside.setContentsMargins(6, 0, 6, 6)
        self.list = self._chat_list(ChatRowPainter)
        inside.addWidget(self.list)
        side.setVisible(self.store.get_pref("chat_side_open", "true") == "true")
        folded = self.store.get_pref("chat_side_folded", "")
        for section in (self.details, self.chats):
            section.set_open(section.name != folded)
        self._share_height()
        return side

    def _build_browser(self) -> QWidget:
        """Only the list of chats, over the whole page."""
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(28, 22, 28, 16)
        column.setSpacing(12)
        new = button("New chat", icon_name="plus")
        new.clicked.connect(lambda: self.start())
        self.close_browser = icon_button("close", "Back to the open chat (Esc)")
        self.close_browser.clicked.connect(lambda: self.show_browser(False))
        self.chat_count = label("", "muted")
        column.addLayout(page_heading("Chats", self.chat_count, new, self.close_browser))
        self.wide_list = self._chat_list(WideChatRowPainter)
        column.addWidget(self.wide_list, 1)
        QShortcut(QKeySequence("Esc"), page, activated=lambda: self.show_browser(False), context=Qt.WidgetWithChildrenShortcut)
        return page

    def _chat_list(self, painter) -> RowList:
        rows = RowList(painter, "Your chats")
        rows.itemClicked.connect(lambda item: self._open(item.data(Qt.UserRole).key))
        rows.itemActivated.connect(lambda item: self._open(item.data(Qt.UserRole).key))     # Enter
        BottomFade(rows)
        return rows

    # -- what is on screen ---------------------------------------------------------------
    def show_side(self, on: bool) -> None:
        self.store.set_pref("chat_side_open", "true" if on else "false")
        if on:
            self.panes.place(self.SIDE_WIDTH)
        self.side.setVisible(on)
        self.panel_button.setVisible(not on)        # one way to close it and one to open it, in the same corner
        (self.close_side if on else self.input).setFocus()

    def _fold(self, section: Section) -> None:
        """Fold or unfold one half. Folding the only open one opens the other, so the panel is never empty."""
        other = self.chats if section is self.details else self.details
        section.set_open(not section.open)
        if not section.open:
            other.set_open(True)
        folded = next((s.name for s in (self.details, self.chats) if not s.open), "")
        self.store.set_pref("chat_side_folded", folded)
        self._share_height()

    def _share_height(self) -> None:
        """Give the room of a folded half to the other one."""
        both = self.details.open and self.chats.open
        self.halves.handle(1).setEnabled(both)          # nothing to resize while one of them is folded
        if both:
            self.halves.place(self.DETAILS_HEIGHT)
        else:
            self.halves.setSizes([10_000 if s.open else s.line for s in (self.details, self.chats)])

    def show_browser(self, on: bool) -> None:
        self.panes.setVisible(not on)
        self.browser.setVisible(on)
        (self.wide_list if on else self.input).setFocus()

    def _tool(self, text, icon_name, action):
        item = button(text)
        item.setObjectName("textButton")
        item.setIcon(icon(icon_name, "mut"))
        item.clicked.connect(lambda _on=False: action())
        return item

    # -- the list ------------------------------------------------------------------------
    def load_list(self) -> None:
        self._listed = self.session.listed()
        rows, wide, group = [], [], None
        for chat in self._listed:
            name = group_name(chat.updated_at)
            if name != group:
                rows.append(Row(name, heading=True))
                wide.append(Row(name, heading=True))
                group = name
            saved = chat.id is not None
            rows.append(Row(chat.title, hint="" if saved else "Not saved", key=self._key(chat)))
            at = clock_text(chat.updated_at) if name in ("Today", "Yesterday") else day_text(chat.updated_at)
            wide.append(Row(chat.title, f"{chat.size} message{'' if chat.size == 1 else 's'}" if saved else "Not saved",
                            hint=at, key=self._key(chat)))
        for shown, content in ((self.list, rows), (self.wide_list, wide)):
            place = shown.verticalScrollBar().value()
            shown.fill(content or [Row("No chats yet", heading=True)])
            shown.select(self._key(self.session.chat))
            shown.verticalScrollBar().setValue(place)
        count = len(self._listed)
        self.chat_count.setText(f"{count:,} chat{'' if count == 1 else 's'}. Click one to open it.")

    @staticmethod
    def _key(chat):
        return chat.id if chat.id is not None else f"memory-{id(chat)}"

    def _open(self, key) -> None:
        chat = next((c for c in self._listed if self._key(c) == key), None)
        if chat is None:
            return
        if not self.session.open(chat):
            self.list.select(self._key(self.session.chat))
            self.wide_list.select(self._key(self.session.chat))
            MessageBox.warning(self, "Chat not opened", "This chat cannot be read. The key it was saved with is missing or has changed.")
            return
        self.show_browser(False)

    def _delete(self) -> None:
        if MessageBox.question(self, "Delete chat", "Delete this chat? This cannot be undone.",
                               MessageBox.Yes | MessageBox.No, MessageBox.No) == MessageBox.Yes:
            self.session.delete()

    # -- writing -------------------------------------------------------------------------
    def start(self, messages: list[Message] | None = None, text: str = "", style: str | None = None) -> None:
        """Begin a new chat, about `messages` if there are any, and send `text` if there is any."""
        self.show_browser(False)
        self.session.new(messages, style)
        if text:
            self.session.send(text)
        self.input.setFocus()

    def _begin(self, style: str, text: str) -> None:
        self.style_choice.setCurrentIndex(self.style_choice.findData(style))
        self.input.setPlainText(text)
        self.input.moveCursor(QTextCursor.End)
        self.input.setFocus()

    def _style_chosen(self, *_args) -> None:
        self.session.set_style(self.style_choice.currentData())
        self._show_details()

    def _send(self) -> None:
        if self._ask(self.input.toPlainText()):
            self.input.clear()

    def _ask(self, text: str) -> bool:
        self._stick = True
        return self.session.send(text)

    def _copy(self) -> None:
        if self.turns:
            QApplication.clipboard().setText(self.turns[-1].text.toPlainText())
            self.copy.setText("Copied")
            QTimer.singleShot(1500, self.copy, lambda: self.copy.setText("Copy"))

    # -- showing -------------------------------------------------------------------------
    def _opened(self) -> None:
        self._stick = True
        index = self.style_choice.findData(self.session.chat.style)
        self.style_choice.setCurrentIndex(max(0, index))
        self._sync()
        for shown in (self.list, self.wide_list):
            shown.select(self._key(self.session.chat))

    def _sync(self) -> None:
        """Show the messages of the open chat, leaving alone those that are already on screen."""
        messages = self.session.chat.messages
        self.sheet.setUpdatesEnabled(False)
        for turn in [t for t in self.turns if not any(t.message is m for m in messages)]:
            self.turns.remove(turn)
            turn.hide()
            turn.deleteLater()
        for message in messages[len(self.turns):]:
            turn = Turn(message)
            self.column.insertWidget(len(self.turns), turn)
            self.turns.append(turn)
        self._fit_turns()
        self._show_state()
        self.sheet.setUpdatesEnabled(True)

    def _grow(self, text: str) -> None:
        self.live.show_answer(text)
        self._show_state()

    def _show_state(self) -> None:
        session, messages = self.session, self.session.chat.messages
        busy, writing = session.busy, session.state == "writing"
        last = messages[-1].role if messages else ""
        self.empty.setVisible(not messages)
        self.area.setVisible(bool(messages))
        for turn in self.turns:
            turn.setVisible(turn.message is not session.replacing)
        self.live.setVisible(writing)
        if not writing:
            self.live.show_answer("")
        self.wait.setText(WAITING.get(session.state, ""))
        self.wait.setVisible(busy and not writing)
        self.error.setText(session.error)
        self.error.setVisible(bool(session.error))
        self.tools.setVisible(not busy and session.chat.started)
        self.copy.setVisible(last == "assistant")
        self.shorter.setVisible(last == "assistant")
        self.questions.setVisible(bool(messages) and all(m.role == "source" for m in messages))
        self.title.setText(session.chat.title or "New chat")
        self._show_details()
        self._show_model()
        notes = []
        if session.left_out:
            notes.append("This chat is long, so the model no longer sees its oldest messages.")
        if session.chat.private:
            notes.append("New messages in this chat are not saved.")
        self.note.setText(" ".join(notes))
        self.note.setVisible(bool(notes))
        self._show_send()

    def _show_details(self) -> None:
        chat = self.session.chat
        source = next((m for m in chat.messages if m.role == "source"), None)
        app = split_source(source.app)[0] if source and source.app else ""
        self.full_title.setText(chat.title or "New chat")
        values = (when(chat.updated_at) if chat.updated_at else "None yet", f"{chat.size}",
                  f"Text from {app}" if app else "Selected text" if source else "No selected text", STYLES[chat.style][0],
                  ("Only the first part" if chat.id is not None else "No") if chat.private
                  else "Yes, encrypted" if chat.id is not None else "Not yet")
        for name, value in zip(self.FACTS, values):
            self.facts[name].setText(value)
        self.delete_button.setVisible(chat.started)

    def _show_model(self) -> None:
        model = self.store.active_profile().model
        name = " ".join(model.split()).removesuffix(":latest")
        name = name if len(name) <= 28 else name[:27] + "…"
        ready = bool(model) and self.session.answered_by == model    # only after it has really answered
        self.dot.show_role("bad" if self.session.error else "ok" if ready else "off")
        self.model.setText(f"{name} is ready" if ready and not self.session.error else name or "No model chosen")
        self.model.setToolTip(model)

    def _show_send(self) -> None:
        busy = self.session.busy
        self.send_button.setVisible(not busy)
        self.stop_button.setVisible(busy)
        self.send_button.setEnabled(bool(self.input.toPlainText().strip()))

    def _show_focus(self, on: bool) -> None:
        self.composer.setProperty("active", on)
        self.composer.style().unpolish(self.composer)
        self.composer.style().polish(self.composer)

    def _fit_turns(self, *_args) -> None:
        room = min(self.READING_WIDTH, self.area.viewport().width() - 36)
        for turn in self.turns:
            turn.fit(room)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._show_state()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Resize:           # the window or the edge between the panes moved
            if watched is self.empty:
                self.starters.setDirection(QBoxLayout.LeftToRight if self.empty.width() >= 640 else QBoxLayout.TopToBottom)
            else:
                self._fit_turns()
        return super().eventFilter(watched, event)
