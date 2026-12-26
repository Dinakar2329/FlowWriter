"""Phosphor icons rendered by Qt at display resolution, in the current theme's colours."""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt, QBuffer, QIODevice, QPointF
from PySide6.QtGui import QIcon, QIconEngine, QLinearGradient, QPainter, QPixmap, QColor, QPen
from PySide6.QtSvg import QSvgRenderer

from .phosphor_icons import PHOSPHOR
from .theme import theme

# The app's own logo mark; every other icon comes from Phosphor (see phosphor_icons.py).
BRAND = "M32 56v144M80 96v64M128 32v192M176 80v96M224 56v144"
NAMES = frozenset({*PHOSPHOR, "brand"})
WEIGHTS = {"regular": 0, "bold": 1, "fill": 2}

# Which icon and tile colour each built-in action shows; your own actions get the bolt.
ACTION_ICONS = {
    "summarize": ("summarize", "orange"), "rephrase": ("rephrase", "blue"), "refine": ("refine", "blue"),
    "improve": ("improve", "green"), "professional": ("professional", "slate"), "concise": ("concise", "cyan"),
    "fix grammar": ("grammar", "green"), "bulletize": ("bullets", "orange"), "friendly": ("friendly", "pink"),
    "expand": ("expand", "cyan"), "executive": ("executive", "slate"), "code / tech": ("code", "slate"),
    "prompt": ("prompt", "violet"), "translate": ("translate", "cyan"), "reply": ("reply", "violet"),
    "explain": ("explain", "green"), "custom": ("custom", "grey"),
}
TILES = {
    "blue": ("#6A96FF", "#3F66E2"), "green": ("#3DB886", "#1D8A60"), "violet": ("#9C7DF6", "#6E4FD6"),
    "orange": ("#F0914A", "#D0601F"), "slate": ("#8893A8", "#5C677D"), "cyan": ("#36B2D6", "#1783B0"),
    "pink": ("#F0719B", "#CF4373"), "grey": ("#858A96", "#5B606B"),
}


def _action(action_name: str) -> tuple[str, str]:
    return ACTION_ICONS.get(action_name.strip().casefold(), ("actions", "green"))


def action_icon_name(action_name: str) -> str:
    return _action(action_name)[0]


@lru_cache(maxsize=512)
def _renderer(name: str, color: str, weight: str) -> QSvgRenderer:
    if name == "brand":
        shape = f'<path d="{BRAND}" fill="none" stroke="{color}" stroke-width="24" stroke-linecap="round"/>'
    else:
        shape = f'<path d="{PHOSPHOR[name][WEIGHTS[weight]]}" fill="{color}"/>'
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">{shape}</svg>'
    return QSvgRenderer(QByteArray(svg.encode()))


class _Engine(QIconEngine):
    def pixmap(self, size, mode, state):
        pixmap = QPixmap(size)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        self.paint(painter, pixmap.rect(), mode, state)
        painter.end()
        return pixmap


class _GlyphIcon(_Engine):
    def __init__(self, name: str, color: str, weight: str):
        super().__init__()
        self.args = name, color, weight

    def clone(self):
        return _GlyphIcon(*self.args)

    def paint(self, painter, rect, mode, state):
        name, color, weight = self.args
        role = "off" if mode == QIcon.Disabled else color
        _renderer(name, theme.hex(role), weight).render(painter, QRectF(rect))


class _TileIcon(_Engine):
    """A small rounded square in the action's colour, or a plain one when icons are set to Quiet."""

    def __init__(self, name: str, tile: str, style: str = ""):
        super().__init__()
        self.args = name, tile, style

    def clone(self):
        return _TileIcon(*self.args)

    def paint(self, painter, rect, mode, state):
        name, tile, style = self.args
        box = QRectF(rect).adjusted(.5, .5, -.5, -.5)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        quiet = (style or theme.choice["icons"]) == "quiet"
        if quiet:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.color("key"))
        else:
            fill = QLinearGradient(box.topLeft(), box.bottomLeft())
            fill.setColorAt(0, QColor(TILES[tile][0]))
            fill.setColorAt(1, QColor(TILES[tile][1]))
            painter.setPen(QPen(QColor(255, 255, 255, 40), 1))
            painter.setBrush(fill)
        painter.drawRoundedRect(box, box.width() * .28, box.width() * .28)
        painter.restore()
        inset = box.width() * .22
        _renderer(name, theme.hex("ink") if quiet else "#FFFFFF", "bold" if quiet else "fill").render(
            painter, box.adjusted(inset, inset, -inset, -inset))


@lru_cache(maxsize=256)
def icon(name: str, color: str = "ink", weight: str = "regular") -> QIcon:
    """A vector icon in a theme role such as "mut". Unknown names fail instead of showing blanks."""
    if name not in NAMES:
        raise ValueError(f"Unknown icon: {name}")
    return QIcon(_GlyphIcon(name, color, weight))


@lru_cache(maxsize=128)
def action_tile(action_name: str, style: str = "") -> QIcon:
    """The action's icon tile, in the chosen icon style unless a preview asks for one."""
    return QIcon(_TileIcon(*_action(action_name), style))


@lru_cache(maxsize=32)
def tile(name: str, colour: str) -> QIcon:
    """A tile for something that is not an action, such as a page."""
    return QIcon(_TileIcon(name, colour))


@lru_cache(maxsize=1)
def app_icon() -> QIcon:
    """A self-contained blue badge stays legible on light and dark taskbars."""
    result = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        fill = QLinearGradient(0, 0, 0, size)
        fill.setColorAt(0, QColor(TILES["blue"][0]))
        fill.setColorAt(1, QColor("#2F53CC"))
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(QRectF(0.5, 0.5, size - 1, size - 1), size * .24, size * .24)
        painter.setPen(QPen(QColor("#FFFFFF"), max(1.6, size * .065), Qt.SolidLine, Qt.RoundCap))
        for x, half_height in ((.23, .20), (.365, .11), (.5, .29), (.635, .16), (.77, .20)):
            painter.drawLine(QPointF(x * size, (.5 - half_height) * size),
                             QPointF(x * size, (.5 + half_height) * size))
        painter.end()
        result.addPixmap(pixmap)
    return result


def write_app_ico(path):
    """Write all badge sizes into a PNG-backed Windows ICO, without Pillow."""
    import struct
    frames = []
    for size in (16, 24, 32, 48, 64, 128, 256):
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.WriteOnly)
        if not app_icon().pixmap(size, size).save(buffer, "PNG"):
            raise RuntimeError("Could not encode the application icon.")
        frames.append((size, bytes(data)))
    offset = 6 + 16 * len(frames)
    headers = []
    for size, data in frames:
        headers.append(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    path.write_bytes(struct.pack("<HHH", 0, 1, len(frames)) + b"".join(headers) + b"".join(data for _, data in frames))
