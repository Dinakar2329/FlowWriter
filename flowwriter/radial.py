"""The action wheel: a two-sided ring of soft glass at the cursor. Actions come from the database.

The glass is a blurred copy of the screen behind the wheel. It is taken once as the wheel opens, only
the blurred copy is kept, and it is dropped when the wheel closes.
"""
from __future__ import annotations

import math
import sys
import time
from typing import NamedTuple

from PySide6.QtCore import QPoint, QPointF, QPropertyAnimation, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QConicalGradient, QCursor, QFontMetricsF, QGuiApplication, QImage, QLinearGradient,
    QPainter, QPainterPath, QPainterPathStroker, QPen, QPixmap, QRadialGradient,
)
from PySide6.QtWidgets import QGraphicsBlurEffect, QGraphicsPixmapItem, QGraphicsScene, QWidget

from .icons import action_icon_name, icon
from .theme import theme
from .windows import wait_for_frame

IMAGE = QImage.Format_ARGB32_Premultiplied


class ActionSlice(NamedTuple):
    label: str
    prompt: str


FRONT_SLICES: list[ActionSlice] = [ActionSlice("Summarize", "Summarize the selected text.")]
BACK_SLICES: list[ActionSlice] = [ActionSlice("Fix Grammar", "Correct the selected text.")]


def screen_bounds(point: QPoint) -> QRect:
    screen = QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()
    return screen.availableGeometry()


def clamp_into(bounds: QRect, x: int, y: int, w: int, h: int, margin: int = 8) -> QPoint:
    min_x, max_x = bounds.left() + margin, bounds.right() - w + 1 - margin
    min_y, max_y = bounds.top() + margin, bounds.bottom() - h + 1 - margin
    return QPoint(max(min_x, min(x, max_x)), max(min_y, min(y, max_y)))


def grab_screen(area: QRect) -> QImage | None:
    """The screen inside `area`, in physical pixels, or None where reading it is not possible.

    macOS is skipped: reading the screen there needs the Screen Recording permission.
    """
    screen = QGuiApplication.screenAt(area.center()) or QGuiApplication.primaryScreen()
    if sys.platform == "darwin" or QGuiApplication.platformName() == "offscreen" or screen is None:
        return None
    corner = area.topLeft() - screen.geometry().topLeft()
    image = screen.grabWindow(0, corner.x(), corner.y(), area.width(), area.height()).toImage()
    if image.isNull():
        return None
    image.setDevicePixelRatio(1)
    return image.convertToFormat(IMAGE)


