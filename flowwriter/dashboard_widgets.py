"""Presentation-only pieces composed by the desktop dashboard."""
from __future__ import annotations

from PySide6.QtCore import Qt, QPointF, QRectF, QSize, Signal, QRect, QEvent, QTimer
from PySide6.QtGui import (QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient,
                          QTextDocument, QTextCursor, QTextBlockFormat, QPalette, QAbstractTextDocumentLayout)
from PySide6.QtWidgets import (QComboBox, QFrame, QLabel, QPushButton, QHBoxLayout,
                              QVBoxLayout, QWidget, QScrollArea, QSizePolicy,
                              QStyle, QStyleOptionButton, QStylePainter, QSplitter, QSplitterHandle)

from .icons import action_tile, icon
from .insights import split_source
from .labels import when
from .theme import theme


def label(text, style="", wrap=False):
    item = QLabel(str(text))
    item.setTextFormat(Qt.PlainText)
    if style:
        item.setObjectName(style)
    item.setWordWrap(wrap)
    return item


class ElideLabel(QLabel):
    """One line that is shortened with "…" to the space it has, with the full text in the tooltip.

    This is the only place the app shortens text to fit, so nothing is ever cut without a sign.
    """

    def __init__(self, text="", style="", mode=Qt.ElideRight):
        super().__init__()
        self.mode = mode
        self.setTextFormat(Qt.PlainText)
        if style:
            self.setObjectName(style)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def setText(self, text):
        super().setText(str(text))
        self._sync_tooltip()

    def _shown(self) -> str:
        line = " ".join(self.text().split())
        return self.fontMetrics().elidedText(line, self.mode, self.contentsRect().width())

    def _sync_tooltip(self):
        self.setToolTip(self.text()[:1000] if self._shown() != self.text() else "")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_tooltip()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(self.contentsRect(), self.alignment().value | Qt.TextSingleLine.value, self._shown())
        painter.end()


class IconView(QWidget):
    """An icon that is not a button. It follows theme changes, unlike a label holding a picture."""

    def __init__(self, picture, size=20):
        super().__init__()
        self.picture = picture
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        painter = QPainter(self)
        self.picture.paint(painter, self.rect())
        painter.end()


def surface(inner_padding=18, muted=False):
    card = QFrame()
    card.setObjectName("surfaceMuted" if muted else "surface")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(inner_padding, inner_padding, inner_padding, inner_padding)
    layout.setSpacing(9)
    return card, layout


