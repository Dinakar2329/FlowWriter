"""The small card beside the selected text: waiting, the result to review, a custom instruction, or an error."""
from __future__ import annotations

from difflib import SequenceMatcher
import math
import re

from PySide6.QtCore import QPoint, QPropertyAnimation, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QPainter, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

from .dashboard_widgets import ElideLabel, IconView
from .glass import paint_shadow
from .icons import action_tile, icon
from .radial import clamp_into, screen_bounds
from .labels import CUT_WARNING
from .reply import GAP
from .theme import theme

CORRECTIONS = frozenset({"rephrase", "fix grammar"})    # tools that keep the text, so single changes can be shown
MAX_COMPARED_WORDS = 3000


def changed_words(before: str, after: str) -> tuple[list[tuple[int, int]], int] | None:
    """Where `after` differs from `before`, as (start, end) places, and the number of changes.

    None means that most of the text is new, so marking single words would not help.
    """
    old, new = before.split(), list(re.finditer(r"\S+", after))
    if len(old) + len(new) > MAX_COMPARED_WORDS:
        return None
    matcher = SequenceMatcher(None, old, [word.group() for word in new], autojunk=False)
    if matcher.ratio() < .4:
        return None
    changes = [code for code in matcher.get_opcodes() if code[0] != "equal"]
    return [(new[code[3]].start(), new[code[4] - 1].end()) for code in changes if code[4] > code[3]], len(changes)


def mark_changes(edit: QTextEdit, places) -> None:
    """Colour the changed words. This is only drawn on top: the text itself stays plain."""
    marks = []
    for start, end in places:
        mark = QTextEdit.ExtraSelection()
        mark.cursor = QTextCursor(edit.document())
        mark.cursor.setPosition(start)
        mark.cursor.setPosition(end, QTextCursor.KeepAnchor)
        mark.format.setBackground(theme.color("mark"))
        marks.append(mark)
    edit.setExtraSelections(marks)


def gap_places(text: str) -> list[tuple[int, int]]:
    return [found.span() for found in GAP.finditer(text)]


def reply_status(text: str, latency_ms: int | None) -> str:
    """The line under a drafted reply: what is still to be filled in."""
    gaps = len(gap_places(text))
    return result_status("Reply", "", text, latency_ms or None)[0] + (f", {gaps} gap{'' if gaps == 1 else 's'} to fill in" if gaps else "")


def result_status(name: str, source: str, text: str, latency_ms: int | None) -> tuple[str, list]:
    """The line under a finished result, and the changed places to mark when the tool only corrects."""
    status = "Ready" if latency_ms is None else f"Ready in {latency_ms / 1000:.1f} s"
    found = changed_words(source, text) if source and name.strip().casefold() in CORRECTIONS else None
    if not found:
        return status, []
    places, count = found
    return status + (f", {count} change{'' if count == 1 else 's'}" if count else ", no changes needed"), places


