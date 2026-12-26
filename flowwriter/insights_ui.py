"""Native usage dashboard over existing saved history; no network requests."""
from __future__ import annotations

from datetime import date, timedelta
import sqlite3

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPen, QPainter
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QBoxLayout, QTabBar,
    QProgressBar, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QStyledItemDelegate, QStyle,
)

from .dashboard_widgets import ElideLabel, label, surface, button, divider, page_heading
from .insights import UsageSummary, ranked_counts
from .labels import status_label
from .sources_ui import SourcesCard
from .theme import theme


class RankedUsage(QWidget):
    """Directly labeled composition bars; the labels also work without color."""

    def __init__(self):
        super().__init__()
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(16)

    def set_counts(self, counts):
        while self.body.count():
            self.body.takeAt(0).widget().deleteLater()
        total = sum(counts.values())
        if not total:
            self.body.addWidget(label("Your saved activity will appear here.", "muted", True))
            return
        ranked = ranked_counts(counts)
        largest = max(count for _name, count in ranked)
        for name, count in ranked:
            row = QWidget()
            content = QVBoxLayout(row)
            content.setContentsMargins(0, 0, 0, 0)
            content.setSpacing(7)
            heading = QHBoxLayout()
            title = ElideLabel(name)
            title.setAccessibleName(name)
            heading.addWidget(title, 1)
            heading.addWidget(label(f"{count:,}, {count / total:.0%}", "muted"))
            content.addLayout(heading)
            bar = QProgressBar()
            bar.setObjectName("usageBar")
            bar.setRange(0, largest)        # the longest bar is the most used; the text gives the share
            bar.setValue(count)
            bar.setTextVisible(False)
            bar.setFixedHeight(8)
            bar.setAccessibleName(f"{name}: {count} of {total} transformations")
            content.addWidget(bar)
            self.body.addWidget(row)


class CalendarCell(QStyledItemDelegate):
    """Paint heat colors explicitly while retaining Qt's accessible table model."""

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        level = index.data(Qt.UserRole)
        painter.setBrush(theme.color(f"heat{level}") if level is not None else Qt.NoBrush)
        selected = option.state & QStyle.State_Selected
        painter.setPen(QPen(theme.color("ink"), 2) if selected else Qt.NoPen)
        painter.drawRoundedRect(option.rect.adjusted(2, 2, -2, -2), 2, 2)
        painter.restore()


