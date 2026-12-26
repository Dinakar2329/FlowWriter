"""Rows painted the same way in the command window, History, Actions and Models."""
from __future__ import annotations

from typing import Any, Callable, NamedTuple

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate

from .theme import theme


def lifted(strength: float) -> QColor:
    """A quiet step up from the background."""
    color = theme.color("ink")
    color.setAlphaF(strength)
    return color


class Row(NamedTuple):
    name: str
    about: str = ""
    picture: QIcon | None = None
    hint: str = ""                  # small text at the right
    run: Callable | None = None
    key: Any = None                 # what the row stands for, such as a record id
    heading: bool = False


class RowPainter(QStyledItemDelegate):
    """One line: a tile, the name, what it is for and a hint. Long text ends in "…"."""

    HEIGHT, HEADING, WEIGHT = 38, 30, 500

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.state &= ~QStyle.State_HasFocus      # the highlighted row already shows where you are

    def sizeHint(self, _option, index):
        return QSize(0, self.HEADING if index.data(Qt.UserRole).heading else self.HEIGHT)

    def paint(self, painter, option, index):
        row, box = index.data(Qt.UserRole), QRectF(option.rect)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if row.heading:
            painter.setFont(theme.font(12, 500))
            painter.setPen(theme.color("mut"))
            painter.drawText(box.adjusted(10, 6, -10, 0), Qt.AlignVCenter | Qt.TextSingleLine,
                             painter.fontMetrics().elidedText(row.name, Qt.ElideRight, int(box.width()) - 20))
        else:
            strength = .11 if theme.dark else .08
            if option.state & QStyle.State_Selected or option.state & QStyle.State_MouseOver:
                painter.setPen(Qt.NoPen)
                painter.setBrush(lifted(strength if option.state & QStyle.State_Selected else strength / 2))
                painter.drawRoundedRect(box, 10, 10)
            self.paint_row(painter, row, box)
        painter.restore()

    def paint_row(self, painter, row, box):
        row.picture.paint(painter, QRect(int(box.left()) + 8, int(box.top()) + 5, 28, 28))
        left, right = box.left() + 48, box.right() - 12
        painter.setPen(theme.color("mut"))
        if row.hint:
            painter.setFont(theme.font(12))
            width = painter.fontMetrics().horizontalAdvance(row.hint) + 2
            painter.drawText(QRectF(right - width, box.top(), width, box.height()), Qt.AlignVCenter | Qt.AlignRight, row.hint)
            right -= width + 14
        painter.setFont(theme.font(14, self.WEIGHT))
        name = painter.fontMetrics().elidedText(row.name, Qt.ElideRight, int(right - left))
        painter.setPen(theme.color("ink"))
        painter.drawText(QRectF(left, box.top(), right - left, box.height()), Qt.AlignVCenter | Qt.TextSingleLine, name)
        left += painter.fontMetrics().horizontalAdvance(name) + 12
        if row.about and right - left > 60:
            painter.setFont(theme.font(14))
            painter.setPen(theme.color("mut"))
            painter.drawText(QRectF(left, box.top(), right - left, box.height()), Qt.AlignVCenter | Qt.TextSingleLine,
                             painter.fontMetrics().elidedText(row.about, Qt.ElideRight, int(right - left)))


class TextRowPainter(RowPainter):
    """For rows that show your own writing instead of a name."""

    WEIGHT = 400


class StateRowPainter(RowPainter):
    """Two lines: a dot that is green when `hint` is set, the name, and its state below."""

    HEIGHT = 48

    def paint_row(self, painter, row, box):
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme.color("ok" if row.hint else "off"))
        painter.drawEllipse(QRectF(box.left() + 9, box.center().y() - 3.5, 7, 7))
        left, room = box.left() + 27, box.width() - 37
        for text, pixels, role, top in ((row.name, 14, "ink", 5), (row.about, 12, "mut", 25)):
            painter.setFont(theme.font(pixels))
            painter.setPen(theme.color(role))
            painter.drawText(QRectF(left, box.top() + top, room, 19), Qt.AlignVCenter | Qt.TextSingleLine,
                             painter.fontMetrics().elidedText(text, Qt.ElideRight, int(room)))


class RowList(QListWidget):
    """A list of rows. Look rows up by key: headings mean a position is not an index into your data."""

    def __init__(self, painter: type[RowPainter], name: str):
        super().__init__()
        self.setObjectName("commands")
        self.setItemDelegate(painter(self))
        self.setAccessibleName(name)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def fill(self, rows: list[Row]) -> None:
        self.clear()
        for row in rows:
            item = QListWidgetItem(row.name)
            item.setData(Qt.UserRole, row)
            item.setData(Qt.AccessibleTextRole, ". ".join(part for part in (row.name, row.about) if part))
            if row.heading:
                item.setFlags(Qt.NoItemFlags)
            elif len(row.name) > 24:
                item.setToolTip(row.name[:1000])
            self.addItem(item)

    def keyPressEvent(self, event) -> None:
        # On macOS Qt uses Enter to rename a row and never reports it, so report it here on every system.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.currentItem():
            self.itemActivated.emit(self.currentItem())
            return
        super().keyPressEvent(event)

    def current_key(self):
        item = self.currentItem()
        return item.data(Qt.UserRole).key if item else None

    def keys(self) -> list:
        return [row.key for row in (self.item(i).data(Qt.UserRole) for i in range(self.count())) if not row.heading]

    def select(self, key) -> bool:
        for i in range(self.count()):
            row = self.item(i).data(Qt.UserRole)
            if not row.heading and row.key == key:
                self.setCurrentRow(i)
                return True
        self.setCurrentRow(-1)
        return False