class PreviewPopupCard(QWidget):
    approved = Signal(str)
    copied = Signal(str)
    custom_submitted = Signal(str)
    reply_submitted = Signal(str)       # what the user wants to answer; may be empty
    note_requested = Signal()           # go back and change that
    retry_requested = Signal()
    full_view_requested = Signal()
    continue_requested = Signal(str)  # take this result into a chat
    cancelled = Signal()  # user dismissed the card (x / Cancel / Esc)

    CARD_WIDTH = 480
    SHADOW_MARGIN = 24  # transparent margin that holds the drop shadow
    WIDTH = CARD_WIDTH + 2 * SHADOW_MARGIN
    PREVIEW_MIN_H, PREVIEW_MAX_H = 44, 240
    MAX_ASKS = 5

    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(self.WIDTH)

        self._state = "idle"  # idle | custom | reply | loading | streaming | result | error
        self._reply = False   # the result answers a message, so there is nothing to replace
        self._latency: int | None = None
        self._anchor = QPoint()
        self._drag_offset: QPoint | None = None
        self._user_moved = False

        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(140)

        self._build_ui()
        self.setFocusPolicy(Qt.ClickFocus)
        theme.changed.connect(self.update)

        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self._on_cancel)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._on_primary)
        QShortcut(QKeySequence("Ctrl+J"), self, activated=self._continue)

    # -- UI construction ---------------------------------------------------------
    def _icon_button(self, name: str, label: str, action) -> QPushButton:
        button = QPushButton()
        button.setObjectName("iconButton")
        button.setIcon(icon(name, "mut"))
        button.setIconSize(QSize(18, 18))
        button.setFixedSize(34, 34)
        button.setToolTip(label)
        button.setAccessibleName(label)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(action)
        return button

    def _button(self, text: str, action, primary: bool = False) -> QPushButton:
        button = QPushButton(text)
        if primary:
            button.setObjectName("primary")
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(action)
        return button

    def _build_ui(self) -> None:
        m = self.SHADOW_MARGIN
        outer = QVBoxLayout(self)
        outer.setContentsMargins(m, m, m, m)
        self.card = QFrame()
        self.card.setObjectName("popup")
        outer.addWidget(self.card)

        body = QVBoxLayout(self.card)
        body.setContentsMargins(14, 12, 14, 12)
        body.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(10)
        self.tile = IconView(action_tile("Custom"), 28)
        header.addWidget(self.tile)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        self.title_label = ElideLabel("", "h3")
        self.status_label = ElideLabel("", "muted")
        titles.addWidget(self.title_label)
        titles.addWidget(self.status_label)
        header.addLayout(titles, 1)
        self.close_btn = self._icon_button("close", "Close (Esc)", self._on_cancel)
        header.addWidget(self.close_btn)
        body.addLayout(header)

        self.progress = QProgressBar()
        self.progress.setObjectName("waiting")
        self.progress.setRange(0, 0)  # indeterminate
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(3)
        body.addWidget(self.progress)

        self.asks_label = QLabel("")
        self.asks_label.setObjectName("body")
        self.asks_label.setTextFormat(Qt.PlainText)
        self.asks_label.setWordWrap(True)
        self.asks_label.setContentsMargins(4, 0, 4, 2)
        self.asks_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.addWidget(self.asks_label)

        self.prompt_input = QLineEdit()
        self.prompt_input.returnPressed.connect(self._on_submit_custom)
        body.addWidget(self.prompt_input)

        self.preview_box = QTextEdit()
        self.preview_box.setObjectName("reading")
        self.preview_box.setAcceptRichText(False)
        self.preview_box.setTabChangesFocus(True)
        self.preview_box.setAccessibleName("Result, you can edit it")
        self.preview_box.document().setDocumentMargin(4)
        self.preview_box.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.preview_box.textChanged.connect(self._mark_gaps)
        body.addWidget(self.preview_box)

        self.error_label = QLabel("")
        self.error_label.setObjectName("error")
        self.error_label.setTextFormat(Qt.PlainText)
        self.error_label.setWordWrap(True)
        body.addWidget(self.error_label)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.again_btn = self._icon_button("refresh", "Try again", self.retry_requested.emit)
        self.full_btn = self._icon_button("expand", "Full view", self.full_view_requested.emit)
        self.chat_btn = self._icon_button("chat", "Continue in chat (Ctrl+J)", self._continue)
        footer.addWidget(self.full_btn)
        footer.addWidget(self.chat_btn)
        footer.addWidget(self.again_btn)
        self.note_btn = self._icon_button("edit", "Change what you want to say", self.note_requested.emit)
        footer.addWidget(self.note_btn)
        self.hint_label = ElideLabel("Leave it empty to get a draft with gaps", "muted")
        self.hint_label.setContentsMargins(4, 0, 0, 0)
        footer.addWidget(self.hint_label, 1)
        footer.addStretch()
        self.cancel_btn = self._button("Cancel", self._on_cancel)
        self.copy_btn = self._button("Copy", self._on_copy)
        self.primary_btn = self._button("Replace", self._on_primary, primary=True)
        for button in (self.cancel_btn, self.copy_btn, self.primary_btn):
            footer.addWidget(button)
        body.addLayout(footer)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        paint_shadow(painter, QRectF(self.card.geometry()), 14)

    # -- states ------------------------------------------------------------------
    def _set_visible_parts(
        self,
        *,
        progress: bool = False,
        prompt: bool = False,
        preview: bool = False,
        error: bool = False,
        cancel: bool = False,
        copy: bool = False,
        primary: bool = False,
        asks: bool = False,
    ) -> None:
        for part, shown in (
            (self.progress, progress), (self.prompt_input, prompt), (self.preview_box, preview),
            (self.error_label, error), (self.cancel_btn, cancel), (self.copy_btn, copy and not self._reply),
            (self.asks_label, asks and bool(self.asks_label.text())), (self.hint_label, self._state == "reply"),
            (self.note_btn, copy and self._reply),
            (self.again_btn, copy), (self.full_btn, copy), (self.chat_btn, copy), (self.primary_btn, primary),
        ):
            part.setVisible(shown)

    def _set_title(self, name: str) -> None:
        self.title_label.setText(name)
        self.tile.picture = action_tile(name)
        self.tile.update()

    def _set_primary(self, text: str, tip: str = "", enabled: bool = True) -> None:
        self.primary_btn.setText(text)
        self.primary_btn.setToolTip(tip)
        self.primary_btn.setEnabled(enabled)

    def show_custom_prompt_mode(self, anchor: QPoint) -> None:
        self._state = "custom"
        self._set_title("Custom")
        self.status_label.setText("Say what to do with the selected text")
        self._set_input("", "e.g. Make it shorter and more polite", "Your instruction")
        self._set_primary("Run")
        self._set_visible_parts(prompt=True, primary=True)
        self._present(anchor, focus_input=True)

    def _set_input(self, text: str, hint: str, name: str) -> None:
        self.prompt_input.setText(text)
        self.prompt_input.setPlaceholderText(hint)
        self.prompt_input.setAccessibleName(name)

    def show_reply(self, anchor: QPoint, sender: str, asks, note: str = "") -> None:
        """What a message asks, and one line for what the user wants to answer."""
        self._state = "reply"
        self._set_title("Reply")
        self.status_label.setText(f"{sender} asks" if sender and asks else "They ask" if asks else "No question found in this message")
        shown = [ask if len(ask) <= 170 else ask[:169].rstrip() + "…" for ask in asks[:self.MAX_ASKS]]
        lines = [f"{number}.  {ask}" if len(asks) > 1 else ask for number, ask in enumerate(shown, 1)]
        if len(asks) > len(shown):
            lines.append(f"and {len(asks) - len(shown)} more")
        self.asks_label.setText("\n".join(lines))
        self._set_input(note, "What do you want to say?", "What do you want to say?")
        self._set_primary("Write draft")
        self._set_visible_parts(prompt=True, primary=True, asks=True)
        self._present(anchor, focus_input=True)

    def show_loading(self, anchor: QPoint, label: str) -> None:
        self._state = "loading"
        self._set_title(label)
        self.status_label.setText("Waiting for the model")
        self.cancel_btn.setText("Cancel")
        self._set_visible_parts(progress=True, cancel=True)
        self._present(anchor)

    def show_slow(self) -> None:
        if self._state == "loading":
            self.status_label.setText("The model may be loading. This can take a minute or two.")

    def show_thinking(self) -> None:
        """The model is reasoning before it writes (common with local reasoning models)."""
        if self._state == "loading":
            self.status_label.setText("Thinking")

    def show_stream(self, text: str) -> None:
        """Show the reply as it is written. The card stays cancellable and cannot replace yet."""
        if self._state not in ("loading", "streaming"):
            return
        first = self._state == "loading"
        self._state = "streaming"
        self.status_label.setText("Writing")
        self.preview_box.setReadOnly(True)
        self._set_text(text)
        bar = self.preview_box.verticalScrollBar()
        bar.setValue(bar.maximum())  # follow the newest words
        before = self.preview_box.height()
        self._fit_preview_height(grow_only=not first)
        self._set_visible_parts(progress=True, preview=True, cancel=True)
        if first or self.preview_box.height() != before:
            self._refit()

    def show_result(self, text: str, source: str = "", latency_ms: int | None = None, cut: bool = False, reply: bool = False) -> None:
        """`source` is the original text, given so that a correction can show what it changed. `cut`: it may be incomplete.

        `reply`: it answers the selected message, so it can be copied but not put in its place.
        """
        self._state, self._reply, self._latency = "result", reply, latency_ms
        self.preview_box.setReadOnly(False)
        self._set_text(text)
        status, places = result_status(self.title_label.text(), source, text, latency_ms)
        mark_changes(self.preview_box, places)
        self.status_label.setText(status)
        self._fit_preview_height()
        self.error_label.setText(CUT_WARNING)
        if reply:
            self._set_primary("Copy", "Copy the reply (Ctrl+Enter)")
            self._mark_gaps()
        else:
            self._set_primary("Replace anyway" if cut else "Replace", "Replace the selected text (Ctrl+Enter)")
        self._set_visible_parts(preview=True, copy=True, primary=True, error=cut)
        self._present(self._anchor)

    def show_replace_failed(self, reason="", retry=False) -> None:
        self._state = "result"
        self.status_label.setText("Not replaced")
        self.error_label.setText(reason or "The original text changed or lost focus. Your result is safe: copy it instead.")
        self.error_label.show()
        self._set_primary("Try Replace again" if retry else "Replace", enabled=retry)
        self._refit()

    def show_error(self, message: str) -> None:
        self._state = "error"
        self.status_label.setText("Could not finish")
        self.error_label.setText(message)
        self.cancel_btn.setText("Close")
        self._set_primary("Try again")
        self._set_visible_parts(error=True, cancel=True, primary=True)
        self._present(self._anchor)

    def _set_text(self, text: str) -> None:
        self.preview_box.setExtraSelections([])
        self.preview_box.setPlainText(text)

    def _mark_gaps(self) -> None:
        """Show what is still to be filled in, also while the user is filling it in."""
        if self._state == "result" and self._reply:
            text = self.preview_box.toPlainText()
            mark_changes(self.preview_box, gap_places(text))
            self.status_label.setText(reply_status(text, self._latency))

    def result_text(self) -> str:
        return self.preview_box.toPlainText()

    def _fit_preview_height(self, grow_only: bool = False) -> None:
        self.preview_box.ensurePolished()       # the reading font comes from the stylesheet
        doc = self.preview_box.document().clone()
        doc.setDefaultFont(self.preview_box.font())
        doc.setTextWidth(self.CARD_WIDTH - 2 * 15 - 12)     # card margins, and room for the scroll bar
        wanted, margin = math.ceil(doc.size().height()), doc.documentMargin()
        if wanted > self.PREVIEW_MAX_H:         # it scrolls: end on a whole line, not in the middle of one
            line = doc.documentLayout().blockBoundingRect(doc.begin()).height() / max(doc.begin().layout().lineCount(), 1)
            wanted = int(margin + line * ((self.PREVIEW_MAX_H - margin) // line))
        height = max(self.PREVIEW_MIN_H, wanted)
        if grow_only and self.preview_box.isVisible():
            height = max(height, self.preview_box.height())  # no jumping while words arrive
        self.preview_box.setFixedHeight(height)

    # -- placement -----------------------------------------------------------------
    def _present(self, anchor: QPoint, focus_input: bool = False) -> None:
        first_show = not self.isVisible()
        self._anchor = anchor
        if first_show:
            self._user_moved = False

        self._refit()
        if first_show:
            self.setWindowOpacity(0.0)
            self.show()
            self._fade.stop()
            self._fade.setStartValue(0.0)
            self._fade.setEndValue(1.0)
            self._fade.start()
            # Take the keyboard. Left in the original app, Ctrl+Enter would send the message there.
            self.raise_()
            self.activateWindow()
            QTimer.singleShot(0, self._refit)  # re-measure once real fonts/metrics exist

        if focus_input:
            self.activateWindow()
            self.prompt_input.setFocus()
        elif first_show or not self.preview_box.hasFocus():
            self.setFocus()     # otherwise Qt outlines the close button. Esc and Ctrl+Enter work from here

    def _refit(self) -> None:
        self.card.layout().activate()       # the inner one first, or the card keeps its old, taller size
        self.layout().activate()
        self.adjustSize()
        self._place()

    def _place(self) -> None:
        """Prefer just below the cursor, flip above if it won't fit, never leave the screen."""
        if self._user_moved:
            return
        bounds = screen_bounds(self._anchor)
        m = self.SHADOW_MARGIN
        w, h = self.width(), self.height()
        gap = 14

        x = self._anchor.x() - w // 2
        y = self._anchor.y() + gap - m  # below the cursor
        if y + h - m > bounds.bottom() - 8:
            y = self._anchor.y() - gap - h + m  # above the cursor

        # margin is relative to the transparent shadow border, so the visible card stays 8px in
        self.move(clamp_into(bounds, x, y, w, h, margin=8 - m))

    # -- actions ---------------------------------------------------------------------
    def _continue(self) -> None:
        if self.chat_btn.isVisible():
            self.continue_requested.emit(self.result_text())

    def _on_copy(self) -> None:
        if self._state == "result":
            self.copied.emit(self.preview_box.toPlainText())
            self.hide()

    def _on_submit_custom(self) -> None:
        text = self.prompt_input.text().strip()
        if self._state == "reply":
            self.reply_submitted.emit(text)
        elif text:
            self.custom_submitted.emit(text)

    def _on_primary(self) -> None:
        if not self.primary_btn.isEnabled():
            return
        if self._state in ("custom", "reply"):
            self._on_submit_custom()
        elif self._state == "result" and self._reply:
            self._on_copy()
        elif self._state == "result":
            final_text = self.preview_box.toPlainText()
            if final_text.strip():
                self.approved.emit(final_text)
        elif self._state == "error":
            self.retry_requested.emit()

    def _on_cancel(self) -> None:
        self.hide()
        self.cancelled.emit()

    # -- drag to move ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            self._user_moved = True

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
