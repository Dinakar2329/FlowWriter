"""An answer of the model, shown with lists, tables and code instead of the marks it was written with.

Text is one part, and every table and piece of code a part of its own, so a wide table scrolls inside its box and
the words around it stay where they are. While an answer grows, only what changed is written again.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (QAbstractTextDocumentLayout, QFont, QFontMetricsF, QPainter, QTextBlockFormat, QTextCharFormat, QTextCursor,
                           QTextFormat, QTextLength, QTextOption, QTextTableFormat)
from PySide6.QtWidgets import QSizePolicy, QTextEdit, QVBoxLayout, QWidget

from .markup import Block, parse
from .reading import FlowText, PlainCopy
from .reply import GAP as TO_FILL_IN
from .theme import theme

CODE_FONTS = ["Cascadia Mono", "Consolas", "Menlo", "DejaVu Sans Mono", "monospace"]
KIND = QTextFormat.UserProperty + 1         # what a line is, for copying
LEVEL = QTextFormat.UserProperty + 2
# One rhythm for the whole answer, in pixels.
LINE, SECTION, ITEM, CODE_LINE = 24, 14, 6, 21      # a line, and the space between sections and between list items
INDENT, PAD, ROW = 22, 12, 7                # of a list item, beside words in a table or code, above and below words in a table
TALLEST = 460                               # a longer table or piece of code scrolls inside its box
WIDEST, NARROWEST, EASY = 340, 180, 260     # a column with long text: at most, squeezed to fit, and when it has to scroll anyway
HEADINGS = {1: 14.25, 2: 12.75}             # points; smaller headings are as large as the text


def _length(text: str) -> int:
    """How many places the text takes in a document, where an emoji takes two."""
    return len(text.encode("utf-16-le")) // 2


def _look(look: str, bold: bool = False) -> QTextCharFormat:
    words = QTextCharFormat()
    if look == "code":
        words.setFontFamilies(CODE_FONTS)
        words.setFontPointSize(10)
        words.setBackground(theme.color("key"))
    elif look == "italic":
        words.setFontItalic(True)
    elif look == "mark":
        words.setForeground(theme.color("mut"))
    if bold or look == "bold":
        words.setFontWeight(QFont.Weight(600))
    return words


def _height(shape: QTextBlockFormat, pixels: int) -> QTextBlockFormat:
    shape.setLineHeight(pixels, QTextBlockFormat.FixedHeight.value)
    return shape


class TextPart(FlowText):
    """Paragraphs, headings and lists. Gaps to fill in are marked."""

    def __init__(self):
        super().__init__("reading", "Answer")
        self.setUndoRedoEnabled(False)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.blocks: list[Block] = []
        self.gaps: list[tuple[int, int]] = []
        self._before: list[tuple] = []              # how the document was before each block was written

    def show_blocks(self, blocks: list[Block], again: bool = False) -> None:
        same = 0
        while not again and same < min(len(blocks), len(self.blocks)) and blocks[same] == self.blocks[same]:
            same += 1
        if again or same < max(len(blocks), len(self.blocks)):
            # The space above a line depends on what is above it, and an empty line on what is below it.
            same = max(0, same - 1)
            self.blocks = list(blocks)
            self._write(same)

    def _write(self, same: int) -> None:
        chosen = self.textCursor()
        picked = (chosen.anchor(), chosen.position()) if chosen.hasSelection() else None
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()                     # one layout for all of it
        place, gaps, line, words = self._before[same] if same < len(self._before) else (0, 0, QTextBlockFormat(), QTextCharFormat())
        cursor.setPosition(place)
        cursor.movePosition(QTextCursor.End, QTextCursor.KeepAnchor)
        cursor.removeSelectedText()
        cursor.setBlockFormat(line)
        cursor.setBlockCharFormat(words)
        del self.gaps[gaps:], self._before[same:]
        for index in range(same, len(self.blocks)):
            block = self.blocks[index]
            self._before.append((cursor.position(), len(self.gaps), cursor.blockFormat(), cursor.blockCharFormat()))
            if index:
                cursor.insertBlock()
            cursor.setBlockFormat(self._shape(index))
            look = QTextCharFormat()
            if block.kind in ("blank", "rule"):
                look.setFontPointSize(1)            # no taller than the space it stands for
            cursor.setBlockCharFormat(look)
            cursor.setCharFormat(look)
            if block.marker:
                cursor.insertText(block.marker + "\t", _look("mark"))
            self._write_runs(cursor, block)
        cursor.endEditBlock()
        if picked:
            last = self.document().characterCount() - 1
            chosen = self.textCursor()
            chosen.setPosition(min(picked[0], last))
            chosen.setPosition(min(picked[1], last), QTextCursor.KeepAnchor)
            self.setTextCursor(chosen)
        self._mark()
        self._fit()
        self.viewport().update()

    def _shape(self, index: int) -> QTextBlockFormat:
        """Where a line stands. Sections are equally far apart, whether or not the model left a line empty between them."""
        block, shape = self.blocks[index], QTextBlockFormat()
        above = self.blocks[index - 1] if index else None
        below = self.blocks[index + 1] if index + 1 < len(self.blocks) else None
        shape.setProperty(KIND, block.kind)
        shape.setProperty(LEVEL, block.level)
        if block.kind in ("blank", "rule"):
            inside_list = block.kind == "blank" and above and below and above.kind == below.kind == "item"
            return _height(shape, ITEM if inside_list else 2 * SECTION if block.kind == "rule" else SECTION)
        _height(shape, LINE + 2 if block.kind == "heading" and block.level in HEADINGS else LINE)
        if above and above.kind not in ("blank", "rule"):
            if block.kind == above.kind == "item":
                shape.setTopMargin(ITEM)
            elif block.kind != above.kind or block.kind == "heading":
                shape.setTopMargin(0 if block.kind == "text" and block.level else SECTION)      # an item that goes on
        if block.kind == "item":
            shape.setLeftMargin(INDENT * (block.level + 1))
            shape.setTextIndent(-INDENT)
            shape.setTabPositions([QTextOption.Tab(INDENT, QTextOption.LeftTab)])
        elif block.kind == "text":
            shape.setLeftMargin(INDENT * block.level)
        elif block.kind == "quote":
            shape.setLeftMargin(PAD + 2)
        return shape

    def _write_runs(self, cursor, block: Block) -> None:
        for text, look in block.runs:
            words = _look(look, block.kind == "heading")
            if block.kind == "heading" and look != "code" and block.level in HEADINGS:
                words.setFontPointSize(HEADINGS[block.level])
            if block.kind == "quote":
                words.setForeground(theme.color("mut"))
            start = cursor.position()
            cursor.insertText(text, words)
            if look != "code":                      # [dbo] in code is a name, not a gap
                self.gaps += [(start + _length(text[:gap.start()]), start + _length(text[:gap.end()])) for gap in TO_FILL_IN.finditer(text)]

    def _mark(self) -> None:
        marks = []
        for start, end in self.gaps:
            mark = QTextEdit.ExtraSelection()
            mark.cursor = QTextCursor(self.document())
            mark.cursor.setPosition(start)
            mark.cursor.setPosition(end, QTextCursor.KeepAnchor)
            mark.format.setBackground(theme.color("mark"))
            marks.append(mark)
        self.setExtraSelections(marks)

    def words(self, start: int = 0, end: int | None = None) -> str:
        """The text to paste elsewhere. Items of a list keep a "- " or their number."""
        end = self.document().characterCount() - 1 if end is None else end
        out, block = [], self.document().findBlock(start)
        while block.isValid() and block.position() <= end:
            raw, shape = block.text().encode("utf-16-le"), block.blockFormat()
            low, high = max(0, start - block.position()), max(0, min(end - block.position(), len(raw) // 2))
            text = raw[2 * low:2 * high].decode("utf-16-le", "ignore")
            if low == 0 and shape.property(KIND) == "item":
                marker, tab, rest = text.partition("\t")
                text = "  " * int(shape.property(LEVEL)) + ("-" if marker == "•" else marker) + (" " + rest if tab else "")
            out.append(text)
            block = block.next()
        return "\n".join(out).replace("\u2028", "\n").replace("\xa0", " ")

    def createMimeDataFromSelection(self):
        data, chosen = super().createMimeDataFromSelection(), self.textCursor()
        data.setText(self.words(chosen.selectionStart(), chosen.selectionEnd()))
        return data

    def paintEvent(self, event) -> None:
        painter, block = QPainter(self.viewport()), self.document().begin()
        for part in self.blocks:
            if part.kind == "rule" and block.isValid():
                middle = self.document().documentLayout().blockBoundingRect(block).center().y()
                painter.fillRect(QRectF(0, round(middle), self.viewport().width(), 1), theme.color("line"))
            block = block.next()
        painter.end()
        super().paintEvent(event)


class BoxPart(PlainCopy):
    """Something in a box as large as its content, up to a limit. Beyond that it scrolls, sideways too."""

    def __init__(self, style: str, name: str):
        super().__init__()
        self.setObjectName(style)
        self.setAccessibleName(name)
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(0)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.blocks: list[Block] = []
        self.room = 0

    def _to_start(self) -> None:
        """Show the first column and row. Only after writing: before that, Qt scrolls by where things used to be."""
        cursor = self.textCursor()
        cursor.setPosition(0)
        self.setTextCursor(cursor)
        self.horizontalScrollBar().setValue(0)
        self.verticalScrollBar().setValue(0)

    def content(self) -> tuple[float, float]:
        """How wide and high all of it is."""
        size = self.document().size()
        return size.width(), size.height()

    def fit(self, room: int) -> None:
        self.room = room
        if not room or not self.blocks:
            return
        width, height = self.content()
        edge = 2 * self.frameWidth() + 2
        across = width + edge > room
        tall = height + edge > TALLEST
        bar = self.style().pixelMetric(self.style().PixelMetric.PM_ScrollBarExtent, None, self.horizontalScrollBar())
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn if across else Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn if tall else Qt.ScrollBarAlwaysOff)
        self.setFixedHeight(int(min(TALLEST, height + edge)) + (bar if across else 0))
        self.setFixedWidth(room if across or self.objectName() == "codeBox" else min(room, int(width) + edge + (bar if tall else 0)))

    def wheelEvent(self, event) -> None:
        """Sideways with Shift or a touchpad. At its end, and for a box that does not scroll, the page scrolls."""
        turn, bar = event.angleDelta(), self.verticalScrollBar()
        if event.modifiers() & Qt.ShiftModifier or abs(turn.x()) > abs(turn.y()):
            bar = self.horizontalScrollBar()
        before = bar.value()
        bar.setValue(before - round((turn.y() or turn.x()) / 120 * 3 * LINE))
        event.setAccepted(bar.value() != before)


class CodePart(BoxPart):
    def __init__(self):
        super().__init__("codeBox", "Code")
        self.setLineWrapMode(QTextEdit.NoWrap)
        self.document().setDocumentMargin(PAD)

    def show_blocks(self, blocks: list[Block], again: bool = False) -> None:
        if blocks == self.blocks and not again:
            return
        lines, had = blocks[0].lines, self.blocks[0].lines if self.blocks and not again else ()
        self.blocks = list(blocks)
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        text, before = "\n".join(lines), "\n".join(had)
        if before and text.startswith(before):
            cursor.movePosition(QTextCursor.End)
            cursor.insertText(text[len(before):])
        else:
            cursor.select(QTextCursor.Document)
            cursor.removeSelectedText()
            cursor.setBlockFormat(_height(QTextBlockFormat(), CODE_LINE))
            look = QTextCharFormat()
            look.setFontFamilies(CODE_FONTS)
            look.setFontPointSize(10)
            cursor.insertText(text, look)
        cursor.endEditBlock()
        self.fit(self.room)
        if not before:
            self._to_start()

    def words(self) -> str:
        return "\n".join(self.blocks[0].lines)


class TablePart(BoxPart):
    """The names of the columns stay in sight while the rows scroll."""

    def __init__(self):
        super().__init__("tableBox", "Table")
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.table = None
        self._sizes: list[list[float]] = []         # how wide the words of each cell are
        self._widths: list[int] = []

    def show_blocks(self, blocks: list[Block], again: bool = False) -> None:
        if blocks == self.blocks and not again:
            return
        rows, had = blocks[0].rows, self.blocks[0].rows if self.blocks and not again else ()
        self.ensurePolished()
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        same = 0
        if had and len(had[0]) == len(rows[0]) and len(had) <= len(rows) and self.blocks[0].right == blocks[0].right:
            while same < len(had) and had[same] == rows[same]:
                same += 1
            if len(rows) > len(had):
                self.table.appendRows(len(rows) - len(had))
        else:
            cursor.select(QTextCursor.Document)
            cursor.removeSelectedText()
            shape = QTextTableFormat()
            shape.setBorder(0)
            shape.setCellSpacing(0)
            shape.setCellPadding(0)
            self.table = cursor.insertTable(len(rows), len(rows[0]), shape)
            for block in (self.document().begin(), self.document().lastBlock()):       # Qt keeps an empty line around a table
                around = QTextCursor(block)
                around.setBlockFormat(_height(QTextBlockFormat(), 0))
        self.blocks = list(blocks)
        del self._sizes[same:]
        for r in range(same, len(rows)):
            self._sizes.append([self._write_cell(r, c, runs, blocks[0].right[c]) for c, runs in enumerate(rows[r])])
        self._widths = []
        cursor.endEditBlock()
        self.fit(self.room)
        if not same:
            self._to_start()

    def _write_cell(self, r: int, c: int, runs, right: bool) -> float:
        cell = self.table.cellAt(r, c)
        around = cell.format().toTableCellFormat()
        around.setLeftPadding(PAD)
        around.setRightPadding(PAD)
        around.setTopPadding(ROW)
        around.setBottomPadding(ROW)
        cell.setFormat(around)
        cursor = cell.firstCursorPosition()
        cursor.setPosition(cell.lastCursorPosition().position(), QTextCursor.KeepAnchor)
        cursor.removeSelectedText()
        line = _height(QTextBlockFormat(), CODE_LINE)
        line.setAlignment(Qt.AlignRight if right else Qt.AlignLeft)
        cursor.setBlockFormat(line)
        lines = [0.0]
        for text, look in runs:
            words = _look(look, r == 0)
            cursor.insertText(text, words)
            font = QFont(self.font())
            if look == "code":
                font.setFamilies(CODE_FONTS)
                font.setPointSizeF(10)
            if r == 0 or look == "bold":
                font.setWeight(QFont.Weight(600))
            first, *more = text.split("\u2028")
            metrics = QFontMetricsF(font)
            lines[-1] += metrics.horizontalAdvance(first)
            lines += [metrics.horizontalAdvance(part) for part in more]
        return max(lines)

    def _columns(self) -> list[int]:
        """As wide as their words. Long text is squeezed if that makes the table fit; if it cannot fit, it stays easy to read."""
        wanted = [int(max(sizes)) + 2 * PAD + 2 for sizes in zip(*self._sizes)]
        room = self.room - 2 * self.frameWidth() - 2
        for most in range(WIDEST, NARROWEST - 1, -20):
            if sum(min(most, width) for width in wanted) <= room:
                return [min(most, width) for width in wanted]
        return [min(EASY, width) for width in wanted]

    def content(self) -> tuple[float, float]:
        widths = self._columns()
        if widths != self._widths:
            self._widths = widths
            shape = self.table.format()
            shape.setColumnWidthConstraints([QTextLength(QTextLength.FixedLength, width) for width in widths])
            self.table.setFormat(shape)
            self.setLineWrapMode(QTextEdit.FixedPixelWidth)
            self.setLineWrapColumnOrWidth(sum(widths))
        return sum(widths), self.document().documentLayout().frameBoundingRect(self.table).height()

    def words(self) -> str:
        """Tabs between the cells, so a table goes into the cells of a spreadsheet."""
        return "\n".join("\t".join("".join(text for text, _look in cell).replace("\u2028", " ") for cell in row) for row in self.blocks[0].rows)

    def createMimeDataFromSelection(self):
        data, chosen = super().createMimeDataFromSelection(), self.textCursor()
        row, rows, column, columns = chosen.selectedTableCells()
        if row >= 0:
            lines = self.words().split("\n")[row:row + rows]
            data.setText("\n".join("\t".join(line.split("\t")[column:column + columns]) for line in lines))
        elif chosen.selectionStart() < self.table.firstPosition() or chosen.selectionEnd() > self.table.lastPosition():
            data.setText(self.words())      # Ctrl+A
        return data

    def _top(self, r: int) -> float:
        return self.document().documentLayout().blockBoundingRect(self.table.cellAt(r, 0).firstCursorPosition().block()).top() - ROW

    def paintEvent(self, event) -> None:
        if self.table is None:
            return
        view, down, across = self.viewport().rect(), self.verticalScrollBar().value(), self.horizontalScrollBar().value()
        head = self._top(1) if self.table.rows() > 1 else view.height()
        painter = QPainter(self.viewport())
        painter.fillRect(QRectF(0, -down, view.width(), head), theme.color("key"))
        for r in range(1, self.table.rows()):
            top = round(self._top(r)) - down
            if 0 <= top <= view.height():
                painter.fillRect(QRectF(0, top, view.width(), 1), theme.color("line"))
        painter.end()
        super().paintEvent(event)
        if down and self.table.rows() > 1:          # the names of the columns again, over the rows that moved up
            painter = QPainter(self.viewport())
            painter.setClipRect(QRectF(0, 0, view.width(), head + 1))
            painter.fillRect(QRectF(0, 0, view.width(), head), theme.color("key"))
            painter.fillRect(QRectF(0, round(head), view.width(), 1), theme.color("line"))
            painter.setClipRect(QRectF(0, 0, view.width(), head))
            painter.translate(-across, 0)
            context = QAbstractTextDocumentLayout.PaintContext()
            context.palette = self.palette()
            context.clip = QRectF(across, 0, view.width(), head)
            self.document().documentLayout().draw(painter, context)
            painter.end()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        self.viewport().update()                    # the names of the columns do not move with the rest


PARTS = {"table": TablePart, "code": CodePart}


def _split(blocks: list[Block]) -> list[tuple[str, list[Block]]]:
    """Text, tables and code apart, without the empty lines at the edges of a text and without two in a row."""
    parts: list[tuple[str, list[Block]]] = []
    for block in blocks:
        kind = block.kind if block.kind in PARTS else "text"
        if block.kind == "blank" and (not parts or parts[-1][0] != "text" or parts[-1][1][-1].kind in ("blank", "rule")):
            continue
        if block.kind == "rule" and parts and parts[-1][0] == "text" and parts[-1][1][-1].kind == "blank":
            parts[-1][1].pop()          # a dividing line has its own space
        if kind != "text" or not parts or parts[-1][0] != "text":
            parts.append((kind, []))
        parts[-1][1].append(block)
    for kind, inside in parts:
        if kind == "text" and inside[-1].kind == "blank":
            inside.pop()
    return [part for part in parts if part[1]]


class AnswerText(QWidget):
    """It can grow while it is written."""

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(SECTION)
        self.column.setSizeConstraint(QVBoxLayout.SetNoConstraint)      # a wide box must not keep the window from getting smaller
        self.parts: list[TextPart | CodePart | TablePart] = []
        self._wanted: list[tuple[str, list[Block]]] = []
        theme.changed.connect(self._restyle)

    def show_text(self, text: str) -> None:
        self._wanted = _split(parse(text))
        for index, (kind, blocks) in enumerate(self._wanted):
            wanted = PARTS.get(kind, TextPart)
            if index < len(self.parts) and type(self.parts[index]) is not wanted:
                self._drop(index)
            if index == len(self.parts):
                part = wanted()
                self.parts.append(part)
                self.column.addWidget(part, 0, Qt.Alignment() if wanted is TextPart else Qt.AlignLeft)
                if isinstance(part, BoxPart):
                    part.room = self.width()
            self.parts[index].show_blocks(blocks)
        self._drop(len(self._wanted))

    def _drop(self, first: int) -> None:
        for part in self.parts[first:]:
            self.column.removeWidget(part)
            part.hide()
            part.deleteLater()
        del self.parts[first:]

    def _restyle(self) -> None:
        for part, (_kind, blocks) in zip(self.parts, self._wanted):
            part.show_blocks(blocks, again=True)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            for part in self.parts:
                if isinstance(part, BoxPart):
                    part.fit(self.width())

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        size.setWidth(0)                # a wide table must not hold the page open when the window gets smaller
        return size

    def words(self) -> str:
        return "\n\n".join(part.words() for part in self.parts)
