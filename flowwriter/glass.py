"""Glass surfaces: a blurred copy of the screen behind a window, and the soft shadow around it."""
from __future__ import annotations

import sys

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QGraphicsBlurEffect, QGraphicsPixmapItem, QGraphicsScene

from .theme import theme

IMAGE = QImage.Format_ARGB32_Premultiplied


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


def luminance(color: QColor) -> float:
    def linear(value):
        return value / 12.92 if value <= .03928 else ((value + .055) / 1.055) ** 2.4
    return .2126 * linear(color.redF()) + .7152 * linear(color.greenF()) + .0722 * linear(color.blueF())


def paint_shadow(painter: QPainter, box: QRectF, radius: float) -> None:
    """A soft shadow, painted by hand: Qt's shadow effect redraws a window as a picture and blurs its text."""
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(0, 0, 0, 6 if theme.dark else 3))
    for spread in range(1, 19):
        painter.drawRoundedRect(box.adjusted(-spread, -spread + 5, spread, spread + 5), radius - 1 + spread, radius - 1 + spread)
