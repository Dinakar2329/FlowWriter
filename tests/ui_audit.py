"""Finds layout faults a person would see: cut text, controls outside their box, overlaps, sideways scrolling."""
from __future__ import annotations


def _name(widget) -> str:
    text = getattr(widget, "text", lambda: "")() or widget.accessibleName()
    return f"{type(widget).__name__}#{widget.objectName()} '{text[:40]}'"


def layout_faults(root) -> list[str]:
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import (QAbstractScrollArea, QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton,
                                   QScrollArea, QStyle, QStyleOptionButton, QWidget)
    from flowwriter.dashboard_widgets import AppButton, ElideLabel, ReadableText, ScrollFade

    faults = []
    for item in root.findChildren(QWidget):
        if not item.isVisibleTo(root) or isinstance(item, ScrollFade) or item.isWindow():
            continue
        room = item.contentsRect()
        metrics = item.fontMetrics()
        if isinstance(item, ReadableText):
            if item.height() < item.heightForWidth(item.width()):
                faults.append(f"text cut at the bottom: {_name(item)}")
        elif isinstance(item, ElideLabel):
            if item.text() and room.width() < 40:
                faults.append(f"no room to read: {_name(item)} has {room.width()} px")
            if room.height() < metrics.height() - 1:
                faults.append(f"text cut at the bottom: {_name(item)}")
        elif isinstance(item, QLabel) and item.text():
            if item.wordWrap():
                if item.height() < item.heightForWidth(item.width()):
                    faults.append(f"text cut at the bottom: {_name(item)} {item.height()} < {item.heightForWidth(item.width())}")
                widest = max((metrics.horizontalAdvance(word) for word in item.text().split()), default=0)
                if widest > room.width():
                    faults.append(f"a word is wider than its label: {_name(item)}")
            elif item.sizeHint().width() > item.width() or item.sizeHint().height() > item.height():
                faults.append(f"text cut: {_name(item)} needs {item.sizeHint().width()}x{item.sizeHint().height()}, "
                              f"has {item.width()}x{item.height()}")
        elif isinstance(item, QPushButton) and item.text():
            option = QStyleOptionButton()
            item.initStyleOption(option)
            space = item.style().subElementRect(QStyle.SE_PushButtonContents, option, item)
            icon = 0 if item.icon().isNull() else item.iconSize().width() + (AppButton.GAP if isinstance(item, AppButton) else 4)
            needs = metrics.horizontalAdvance(item.text()) + icon
            if needs > space.width() + 1 or metrics.height() > space.height() + 2:
                faults.append(f"button text cut: {_name(item)} needs {needs}x{metrics.height()}, has {space.width()}x{space.height()}")
        elif isinstance(item, QCheckBox) and item.sizeHint().width() > item.width():
            faults.append(f"switch text cut: {_name(item)}")
        elif isinstance(item, QComboBox):
            if metrics.horizontalAdvance(item.currentText()) > item.width() - 40:
                faults.append(f"choice text cut: {_name(item)} '{item.currentText()}'")
        elif isinstance(item, QLineEdit) and not item.text() and not isinstance(item.parentWidget(), QComboBox):
            if metrics.horizontalAdvance(item.placeholderText()) > item.width() - 20:
                faults.append(f"hint text cut: '{item.placeholderText()[:50]}'")
        if isinstance(item, QScrollArea) and item.widget() and item.widget().width() > item.viewport().width():
            faults.append(f"scrolls sideways: {_name(item)} {item.widget().width()} > {item.viewport().width()}")
        parent = item.parentWidget()
        inside_scroller = isinstance(parent.parentWidget(), QAbstractScrollArea) or isinstance(parent, QAbstractScrollArea)
        if parent is not None and not inside_scroller and not parent.rect().adjusted(-1, -1, 1, 1).contains(item.geometry()):
            faults.append(f"outside its box: {_name(item)} {item.geometry().getRect()} in {_name(parent)} {parent.rect().getRect()}")
    # Text and controls that share a parent must not sit on top of each other.
    leaves = [w for w in root.findChildren(QWidget)
              if isinstance(w, (QLabel, QPushButton, QLineEdit, QCheckBox, QComboBox)) and w.isVisibleTo(root)
              and not w.isWindow()]
    for i, one in enumerate(leaves):
        for two in leaves[i + 1:]:
            if one.parentWidget() is two.parentWidget():
                both = one.geometry().intersected(two.geometry())
                if both.width() > 1 and both.height() > 1:
                    faults.append(f"overlap: {_name(one)} and {_name(two)}")
    # Hand-painted or fixed children must stay inside the page horizontally.
    for item in leaves:
        area = item.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area is not None:
            left = item.mapTo(area.viewport(), QPoint(0, 0)).x()
            if QRect(left, 0, item.width(), 1).right() > area.viewport().width() or left < 0:
                faults.append(f"past the edge of the page: {_name(item)}")
    return faults
