"""Dialogs in the app's own theme, whatever theme the desktop uses."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel, QLineEdit, QMessageBox, QVBoxLayout

from .icons import app_icon
from .theme import theme


def _style_dialog(dialog):
    dialog.setPalette(theme.palette())
    dialog.setWindowIcon(app_icon())


def _style_caption(dialog):
    if QApplication.platformName() == "windows":
        from .windows import apply_titlebar
        apply_titlebar(int(dialog.winId()), theme.dark, theme.hex("win"), theme.hex("ink"), theme.hex("line"))


class ThemedDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        _style_dialog(self)

    def showEvent(self, event):
        super().showEvent(event)
        _style_caption(self)


def ask_line(parent, title: str, name: str, text: str, accept: str) -> str:
    """Ask for one line, starting from `text`. Empty when it is cancelled."""
    dialog = ThemedDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setMinimumWidth(420)
    column = QVBoxLayout(dialog)
    column.setContentsMargins(20, 18, 20, 18)
    column.setSpacing(10)
    column.addWidget(QLabel(name))
    line = QLineEdit(text)
    line.setAccessibleName(name)
    line.setMaxLength(120)
    line.selectAll()
    column.addWidget(line)
    buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
    done = buttons.addButton(accept, QDialogButtonBox.AcceptRole)
    done.setObjectName("primary")
    done.setDefault(True)
    line.textChanged.connect(lambda words: done.setEnabled(bool(words.strip())))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    column.addWidget(buttons)
    try:
        return line.text().strip() if dialog.exec() == QDialog.Accepted else ""
    finally:
        dialog.deleteLater()


class MessageBox(QMessageBox):
    def __init__(self, icon, title, text, buttons, parent=None):
        super().__init__(icon, title, text, buttons, parent)
        self.setOption(QMessageBox.Option.DontUseNativeDialog, True)
        self.setTextFormat(Qt.PlainText)
        _style_dialog(self)

    def showEvent(self, event):
        super().showEvent(event)
        _style_caption(self)

    @classmethod
    def _open(cls, parent, title, text, icon, buttons, default):
        dialog = cls(icon, title, text, buttons, parent)
        dialog.setDefaultButton(default)
        escape = cls.No if buttons & cls.No else cls.Cancel if buttons & cls.Cancel else cls.Ok
        if buttons & escape:
            dialog.setEscapeButton(escape)
        try:
            return cls.StandardButton(dialog.exec())
        finally:
            dialog.deleteLater()

    @classmethod
    def question(cls, parent, title, text, buttons=QMessageBox.Yes | QMessageBox.No, default=QMessageBox.No):
        return cls._open(parent, title, text, cls.Question, buttons, default)

    @classmethod
    def information(cls, parent, title, text, buttons=QMessageBox.Ok, default=QMessageBox.Ok):
        return cls._open(parent, title, text, cls.Information, buttons, default)

    @classmethod
    def warning(cls, parent, title, text, buttons=QMessageBox.Ok, default=QMessageBox.Ok):
        return cls._open(parent, title, text, cls.Warning, buttons, default)