class AppButton(QPushButton):
    """A push button whose icon and text sit together with an even gap, centred on both axes.

    Qt's own layout puts the icon about 4 px from the text and rounds its position, so icons
    look cramped and a pixel off. Here the background still comes from the stylesheet, and the
    icon and text are drawn as one centred group with GAP pixels between them.
    """
    GAP = 8
    LEFT_ALIGNED = frozenset({"navButton", "navActive", "recentRow"})   # these keep Qt's own layout

    def _has_group(self) -> bool:
        return (not self.icon().isNull() and bool(self.text())
                and self.objectName() not in self.LEFT_ALIGNED)

    def sizeHint(self):
        hint = super().sizeHint()
        return hint + QSize(self.GAP - 4, 0) if self._has_group() else hint

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        return hint + QSize(self.GAP - 4, 0) if self._has_group() else hint

    def paintEvent(self, event):
        if not self._has_group():
            return super().paintEvent(event)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        text, icon_ = option.text, QIcon(self.icon())    # a copy: clearing the option must not clear it
        option.text, option.icon = "", QIcon()
        painter = QStylePainter(self)
        painter.drawControl(QStyle.CE_PushButton, option)       # background, border, focus ring
        area = self.style().subElementRect(QStyle.SE_PushButtonContents, option, self)
        size = self.iconSize()
        metrics = self.fontMetrics()
        text_width = metrics.horizontalAdvance(text)
        left = area.left() + (area.width() - (size.width() + self.GAP + text_width)) / 2
        mode = QIcon.Normal if self.isEnabled() else QIcon.Disabled
        pixmap = icon_.pixmap(size, self.devicePixelRatioF(), mode, QIcon.Off)
        ratio = self.devicePixelRatioF()        # line the icon up with whole screen pixels at any scale
        top = area.top() + (area.height() - size.height()) / 2
        painter.drawPixmap(QPointF(round(left * ratio) / ratio, round(top * ratio) / ratio), pixmap)
        group = QPalette.Active if self.isEnabled() else QPalette.Disabled
        painter.setPen(self.palette().color(group, QPalette.ButtonText))
        painter.setFont(self.font())
        painter.drawText(QRect(round(left) + size.width() + self.GAP, area.top(), text_width + 4, area.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, text)


def button(text, primary=False, icon_name=None):
    item = AppButton(text)
    if primary:
        item.setObjectName("primary")
    item.setCursor(Qt.PointingHandCursor)
    if icon_name:
        # Match the icon to the text colour of the button style it sits in.
        item.setIcon(icon(icon_name, "on_btn" if primary else "ink"))
        item.setIconSize(QSize(18, 18))
    return item


def icon_button(name, tooltip):
    item = button("")
    item.setIcon(icon(name, "mut"))
    item.setIconSize(QSize(18, 18))
    item.setObjectName("iconButton")
    item.setFixedSize(34, 34)
    item.setToolTip(tooltip)
    item.setAccessibleName(tooltip)
    return item


def divider():
    line = QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    return line


def page_heading(title, sub, *controls):
    """The page name and what it is for, with the page's own buttons at the right."""
    row = QHBoxLayout()
    row.setSpacing(10)
    text = QVBoxLayout()
    text.setSpacing(3)
    text.addWidget(label(title, "h1"))
    text.addWidget(label(sub, "muted", True) if isinstance(sub, str) else sub)
    row.addLayout(text, 1)
    for control in controls:
        row.addWidget(control, 0, Qt.AlignTop)
    return row


def option_row(title, detail, control):
    """One setting: its name, a short explanation, and the control for it. Pass a label for text that changes."""
    row = QWidget()
    line = QHBoxLayout(row)
    line.setContentsMargins(16, 10, 14, 10)
    line.setSpacing(16)
    text = QVBoxLayout()
    text.setSpacing(1)
    text.addWidget(label(title, "h3", True) if isinstance(title, str) else title)
    if detail:
        text.addWidget(label(detail, "muted", True) if isinstance(detail, str) else detail)
    line.addLayout(text, 1)
    row.setMinimumHeight(52)
    if isinstance(title, str) and not control.accessibleName():
        control.setAccessibleName(title)
    line.addWidget(control, 0, Qt.AlignVCenter)
    return row


def options_card(*rows):
    card, body = surface(0)
    body.setSpacing(0)
    for i, row in enumerate(rows):
        if i:
            body.addWidget(divider())
        body.addWidget(row)
    return card


def keycaps(*keys):
    """Keys drawn as small caps, for example Ctrl and Enter."""
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(5)
    for key in keys:
        row.addWidget(label(key, "key"))
    holder.setAccessibleName(" + ".join(keys))
    return holder


class ScrollFade(QWidget):
    def __init__(self, parent, top=False, color="win"):
        super().__init__(parent)
        self.top = top
        self.color = color
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)

    def paintEvent(self, event):
        painter = QPainter(self)
        solid, clear = theme.color(self.color), theme.color(self.color)
        solid.setAlpha(255)
        clear.setAlpha(0)
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0, solid if self.top else clear)
        gradient.setColorAt(1, clear if self.top else solid)
        painter.fillRect(self.rect(), gradient)
        painter.end()


class BottomFade(ScrollFade):
    """Fades the last lines of a scrolling area into the background, as a sign that there is more below."""

    def __init__(self, area, color="win"):
        super().__init__(area.viewport(), color=color)
        self.area = area
        area.viewport().installEventFilter(self)
        area.verticalScrollBar().valueChanged.connect(self._place)
        area.verticalScrollBar().rangeChanged.connect(self._place)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self._place()
        return super().eventFilter(watched, event)

    def _place(self, *_args):
        view, bar = self.area.viewport(), self.area.verticalScrollBar()
        self.setGeometry(0, view.height() - 28, view.width(), 28)
        self.setVisible(bar.value() < bar.maximum())
        self.raise_()


