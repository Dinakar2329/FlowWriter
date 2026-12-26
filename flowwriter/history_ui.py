"""The reading pane beside the History list."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .dashboard_widgets import ElideLabel, SoftScrollArea, button, divider, icon_button, label
from .domain import REPLY_NOTE
from .icons import icon
from .labels import status_label, when
from .reading import FlowText


class RecordView(SoftScrollArea):
    """One saved result: what you got, what you started with, and how it was made."""

    copy_requested = Signal(object)
    reuse_requested = Signal(object)
    favorite_requested = Signal(object)
    delete_requested = Signal(object)
    close_requested = Signal()

    FACTS = ("Action", "From", "Saved", "Status", "Model", "Time taken", "Instruction")

    def __init__(self):
        super().__init__()
        self.record = None
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAccessibleName("Saved result")
        self.viewport().setAutoFillBackground(False)
        page = QWidget()
        page.setObjectName("page")
        self.setWidget(page)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(18, 14, 16, 20)
        self.body = QWidget()
        outer.addWidget(self.body)
        outer.addStretch()
        column = QVBoxLayout(self.body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        head = QHBoxLayout()
        head.addWidget(label("Result", "eyebrow"), 1)
        self.close_button = icon_button("close", "Close this result (Esc)")
        self.close_button.clicked.connect(self.close_requested)
        head.addWidget(self.close_button)
        column.addLayout(head)
        self.result = FlowText("reading", "Result")
        column.addWidget(self.result)
        self.missing = label("Nothing was saved for this request because it did not finish.", "error", True)
        column.addWidget(self.missing)
        column.addSpacing(10)
        column.addWidget(label("Original", "eyebrow"))
        self.original = FlowText("original", "Original")
        column.addWidget(self.original)
        column.addSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.copy = button("Copy", icon_name="copy")
        self.copy.clicked.connect(lambda: self.copy_requested.emit(self.record))
        row.addWidget(self.copy)
        self.reuse = button("Open in Scratchpad")
        self.reuse.setObjectName("textButton")
        self.reuse.clicked.connect(lambda: self.reuse_requested.emit(self.record))
        row.addWidget(self.reuse)
        row.addStretch()
        self.star = icon_button("star", "Add to favorites")
        self.star.clicked.connect(lambda: self.favorite_requested.emit(self.record))
        row.addWidget(self.star)
        self.delete = icon_button("trash", "Delete this entry")
        self.delete.clicked.connect(lambda: self.delete_requested.emit(self.record))
        row.addWidget(self.delete)
        column.addLayout(row)
        column.addSpacing(8)
        self.facts = {}
        for name in self.FACTS:
            column.addWidget(divider())
            line = QHBoxLayout()
            line.setContentsMargins(0, 3, 0, 3)
            line.setSpacing(16)
            line.addWidget(label(name, "muted"))
            self.facts[name] = ElideLabel("", "small")
            self.facts[name].setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            line.addWidget(self.facts[name], 1)
            column.addLayout(line)
        self.body.hide()

    def show_record(self, record) -> None:
        """Show an entry. Showing the same entry again keeps the reading position and any selected text."""
        if record == self.record:
            return
        moved = not (record and self.record and record["id"] == self.record["id"])
        before, self.record = self.record, record
        self.reuse.setText("Open in Chat" if record and record["instruction"].startswith(REPLY_NOTE) else "Open in Scratchpad")
        self.body.setVisible(record is not None)
        if record is None:
            return
        if moved or before["output_text"] != record["output_text"]:
            self.result.show_text(record["output_text"])
            self.original.show_text(record["input_text"])
        written = bool(record["output_text"].strip())
        self.result.setVisible(written)
        self.missing.setVisible(not written)
        self.copy.setEnabled(written)
        favorite = bool(record["is_favorite"])
        self.star.setIcon(icon("star", "acc", "fill") if favorite else icon("star", "mut"))
        self.star.setToolTip("Remove from favorites" if favorite else "Add to favorites")
        self.star.setAccessibleName(self.star.toolTip())
        seconds = record["latency_ms"] / 1000
        values = (record["action"], record["source_app"] or "Not known", when(record["created_at"]), status_label(record["status"]),
                  ", ".join(part for part in (record["model"], record["provider_name"]) if part),
                  f"{seconds:.1f} s" if seconds else "", " ".join(record["instruction"].split()))
        for name, value in zip(self.FACTS, values):
            self.facts[name].setText(value or "Not recorded")
        if moved:
            self.verticalScrollBar().setValue(0)