class ActivityCalendar(QWidget):
    """26 weeks of daily counts in square cells, with native keyboard use and accessible cell names."""

    WEEKS, LARGEST = 26, 22

    def __init__(self):
        super().__init__()
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        self.grid = QTableWidget(7, self.WEEKS)
        self.grid.setObjectName("calendar")
        self.grid.setItemDelegate(CalendarCell(self.grid))
        for header in (self.grid.horizontalHeader(), self.grid.verticalHeader()):
            header.hide()
            header.setMinimumSectionSize(6)
            header.setSectionResizeMode(QHeaderView.Fixed)
        self.grid.setShowGrid(False)
        self.grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid.setAccessibleName("Daily transformations. Use arrow keys to inspect dates.")
        self.grid.currentCellChanged.connect(self._select_day)
        body.addWidget(self.grid)
        self.selected_day = label("", "muted", True)
        body.addWidget(self.selected_day)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        size = max(8, min(self.LARGEST, (self.width() - 2) // self.WEEKS))
        self.grid.horizontalHeader().setDefaultSectionSize(size)
        self.grid.verticalHeader().setDefaultSectionSize(size)
        self.grid.setFixedHeight(size * 7 + 2)

    def set_summary(self, summary):
        today = summary.today
        start = today - timedelta(days=today.weekday() + 25 * 7)
        for column in range(self.WEEKS):
            for row in range(7):
                day = start + timedelta(days=column * 7 + row)
                count = summary.days.get(day, 0)
                description = f"{day:%a, %b %d, %Y}: {count} transformations"
                item = QTableWidgetItem()
                item.setData(Qt.AccessibleTextRole, description)
                item.setToolTip(description)
                index = 0 if count == 0 else 1 if count == 1 else 2 if count < 4 else 3 if count < 8 else 4
                item.setData(Qt.UserRole, index if day <= today else None)
                if day > today:
                    item.setFlags(Qt.NoItemFlags)
                self.grid.setItem(row, column, item)
        self.grid.setCurrentCell(today.weekday(), 25)
        self._select_day(today.weekday(), 25)

    def _select_day(self, row, column, *_):
        item = self.grid.item(row, column)
        if item:
            self.selected_day.setText(item.data(Qt.AccessibleTextRole))


class InsightsPanel(QWidget):
    """Composes metrics and charts; aggregates bounded storage batches on demand."""

    READY = "Saved activity, all time."

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.summary = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._next_batch)
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(18)
        refresh = button("Refresh", icon_name="reuse")
        refresh.clicked.connect(self.refresh)
        self.status = label(self.READY, "muted", True)
        body.addLayout(page_heading("Insights", self.status, refresh))
        tabs = QVBoxLayout()
        tabs.setSpacing(0)
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.addTab("Your usage")
        self.tabs.addTab("Your writing")
        tabs.addWidget(self.tabs)
        tabs.addWidget(divider())
        body.addLayout(tabs)
        usage, writing = QWidget(), QWidget()       # not a QStackedWidget: that makes both tabs as tall as the taller one
        self.tabs.currentChanged.connect(lambda index: (usage.setVisible(index == 0), writing.setVisible(index == 1)))
        body.addWidget(usage)
        body.addWidget(writing)
        writing.hide()
        usage_body = QVBoxLayout(usage)
        usage_body.setContentsMargins(0, 0, 0, 0)
        usage_body.setSpacing(14)
        self.metrics_row = QBoxLayout(QBoxLayout.LeftToRight)
        self.metrics_row.setSpacing(14)
        self.metrics = {}
        self.metric_captions = {}
        for key, caption, detail in (
            ("words", "Words generated", "Words in saved results, including ones you discarded"),
            ("completed", "Transformations", "Finished requests in your saved history"),
            ("used", "Results used", ""),
        ):
            card, content = surface(18)
            content.setSpacing(2)
            value = label("—", "insightValue")
            self.metrics[key] = value
            content.addWidget(value)
            self.metric_captions[key] = label(caption, "muted", True)
            content.addWidget(self.metric_captions[key])
            content.addStretch()
            card.setToolTip(detail)
            self.metrics_row.addWidget(card, 1)
        usage_body.addLayout(self.metrics_row)
        self.charts_row = QBoxLayout(QBoxLayout.LeftToRight)
        self.charts_row.setSpacing(14)
        source_card, source = surface(18)
        source.setSpacing(3)
        source.addWidget(label("Where you write", "h2"))
        self.source_count = label("", "muted", True)
        source.addWidget(self.source_count)
        source.addSpacing(6)
        self.sources = SourcesCard()
        source.addWidget(self.sources)
        source.addStretch()
        self.charts_row.addWidget(source_card, 1)
        streak_card, streak = surface(18)
        streak.setSpacing(3)
        self.streak_title = label("Your writing streak", "h2")
        streak.addWidget(self.streak_title)
        self.longest = label("", "muted", True)
        streak.addWidget(self.longest)
        streak.addSpacing(8)
        self.calendar = ActivityCalendar()
        streak.addWidget(self.calendar)
        streak.addStretch()
        self.charts_row.addWidget(streak_card, 1)
        usage_body.addLayout(self.charts_row)
        self.writing_row = QBoxLayout(QBoxLayout.LeftToRight, writing)
        self.writing_row.setContentsMargins(0, 0, 0, 0)
        self.writing_row.setSpacing(14)
        for title, caption, attr in (
            ("Most-used actions", "Finished requests", "actions"),
            ("What happened to your results", "All requests, including failed and cancelled ones", "outcomes"),
        ):
            card, content = surface(18)
            content.setSpacing(3)
            content.addWidget(label(title, "h2"))
            content.addWidget(label(caption, "muted", True))
            content.addSpacing(10)
            chart = RankedUsage()
            setattr(self, attr, chart)
            content.addWidget(chart)
            content.addStretch()
            self.writing_row.addWidget(card, 1)
        self.note = label("", "muted", True)
        body.addWidget(self.note)
        body.addStretch(1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for row, width in ((self.charts_row, 780), (self.writing_row, 600), (self.metrics_row, 520)):
            row.setDirection(QBoxLayout.LeftToRight if self.width() >= width else QBoxLayout.TopToBottom)

    def refresh(self):
        self._timer.stop()
        self.status.setText("Updating your saved activity…")
        self._pending = UsageSummary(date.today())
        self._after_id = 0
        try:
            self._through_id = self.store.insight_boundary()
        except sqlite3.Error:
            self.status.setText("Could not load saved activity. Try Refresh.")
            return
        self._timer.start(0)

    def _next_batch(self):
        try:
            records = self.store.insight_batch(self._after_id, self._through_id)
        except sqlite3.Error:
            self.status.setText("Could not load saved activity. Try Refresh.")
            return
        for record in records:
            self._pending.add(record)
        if records:
            self._after_id = records[-1].id
        if records and self._after_id < self._through_id:
            self._timer.start(0)
            return
        self.summary = self._pending
        self._render()

    def _render(self):
        summary = self.summary
        self.metrics["words"].setText(f"{summary.words:,}" if summary.unreadable < summary.completed or not summary.completed else "—")
        self.metrics["completed"].setText(f"{summary.completed:,}")
        self.metrics["used"].setText(f"{summary.used_percent:.0f}%")
        self.metric_captions["used"].setText(f"Results used, {summary.used:,} of {summary.completed:,}")
        self.metrics["used"].setToolTip(f"{summary.used:,} of {summary.completed:,} completed results were copied or applied.")
        apps = len(summary.apps)
        self.source_count.setText(f"{apps} app{'s' if apps != 1 else ''}. Select one to see details." if apps else "Grouped by app")
        self.sources.set_summary(summary)
        self.actions.set_counts(summary.actions)
        self.outcomes.set_counts({status_label(key): value for key, value in summary.outcomes.items()})
        days = summary.current_streak
        self.streak_title.setText(f"{days} day{'s' if days != 1 else ''} in a row")
        longest = summary.longest_streak
        self.longest.setText("The last 26 weeks. Stronger blue means more writing. "
                             f"Your longest streak is {longest} day{'s' if longest != 1 else ''}.")
        self.calendar.set_summary(summary)
        self.status.setText(self.READY)
        note = "Based on saved history on this device. Private or unsaved activity is excluded. Word counts use whitespace-separated output."
        if summary.unreadable:
            note += f" {summary.unreadable:,} completed records could not be unlocked; word and source totals cover readable records only."
        if self.store.get_pref("private_mode") == "true" or self.store.get_pref("save_history", "true") != "true" or self.store.cipher is None:
            note += " New activity is not being saved."
        self.note.setText(note)