class SoftScrollArea(QScrollArea):
    """Fade scroll boundaries into the surface behind them without intercepting input."""

    def __init__(self, fade="win"):
        super().__init__()
        self.top_fade = ScrollFade(self.viewport(), top=True, color=fade)
        self.bottom_fade = ScrollFade(self.viewport(), color=fade)
        self.viewport().installEventFilter(self)
        self.verticalScrollBar().valueChanged.connect(self._position_fades)
        self.verticalScrollBar().rangeChanged.connect(self._position_fades)

    def eventFilter(self, watched, event):
        if watched is self.viewport() and event.type() == QEvent.Resize:
            self._position_fades()
        return super().eventFilter(watched, event)

    def _position_fades(self, *_):
        bounds = self.viewport().rect()
        bar = self.verticalScrollBar()
        self.top_fade.setGeometry(0, 0, bounds.width(), 22)
        self.bottom_fade.setGeometry(0, max(0, bounds.height() - 28), bounds.width(), 28)
        self.top_fade.setVisible(bar.value() > bar.minimum())
        self.bottom_fade.setVisible(bar.value() < bar.maximum())
        self.top_fade.raise_()
        self.bottom_fade.raise_()


class PaneHandle(QSplitterHandle):
    """The edge between two panes: a thin line, blue while it can be dragged."""

    def __init__(self, splitter):
        super().__init__(splitter.orientation(), splitter)
        self.setAttribute(Qt.WA_Hover)
        self.setToolTip("Drag to resize")

    def paintEvent(self, _event):
        painter = QPainter(self)
        active = self.underMouse()
        if active or self.splitter().line:
            edge = QRect(self.width() // 2 - active, 0, 1 + active, self.height())
            if self.orientation() == Qt.Vertical:
                edge = QRect(0, self.height() // 2 - active, self.width(), 1 + active)
            painter.fillRect(edge, theme.color("acc" if active else "line"))


class PaneSplitter(QSplitter):
    """Two panes that the user can resize, side by side or one above the other. The size of one is remembered."""

    def __init__(self, store, name, line=True, gap=9, keep=0, orientation=Qt.Horizontal):
        super().__init__(orientation)
        self.keep = keep                # which pane has the remembered size: 0 the first, 1 the second
        self.line = line                # draw the edge even when the pointer is not on it
        self._store, self._name = store, "pane_width:" + name
        self.setChildrenCollapsible(False)
        self.setHandleWidth(gap)
        self.splitterMoved.connect(self._keep)
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.setInterval(400)    # once the dragging has stopped
        self._later.timeout.connect(lambda: self._store.set_pref(self._name, str(self.sizes()[self.keep])))

    def createHandle(self):
        return PaneHandle(self)

    def _keep(self, *_args):
        self._later.start()

    def place(self, default):
        """Give that pane its remembered size, or `default` pixels. Call it before showing a hidden pane."""
        saved = self._store.get_pref(self._name, "")
        size = int(saved) if saved.isdigit() and int(saved) else int(default)
        whole = self.width() if self.orientation() == Qt.Horizontal else self.height()
        rest = max(1, whole - size - self.handleWidth())
        self.setSizes([rest, size] if self.keep else [size, rest])


class SelectField(QComboBox):
    """Native combo-box behavior with the shared vector disclosure icon."""

    def wheelEvent(self, event):
        event.ignore()          # scroll the pane; never change a setting by scrolling over it

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        bounds = QRect(self.width() - 26, (self.height() - 14) // 2, 14, 14)
        icon("chevron-down", "mut").paint(painter, bounds)
        painter.end()


class HeroCard(QFrame):
    """The welcome banner: a blue card with flowing lines that fade out towards the text."""

    RADIUS = 14

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width, height = self.width(), self.height()
        box = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        base = QLinearGradient(0, 0, width, height * 1.4)
        base.setColorAt(0, QColor("#141B33"))
        base.setColorAt(1, QColor("#22378A"))
        painter.setPen(QPen(QColor(255, 255, 255, 26), 1))
        painter.setBrush(base)
        painter.drawRoundedRect(box, self.RADIUS, self.RADIUS)
        glow = QRadialGradient(QPointF(width * .88, 0), max(width * .5, 1))
        glow.setColorAt(0, QColor(76, 116, 236, 255))
        glow.setColorAt(1, QColor(76, 116, 236, 0))
        painter.setBrush(glow)
        painter.drawRoundedRect(box, self.RADIUS, self.RADIUS)
        outline = QPainterPath()
        outline.addRoundedRect(box, self.RADIUS, self.RADIUS)
        painter.setClipPath(outline)
        # The lines keep their shape and sit against the right edge at any card width.
        scale = height / 160
        painter.translate(width - 300 * scale, 0)
        painter.scale(scale, scale)
        ink = QLinearGradient(0, 0, 0, 160)
        ink.setColorAt(0, QColor(255, 255, 255, 0))
        ink.setColorAt(.3, QColor(201, 216, 255, 190))
        ink.setColorAt(.65, QColor(143, 176, 255, 178))
        ink.setColorAt(1, QColor(143, 176, 255, 0))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(ink, 1.3))
        for offset in range(0, 84, 6):
            line = QPainterPath(QPointF(70 + offset * .6, 165))
            line.cubicTo(250 + offset * .1, 105, 40 + offset * .5, 75, 190 + offset * .75, -8)
            painter.drawPath(line)
        painter.end()


class ReadableText(QLabel):
    """Plain text layout with modest leading above the native font metrics."""

    def __init__(self, text):
        super().__init__(text)
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _document(self, width):
        document = QTextDocument()
        document.setDocumentMargin(0)
        document.setDefaultFont(self.font())
        document.setPlainText(self.text())
        cursor = QTextCursor(document)
        cursor.select(QTextCursor.Document)
        block = QTextBlockFormat()
        block.setLineHeight(self.fontMetrics().height() * 1.15, QTextBlockFormat.FixedHeight.value)
        cursor.mergeBlockFormat(block)
        document.setTextWidth(max(1, width))
        return document

    def heightForWidth(self, width):
        return int(self._document(width).size().height()) + 2

    def sizeHint(self):
        return QSize(360, self.heightForWidth(360))

    def minimumSizeHint(self):
        return QSize(0, int(self.fontMetrics().height() * 1.15) + 2)

    def paintEvent(self, event):
        painter = QPainter(self)
        context = QAbstractTextDocumentLayout.PaintContext()
        context.palette.setColor(QPalette.Text, self.palette().color(QPalette.WindowText))
        document = self._document(self.width())
        document.documentLayout().draw(painter, context)
        painter.end()


class RecentEntry(QFrame):
    """One saved result: what was written, which action made it, and where and when."""

    opened = Signal()
    copied = Signal()

    def __init__(self, record):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 9, 10, 9)
        layout.setSpacing(12)
        layout.addWidget(IconView(action_tile(record["action"]), 28))
        text = QVBoxLayout()
        text.setSpacing(2)
        content = " ".join((record["output_text"] or record["input_text"]).split())
        text.addWidget(ElideLabel(content[:400], "body"))
        source = split_source(record["source_app"])[0] if record["source_app"] else ""
        text.addWidget(ElideLabel(f"{record['action']}{' in ' + source if source else ''}, {when(record['created_at'])}", "muted"))
        layout.addLayout(text, 1)
        for name, tooltip, signal in (
            ("copy", "Copy transformed text", self.copied),
            ("chevron", "Open in History", self.opened),
        ):
            control = icon_button(name, tooltip)
            control.clicked.connect(lambda checked=False, target=signal: target.emit())
            layout.addWidget(control, 0, Qt.AlignVCenter)