def blurred(image: QImage, radius: float) -> QImage:
    """A soft blur. It works on a small copy, so it stays quick at any screen scale."""
    shrink, pad = max(1, int(radius // 3)), int(radius * 2)
    width, height = image.width(), image.height()
    padded = QImage(width + 2 * pad, height + 2 * pad, IMAGE)
    painter = QPainter(padded)
    painter.drawImage(padded.rect(), image)         # stretched edges, so the border does not darken
    painter.drawImage(pad, pad, image)
    painter.end()
    small = padded.scaled(padded.width() // shrink, padded.height() // shrink, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    scene, item, effect = QGraphicsScene(), QGraphicsPixmapItem(QPixmap.fromImage(small)), QGraphicsBlurEffect()
    effect.setBlurRadius(radius * 1.6 / shrink)
    effect.setBlurHints(QGraphicsBlurEffect.QualityHint)
    item.setGraphicsEffect(effect)
    scene.addItem(item)
    soft = QImage(small.size(), IMAGE)
    soft.fill(0)
    painter = QPainter(soft)
    scene.render(painter, QRectF(soft.rect()), QRectF(small.rect()))
    painter.end()
    return soft.scaled(padded.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation).copy(pad, pad, width, height)


def ring(center: QPointF, *radii: float) -> QPainterPath:
    path = QPainterPath()
    path.setFillRule(Qt.OddEvenFill)
    for radius in radii:
        path.addEllipse(center, radius, radius)
    return path


def luminance(color: QColor) -> float:
    def linear(value):
        return value / 12.92 if value <= .03928 else ((value + .055) / 1.055) ** 2.4
    return .2126 * linear(color.redF()) + .7152 * linear(color.greenF()) + .0722 * linear(color.blueF())


class RadialMenuWindow(QWidget):
    action_selected = Signal(str, str)  # label, prompt
    custom_prompt_requested = Signal()

    SIZE = 340
    OUTER = 146         # edge of the glass
    HOLE = 51           # inner edge of the ring
    INNER = 47          # edge of the middle button
    BLUR = 17
    LABEL_WIDTH = 92
    MAX_NAMED = 8       # with more tools on a side, the slices show icons and the middle shows the name
    # The wheel is pushed back inside the screen near a corner, so the cursor can start this far out.
    DISMISS_DISTANCE = int(SIZE / 2 * math.sqrt(2)) + 60
    HUB, NONE = -2, -1

    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.NoDropShadowWindowHint
            | Qt.WindowDoesNotAcceptFocus  # never steal focus from the target app
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setFixedSize(self.SIZE, self.SIZE)

        self.is_back_face = False
        self.hovered_index = self.NONE
        self._last_flip = 0.0
        self._center_global = QPoint()
        self._labels: dict = {}
        self._body: QImage | None = None      # the blurred screen, only while the wheel is open

        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(120)

        self._watch = QTimer(self)
        self._watch.setInterval(100)
        self._watch.timeout.connect(self._dismiss_if_cursor_far)

    def set_actions(self, actions) -> None:
        faces = {0: [], 1: []}
        for action in actions:
            faces[action.face if action.face in (0, 1) else 0].append(ActionSlice(action.name, action.prompt))
        self._faces = {face: slices or [ActionSlice("Custom", "")] for face, slices in faces.items()}

    @property
    def active_slices(self) -> list[ActionSlice]:
        if hasattr(self, "_faces"):
            return self._faces[1 if self.is_back_face else 0]
        return BACK_SLICES if self.is_back_face else FRONT_SLICES

    def _start_offset(self, step: float) -> float:
        """Degrees (clockwise from 3 o'clock) where slice 0 begins: centers it at 12 o'clock."""
        return -90.0 - step / 2

    # -- glass -------------------------------------------------------------------
    def set_backdrop(self, screen: QImage | None) -> None:
        """Turn the screen behind the wheel (physical pixels) into glass, and pick readable lettering for it."""
        if screen is None:
            screen = QImage(self.SIZE, self.SIZE, IMAGE)
            screen.fill(theme.color("win"))
        scale = screen.width() / self.SIZE
        center = QPointF(screen.width() / 2, screen.height() / 2)
        soft = blurred(screen, self.BLUR * scale)

        # Look at the colours under the lettering. Choose white or dark text, then add only as much tint as it needs.
        spots = [(r * math.cos(math.radians(a)), r * math.sin(math.radians(a))) for a in range(0, 360, 5) for r in (88, 103, 118)]
        spots += [(x, y) for x in range(-34, 35, 8) for y in (-14, 2)]
        under = [soft.pixelColor(int(center.x() + x * scale), int(center.y() + y * scale)) for x, y in spots]
        self.light_text = sum(map(luminance, under)) / len(under) < .38
        self.ink = QColor("#FFFFFF" if self.light_text else "#12161D")
        base = (.10, .12, .17) if self.light_text else (1.0, 1.0, 1.0)
        text, tint = luminance(self.ink), .20 if self.light_text else .42
        while True:
            self.contrast = 99.0
            for color in under:
                behind = luminance(QColor.fromRgbF(*(v * (1 - tint) + tint * b for v, b in
                                                    zip((color.redF(), color.greenF(), color.blueF()), base))))
                self.contrast = min(self.contrast, (max(text, behind) + .05) / (min(text, behind) + .05))
            if self.contrast >= 5.5 or tint >= .8:
                break
            tint += .02
        # Draw the glass once here, so that moving over the slices only has to redraw what is on top.
        body = QImage(screen.size(), IMAGE)
        body.fill(0)
        body.setDevicePixelRatio(scale)
        soft.setDevicePixelRatio(scale)
        painter = QPainter(body)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self._paint_glass(painter, QPointF(self.SIZE / 2, self.SIZE / 2), soft, QColor.fromRgbF(*base, tint))
        painter.end()
        self._body = body

    # -- lifecycle -----------------------------------------------------------
    def pop_at_cursor(self) -> None:
        pos = QCursor.pos()
        if self.isVisible():
            self.hide()
        self.is_back_face = False
        self.hovered_index = self.NONE

        top_left = clamp_into(
            screen_bounds(pos),
            pos.x() - self.SIZE // 2,
            pos.y() - self.SIZE // 2,
            self.SIZE,
            self.SIZE,
            margin=0,
        )
        wait_for_frame()        # let a card that was just hidden leave the screen before looking at it
        self.set_backdrop(grab_screen(QRect(top_left, self.size())))
        self.move(top_left)
        self._center_global = top_left + QPoint(self.SIZE // 2, self.SIZE // 2)

        self.setWindowOpacity(0.0)
        self.show()
        self._fade.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        self.update()

    def showEvent(self, event) -> None:
        self._watch.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self._watch.stop()
        self._body = None
        super().hideEvent(event)

    def _dismiss_if_cursor_far(self) -> None:
        delta = QCursor.pos() - self._center_global
        if math.hypot(delta.x(), delta.y()) > self.DISMISS_DISTANCE:
            self.hide()

    # -- interaction -----------------------------------------------------------
    def _index_at(self, pos: QPointF) -> int:
        dx = pos.x() - self.width() / 2
        dy = pos.y() - self.height() / 2
        dist = math.hypot(dx, dy)
        if dist < (self.INNER + self.HOLE) / 2:
            return self.HUB
        if dist > self.OUTER:
            return self.NONE
        step = 360.0 / len(self.active_slices)
        angle = (math.degrees(math.atan2(dy, dx)) - self._start_offset(step)) % 360.0
        return min(int(angle // step), len(self.active_slices) - 1)

    def _set_hover(self, index: int) -> None:
        if index != self.hovered_index:
            self.hovered_index = index
            self.update()

    def wheelEvent(self, event) -> None:
        """Scroll flips Front <-> Back (debounced so trackpads don't flicker)."""
        now = time.monotonic()
        if now - self._last_flip < 0.18:
            return
        self._last_flip = now
        self.is_back_face = not self.is_back_face
        self._set_hover(self._index_at(QPointF(self.mapFromGlobal(QCursor.pos()))))
        self.update()

    def mouseMoveEvent(self, event) -> None:
        self._set_hover(self._index_at(event.position()))

    def leaveEvent(self, event) -> None:
        self._set_hover(self.NONE)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.RightButton:
            self.hide()
            return
        index = self._index_at(event.position())
        self.hide()
        if index == self.HUB:
            self.custom_prompt_requested.emit()
        elif 0 <= index < len(self.active_slices):
            action = self.active_slices[index]
            self.action_selected.emit(action.label, action.prompt)

    # -- geometry ----------------------------------------------------------------
    def _anchor(self, index: int) -> QPointF:
        """The middle of a slice, measured from the middle of the wheel."""
        step = 360 / len(self.active_slices)
        angle, radius = math.radians(self._start_offset(step) + (index + .5) * step), (self.HOLE + self.OUTER) / 2 + 2
        return QPointF(radius * math.cos(angle), radius * math.sin(angle))

    def label_rect(self, index: int) -> QRectF:
        """The widest box for a slice's name that stays inside the slice, centred under its icon."""
        count, step, at = len(self.active_slices), 360 / len(self.active_slices), self._anchor(index)
        middle = self._start_offset(step) + (index + .5) * step

        def inside(x, y):
            radius = math.hypot(x, y)
            if not self.HOLE + 5 <= radius <= self.OUTER - 4:
                return False
            away = abs((math.degrees(math.atan2(y, x)) - middle + 180) % 360 - 180)
            return count == 1 or away < step / 2 and radius * math.sin(math.radians(min(step / 2 - away, 90))) >= 3

        half = 0
        while half < self.LABEL_WIDTH / 2 and all(
                inside(at.x() + side * (half + 1), at.y() + y) for side in (-1, 1) for y in (6, 17)):
            half += 1
        return QRectF(at.x() - half, at.y() + 3, half * 2, 18)

    def shown_label(self, index: int) -> tuple[str, float]:
        """The text and size (pixels) for a slice's name. A long name is made smaller, then shortened with '…'."""
        name = " ".join(self.active_slices[index].label.split())
        if len(self.active_slices) > self.MAX_NAMED:
            return "", 11.5
        key = (name, index, len(self.active_slices), theme.choice["font"])
        if key not in self._labels:
            room = self.label_rect(index).width()
            for size in (11.5, 10.75, 10):
                metrics = QFontMetricsF(theme.font(size, 600))
                if metrics.horizontalAdvance(name) <= room:
                    break
            self._labels[key] = (metrics.elidedText(name, Qt.ElideRight, room), size)
        return self._labels[key]

    def wedge(self, center: QPointF, start: float, step: float, margin=5, corner=11) -> QPainterPath:
        """The hovered slice: the same curve as the wheel, an even margin on all sides, rounded corners."""
        if step >= 360:
            return ring(center, self.OUTER - margin, self.HOLE + margin)
        if step < 24:
            margin, corner = 3, 5
        inset = margin + corner
        outer, inner, side = self.OUTER - inset, self.HOLE + inset, corner + margin / 2
        far, near = (min(math.degrees(math.asin(side / r)), step / 2 - .2) for r in (outer, inner))
        big = QRectF(center.x() - outer, center.y() - outer, 2 * outer, 2 * outer)
        small = QRectF(center.x() - inner, center.y() - inner, 2 * inner, 2 * inner)
        path = QPainterPath()
        path.arcMoveTo(big, -(start + far))
        path.arcTo(big, -(start + far), -(step - 2 * far))
        path.arcTo(small, -(start + step - near), step - 2 * near)
        path.closeSubpath()
        stroker = QPainterPathStroker()
        stroker.setWidth(2 * corner)
        stroker.setJoinStyle(Qt.RoundJoin)
        stroker.setCapStyle(Qt.RoundCap)
        return stroker.createStroke(path).united(path).simplified()

    # -- painting ----------------------------------------------------------------
    def _paint_rim(self, painter, center, radius, width, strength) -> None:
        light = QConicalGradient(center, 128)
        for at, alpha in ((0, 250), (.09, 120), (.2, 28), (.33, 20), (.44, 120), (.5, 215), (.56, 120),
                          (.68, 20), (.8, 28), (.91, 120), (1, 250)):
            light.setColorAt(at, QColor(255, 255, 255, int(alpha * strength)))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QBrush(light), width))
        painter.drawEllipse(center, radius - width / 2, radius - width / 2)
        painter.setPen(QPen(QColor(10, 16, 30, 38), .8))
        painter.drawEllipse(center, radius + .4, radius + .4)

    def _paint_glass(self, painter, center, soft, tint) -> None:
        area, reach = QRectF(self.rect()), self.OUTER + 16
        edge = self.OUTER / reach
        shadow = QRadialGradient(center + QPointF(0, 5), reach)
        for at, alpha in ((0, 0), (edge - .12, 0), (edge, 38), (1, 0)):
            shadow.setColorAt(at, QColor(8, 14, 30, alpha))
        outside = QPainterPath()
        outside.addRect(area)
        painter.save()
        painter.setClipPath(outside.subtracted(ring(center, self.OUTER)))
        painter.fillRect(area, shadow)
        painter.restore()

        painter.save()
        painter.setClipPath(ring(center, self.OUTER))
        painter.drawImage(0, 0, soft)
        painter.setClipPath(ring(center, self.OUTER, self.HOLE).united(ring(center, self.INNER)))
        painter.fillRect(area, tint)
        top = center.y() - self.OUTER
        lip = QLinearGradient(0, top, 0, top + self.OUTER * .7)     # light falling on the upper edge
        lip.setColorAt(0, QColor(255, 255, 255, 26))
        lip.setColorAt(1, QColor(255, 255, 255, 0))
        painter.fillRect(area, lip)
        painter.restore()
        painter.setPen(Qt.NoPen)
        for radius, band, shape in ((self.OUTER, 13, ring(center, self.OUTER, self.HOLE)),
                                    (self.INNER, 9, ring(center, self.INNER))):
            glow = QRadialGradient(center, radius)                  # a faint inner glow gives the glass thickness
            glow.setColorAt(1 - band / radius, QColor(255, 255, 255, 0))
            glow.setColorAt(1, QColor(255, 255, 255, 16))
            painter.setBrush(glow)
            painter.drawPath(shape)

    def paintEvent(self, _event) -> None:
        if self._body is None:
            self.set_backdrop(None)
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        center, white, light = QPointF(self.width() / 2, self.height() / 2), QColor(255, 255, 255), self.light_text
        painter.drawImage(0, 0, self._body)

        slices = self.active_slices
        step = 360 / len(slices)
        hovered = self.hovered_index if 0 <= self.hovered_index < len(slices) else None
        if hovered is not None:                                     # a clear lift, no colour
            shape = self.wedge(center, self._start_offset(step) + hovered * step, step)
            fill = QRadialGradient(center, self.OUTER)
            fill.setColorAt(self.HOLE / self.OUTER, QColor(255, 255, 255, 26 if light else 105))
            fill.setColorAt(1, QColor(255, 255, 255, 40 if light else 150))
            painter.setBrush(fill)
            painter.setPen(QPen(QColor(255, 255, 255, 58) if light else QColor(18, 22, 29, 26), 1))
            painter.drawPath(shape)
        for index, action in enumerate(slices):
            at = center + self._anchor(index)
            text, size = self.shown_label(index)
            icon(action_icon_name(action.label), self.ink.name()).paint(
                painter, QRect(round(at.x() - 10), round(at.y() - (20 if text else 10)), 20, 20))
            painter.setPen(self.ink)
            painter.setFont(theme.font(size, 600))
            painter.drawText(self.label_rect(index).translated(center).adjusted(-2, 0, 2, 0), Qt.AlignCenter | Qt.TextSingleLine, text)

        self._paint_rim(painter, center, self.OUTER, 1.1, .62)
        self._paint_rim(painter, center, self.INNER, 1.0, .7)
        painter.setPen(QPen(QColor(255, 255, 255, 46) if light else QColor(18, 22, 29, 24), 1))
        painter.drawEllipse(center, self.HOLE, self.HOLE)
        white.setAlpha((18 if light else 95) + (0 if self.hovered_index != self.HUB else 30 if light else 120))
        painter.setPen(Qt.NoPen)
        painter.setBrush(white)
        painter.drawEllipse(center, self.INNER - 1, self.INNER - 1)
        self._paint_hub(painter, center, hovered)

    def _paint_hub(self, painter, center, hovered) -> None:
        painter.setPen(self.ink)
        name = " ".join(self.active_slices[hovered].label.split()) if hovered is not None else ""
        if name and self.shown_label(hovered)[0] != name:
            # The name did not fit on its slice, so show it in full in the middle.
            room = QRectF(center.x() - 36, center.y() - 26, 72, 52)
            flags = Qt.AlignCenter | Qt.TextWrapAnywhere if max(map(len, name.split())) > 11 else Qt.AlignCenter | Qt.TextWordWrap
            painter.setFont(theme.font(10.5, 600))
            painter.drawText(room, flags, name if len(name) <= 40 else name[:39] + "…")
            return
        painter.setFont(theme.font(13, 600))
        painter.drawText(QRectF(center.x() - 40, center.y() - 17, 80, 18), Qt.AlignCenter, "Custom")
        painter.setPen(Qt.NoPen)
        for dx, active in ((-5, not self.is_back_face), (5, self.is_back_face)):    # which side is showing
            dot = QColor(self.ink)
            dot.setAlpha(255 if active else 110)
            painter.setBrush(dot)
            painter.drawEllipse(center + QPointF(dx, 12), 2.4, 2.4)
