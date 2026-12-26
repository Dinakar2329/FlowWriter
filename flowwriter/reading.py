"""Text that can be read, selected and copied: saved results and summaries."""
from __future__ import annotations

from PySide6.QtCore import QMimeData, QRect, QRectF, Qt
from PySide6.QtGui import QPainter, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QTextEdit

from .icons import icon
from .theme import theme


class PlainCopy(QTextEdit):
    """Copies words only, so our font and colours never end up in the user's document."""

    def createMimeDataFromSelection(self):
        data = QMimeData()
        data.setText(self.textCursor().selection().toPlainText())
        return data


class FlowText(PlainCopy):
    """Text you can select and copy, as tall as its content, so the page scrolls and not the box."""

    def __init__(self, style: str, name: str, line: int = 0):
        super().__init__()
        self.line = line                # the height of a line in pixels, or what suits the font
        self.setObjectName(style)
        self.setAccessibleName(name)
        self.setReadOnly(True)
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(self._fit)

    def show_text(self, text: str) -> None:
        self.setPlainText(text)
        cursor = QTextCursor(self.document())
        cursor.select(QTextCursor.Document)
        spacing = QTextBlockFormat()
        kind = QTextBlockFormat.FixedHeight if self.line else QTextBlockFormat.ProportionalHeight
        spacing.setLineHeight(self.line or 118, kind.value)
        cursor.mergeBlockFormat(spacing)
        self._fit()

    def _fit(self, *_args) -> None:
        self.setFixedHeight(int(self.document().size().height()) + 4)

    def wheelEvent(self, event) -> None:
        event.ignore()          # scroll the page


class SummaryView(PlainCopy):
    """A summary as one text, so a selection can run across its lines. The lines and rings are only painted."""

    READING_WIDTH = 620
    GAP = 10                            # between a dividing line and the words above and below it
    INDENT = 30                         # room for the ring beside something that is needed

    def __init__(self):
        super().__init__()
        self.setObjectName("reading")
        self.setAccessibleName("Summary")
        self.setReadOnly(True)
        self.setTabChangesFocus(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.rows: list[tuple[str, str]] = []
        theme.changed.connect(self._write)

    def show_rows(self, rows: list[tuple[str, str]]) -> None:
        """Show (kind, line) rows: lead, heading, need or point. The same rows again keep the selection."""
        if rows != self.rows:
            self.rows = list(rows)
            self._write()

    def _write(self, *_args) -> None:
        place = self.verticalScrollBar().value()
        self.clear()
        cursor = QTextCursor(self.document())
        for index, (kind, line) in enumerate(self.rows):
            block, words = QTextBlockFormat(), QTextCharFormat()
            pixels, weight = {"lead": (20, 500), "heading": (12, 500)}.get(kind, (15, 400))
            words.setFont(theme.font(pixels, weight))
            words.setForeground(theme.color("mut" if kind == "heading" else "ink"))
            block.setLineHeight(118, QTextBlockFormat.ProportionalHeight.value)
            block.setTopMargin(0 if index == 0 else 24 if kind == "heading" else 2 * self.GAP)
            block.setLeftMargin(self.INDENT if kind == "need" else 0)
            if index:
                cursor.insertBlock()
            cursor.setBlockFormat(block)
            cursor.setBlockCharFormat(words)
            cursor.insertText(line.replace("\n", "\u2028"), words)
        self._centre()
        self.verticalScrollBar().setValue(place)

    def _centre(self) -> None:
        frame = self.document().rootFrame()
        shape = frame.frameFormat()
        side = max(24, (self.viewport().width() - self.READING_WIDTH) // 2)
        if (shape.leftMargin(), shape.topMargin()) != (side, 20):
            shape.setLeftMargin(side)
            shape.setRightMargin(side)
            shape.setTopMargin(20)
            shape.setBottomMargin(24)
            frame.setFrameFormat(shape)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._centre()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        side = self.document().rootFrame().frameFormat().leftMargin()
        block = self.document().begin()
        for kind, _line in self.rows:
            if not block.isValid():
                break
            box = self.document().documentLayout().blockBoundingRect(block).translated(0, -self.verticalScrollBar().value())
            if kind in ("need", "point"):
                painter.fillRect(QRectF(side, round(box.top()) - self.GAP, self.viewport().width() - 2 * side, 1), theme.color("line"))
            if kind == "need":
                icon("circle", "mut").paint(painter, QRect(int(side), round(box.top()) + 1, 18, 18))
            block = block.next()
