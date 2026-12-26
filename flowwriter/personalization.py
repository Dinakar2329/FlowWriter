"""Settings > Personalization: theme, font and icon style, each shown as a small preview."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QButtonGroup, QGridLayout, QPushButton, QVBoxLayout, QWidget

from .dashboard_widgets import label
from .icons import action_tile
from .theme import COLORS, FONTS, theme


class Preview(QWidget):
    """The picture at the top of a choice."""

    def __init__(self, key: str, value: str):
        super().__init__()
        self.key, self.value = key, value
        self.setFixedHeight(66)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        box = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        if self.key == "mode":
            self._paint_mode(painter, box)
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.color("win"))
            painter.drawRoundedRect(box, 8, 8)
            if self.key == "font":
                font = QFont(FONTS[self.value][1])
                font.setPointSizeF(19.5)
                font.setWeight(QFont.Weight.DemiBold)
                font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
                painter.setFont(font)
                painter.setPen(theme.color("ink"))
                painter.drawText(box, Qt.AlignCenter, "Aa Gg 128")
            else:
                left = box.center().x() - 48
                for i, name in enumerate(("Rephrase", "Reply", "Summarize")):
                    tile = QRectF(left + i * 34, box.center().y() - 14, 28, 28)
                    action_tile(name, self.value).paint(painter, tile.toRect())
        painter.end()

    def _paint_mode(self, painter, box):
        """A tiny window in light, dark, or half of each."""
        outline = QPainterPath()
        outline.addRoundedRect(box, 8, 8)
        half = QRectF(box.center().x(), box.top(), box.width() / 2 + 1, box.height())
        painter.setClipPath(outline)
        for part, clip in (("dark" if self.value != "light" else "light", box), ("light", half)):
            if clip is half and self.value != "system":
                continue
            colors = COLORS[part]
            painter.save()
            painter.setClipRect(clip, Qt.IntersectClip)
            painter.fillRect(box, QColor(colors["win"]))
            painter.fillRect(QRectF(box.left(), box.top(), box.width() * .28, box.height()), QColor(colors["nav"]))
            painter.setPen(Qt.NoPen)
            for row, (width, role) in enumerate(((.34, "ink"), (.52, "sel"), (.44, "sel"))):
                painter.setBrush(QColor(colors[role]))
                painter.drawRoundedRect(QRectF(box.left() + box.width() * .36, 15 + row * 14, box.width() * width, 6), 3, 3)
            painter.restore()
        painter.setClipping(False)
        painter.setPen(QPen(theme.color("line"), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(box, 8, 8)


class Choice(QPushButton):
    """A selectable card. The whole card is the button."""

    def __init__(self, key: str, value: str, title: str, detail: str):
        super().__init__()
        self.value = value
        self.setObjectName("choice")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(f"{title}. {detail}")
        body = QVBoxLayout(self)
        body.setContentsMargins(12, 12, 12, 12)
        body.setSpacing(2)
        body.addWidget(Preview(key, value))
        body.addSpacing(8)
        body.addWidget(label(title, "h3", True))
        body.addWidget(label(detail, "muted", True))
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents)

    # A button normally measures its own text, which is empty here: measure the card instead.
    def sizeHint(self):
        return self.layout().sizeHint()

    def minimumSizeHint(self):
        return self.layout().minimumSize()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.layout().totalHeightForWidth(width)


SECTIONS = (
    ("mode", "Theme", (("system", "Match Windows", "Follows your PC"), ("light", "Light", "White and soft grey"),
                       ("dark", "Dark", "Charcoal"))),
    ("font", "Font", (("inter", "Inter", "Default"), ("geist", "Geist", "Rounder and tighter"),
                      ("segoe", "Segoe UI", "The Windows font"))),
    ("icons", "Icons", (("colour", "Coloured", "A colour for each tool"), ("quiet", "Quiet", "One plain style"))),
)


class PersonalizationPanel(QWidget):
    def __init__(self, store):
        super().__init__()
        self.store = store
        self.choices: dict[tuple[str, str], Choice] = {}
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(10)
        for key, title, options in SECTIONS:
            body.addWidget(label(title, "h2"))
            grid = QGridLayout()
            grid.setSpacing(12)
            group = QButtonGroup(self)
            for column, (value, name, detail) in enumerate(options):
                choice = Choice(key, value, name, detail)
                choice.setChecked(theme.choice[key] == value)
                choice.clicked.connect(lambda _checked=False, k=key, v=value: theme.set(self.store, k, v))
                group.addButton(choice)
                grid.addWidget(choice, 0, column)
                self.choices[key, value] = choice
            for column in range(3):
                grid.setColumnStretch(column, 1)
                if grid.itemAtPosition(0, column) is None:
                    grid.addWidget(QWidget(), 0, column)      # keeps every section on the same three columns
            body.addLayout(grid)
            body.addSpacing(12)
        theme.changed.connect(self._sync)

    def _sync(self):
        for (key, value), choice in self.choices.items():
            choice.setChecked(theme.choice[key] == value)
