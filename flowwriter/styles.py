"""The desktop stylesheet, filled in with the current theme's colours and font."""
from __future__ import annotations

from string import Template

from .theme import theme

# Sizes in points at 96 dpi: 9pt = 12px captions, 9.75pt = 13px support, 10.5pt = 14px rows,
# 11.25pt = 15px reading and card titles, 18pt = 24px page titles.
SHEET = Template(r'''
QWidget { font-family: $family; color: $ink; font-size: 10.5pt; }
QMainWindow, QWidget#root { background: $win; }
QDialog, QMessageBox { background: $win; color: $ink; }
QMessageBox QLabel { color: $ink; background: transparent; }
QMessageBox QPushButton { min-width: 68px; }
QMessageBox QPushButton:default { background: $btn; border-color: $btn; color: $on_btn; }
QWidget#page, QScrollArea, QStackedWidget { background: transparent; }
QFrame#workspace { background: $win; border: none; }
QFrame#sidebar { background: $nav; border: none; border-right: 1px solid $line; }
QFrame#surface, QFrame#surfaceMuted { background: $pane; border: 1px solid $line; border-radius: 12px; }
QFrame#bubble { background: $key; border: none; border-radius: 14px; }
QFrame#answer { background: transparent; border: none; }
QFrame#composer { background: $field; border: 1px solid $edge; border-radius: 12px; }
QFrame#composer[active="true"] { border-color: $acc; }
QTextEdit#composerText, QTextEdit#composerText:focus { background: transparent; border: none; padding: 0; font-size: 11.25pt; }
QComboBox#quiet, QComboBox#quiet:focus { background: transparent; border: 1px solid transparent; color: $mut; font-size: 9.75pt; padding-left: 6px; padding-right: 24px; }
QComboBox#quiet:hover, QComboBox#quiet:focus { color: $ink; }
QFrame#divider { background: $line; border: none; }
QLabel { background: transparent; border: none; }
QLabel#logo { font-weight: 600; font-size: 12.75pt; letter-spacing: -0.3px; }
QLabel#h1 { font-weight: 600; font-size: 18pt; letter-spacing: -0.4px; }
QLabel#h2 { font-weight: 600; font-size: 11.25pt; }
QLabel#h3 { font-weight: 500; font-size: 10.5pt; }
QLabel#muted, QLabel#fieldLabel { font-size: 9.75pt; color: $mut; }
QLabel#eyebrow, QLabel#navHeading { font-weight: 500; font-size: 9pt; color: $mut; }
QLabel#bigMetric { font-size: 12pt; font-weight: 600; }
QLabel#heroText { font-size: 16.5pt; font-weight: 600; letter-spacing: -0.4px; color: #FFFFFF; }
QLabel#heroSub { color: #C5D0F2; font-size: 10.5pt; }
QLabel#chip { color: $mut; background: $key; border-radius: 6px; padding: 3px 8px; font-size: 9pt; }
QLabel#statusGood { color: $ok; background: $ok_bg; border-radius: 6px; padding: 3px 8px; font-size: 9pt; }
QLabel#statusWarn { color: $warn; background: $warn_bg; border-radius: 6px; padding: 3px 8px; font-size: 9pt; }
QLabel#statusError { color: $bad; background: $bad_bg; border-radius: 6px; padding: 3px 8px; font-size: 9pt; }
QLabel#body { font-size: 10.5pt; }
QLabel#small { font-size: 9.75pt; }
QLabel#key { background: $key; border-radius: 6px; padding: 4px 8px; font-size: 9pt; font-weight: 500; }
QPushButton { border: 1px solid $key; background: $key; padding: 8px 13px; border-radius: 9px; font-weight: 500; }
QPushButton:hover { background: $sel; border-color: $edge; }
QPushButton:pressed { background: $sel; }
QPushButton:focus { border: 1px solid $acc; }
QPushButton:disabled { color: $off; background: $pane; border-color: $line; }
QPushButton#primary { background: $btn; border: 1px solid $btn; color: $on_btn; }
QPushButton#primary:hover, QPushButton#primary:pressed { background: $btn_hover; border-color: $btn_hover; }
QPushButton#primary:focus { border-color: $ink; }
QPushButton#primary:disabled { background: $key; border-color: $key; color: $off; }
QPushButton#heroButton { background: #FFFFFF; color: #16203F; border: 1px solid #FFFFFF; }
QPushButton#heroButton:hover { background: #E9EEFF; border-color: #E9EEFF; }
QPushButton#heroButton:focus { border-color: #8FB0FF; }
QPushButton#heroGhost { background: rgba(255, 255, 255, 36); color: #FFFFFF; border: 1px solid rgba(255, 255, 255, 70); }
QPushButton#heroGhost:hover { background: rgba(255, 255, 255, 56); }
QPushButton#heroGhost:focus { border-color: #FFFFFF; }
QPushButton#navButton, QPushButton#navActive { border: 1px solid transparent; padding: 6px 10px; border-radius: 8px; text-align: left; }
QPushButton#navButton { font-weight: 400; background: transparent; }
QPushButton#navButton:hover { background: $hover; }
QPushButton#navActive { background: $sel; font-weight: 500; }
QPushButton#navButton:focus { background: $hover; }
QPushButton#danger { color: $bad; }
QPushButton#danger:disabled { color: $off; }
QPushButton#textButton { color: $mut; background: transparent; border: 1px solid transparent; padding: 5px 7px; font-size: 9.75pt; }
QPushButton#textButton:hover { color: $ink; background: $hover; }
QPushButton#sectionName { background: transparent; border: 1px solid transparent; padding: 5px 8px; text-align: left; }
QPushButton#sectionName:hover { background: $hover; }
QPushButton#sectionName:focus { border-color: $acc; }
QPushButton#iconButton { padding: 7px; background: transparent; border: 1px solid transparent; border-radius: 8px; }
QPushButton#iconButton:hover { background: $hover; }
QPushButton#iconButton:focus, QPushButton#textButton:focus { border-color: $acc; }
QPushButton#choice { text-align: left; padding: 0; background: $pane; border: 1px solid $line; border-radius: 12px; }
QPushButton#choice:hover { background: $hover; }
QPushButton#choice:checked { border: 2px solid $acc; }
QPushButton#choice:focus { border-color: $acc; }
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QKeySequenceEdit QLineEdit { background: $field; border: 1px solid $line; border-radius: 9px; padding: 7px 11px; selection-background-color: $mark; selection-color: $ink; }
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus { border: 1px solid $acc; }
QListWidget { background: transparent; border: none; padding: 0; }
QComboBox { padding-right: 28px; }
QComboBox::drop-down { border: none; width: 26px; }
QComboBox::down-arrow { width: 0; height: 0; }
QComboBox QAbstractItemView { background: $pop; color: $ink; border: 1px solid $line; selection-background-color: $sel; selection-color: $ink; }
QScrollArea { border: none; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 4px 1px; }
QScrollBar::handle:vertical { background: $edge; border-radius: 3px; min-height: 40px; }
QScrollBar::handle:vertical:hover { background: $off; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 9px; margin: 1px 4px; }
QScrollBar::handle:horizontal { background: $edge; border-radius: 3px; min-width: 40px; }
QScrollBar::handle:horizontal:hover { background: $off; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }
QCheckBox { spacing: 10px; padding: 4px 0; }
QCheckBox:disabled { color: $off; }
QPushButton#appRow { text-align: left; background: transparent; border: 1px solid transparent; border-radius: 10px; padding: 0; }
QPushButton#appRow:hover, QPushButton#appRow:pressed { background: $hover; }
QPushButton#appRow:focus { border: 1px solid $acc; }
QWidget#miniTile { background: $win; border: 1px solid $line; border-radius: 10px; }
QLabel#miniValue { font-size: 13.5pt; font-weight: 600; }
QListWidget::item { padding: 7px 8px; border-radius: 8px; color: $ink; }
QListWidget::item:hover { background: $hover; }
QListWidget::item:selected { background: $sel; color: $ink; }
QToolTip { background: $pop; color: $ink; border: 1px solid $line; padding: 6px 9px; }
QMenu { background: $pop; border: 1px solid $line; padding: 5px; }
QMenu::item { padding: 7px 26px 7px 11px; border-radius: 6px; }
QMenu::item:selected { background: $sel; }
QMenu::separator { height: 1px; background: $line; margin: 4px 6px; }
QStatusBar { background: $nav; color: $mut; }
QLabel#insightValue { font-size: 18pt; font-weight: 600; letter-spacing: -0.4px; }
QTabBar::tab { color: $mut; background: transparent; border: none; border-bottom: 2px solid transparent; padding: 9px 6px; margin-right: 18px; }
QTabBar::tab:selected { color: $ink; border-bottom: 2px solid $acc; }
QTabBar::tab:focus { background: $hover; }
QFrame#popup { background: $win; border: 1px solid $edge; border-radius: 14px; }
QLineEdit#ask, QLineEdit#ask:focus { background: transparent; border: none; padding: 0; font-size: 15pt; }
QListWidget#commands { background: transparent; border: none; outline: none; }
QFrame#picked { background: transparent; border: 1px solid $line; border-radius: 10px; }
QLabel#lead { font-size: 15pt; font-weight: 500; }
QLabel#point { font-size: 11.25pt; }
QTextEdit#original { background: transparent; border: none; padding: 0; font-size: 11.25pt; color: $mut; }
QLabel#error { color: $bad; font-size: 9.75pt; }
QTextEdit#reading, QTextEdit#reading:focus { background: transparent; border: none; padding: 0; font-size: 11.25pt; }
QTextEdit#tableBox, QTextEdit#tableBox:focus { background: transparent; border: 1px solid $line; border-radius: 8px; padding: 0; }
QTextEdit#codeBox, QTextEdit#codeBox:focus { background: $nav; border: 1px solid $line; border-radius: 8px; padding: 0; }
QProgressBar#waiting { background: $key; border: none; border-radius: 1px; }
QProgressBar#waiting::chunk { background: $acc; border-radius: 1px; }
QProgressBar#usageBar { background: $key; border: none; border-radius: 3px; height: 8px; }
QProgressBar#usageBar::chunk { background: $acc; border-radius: 3px; }
QTableWidget#calendar { background: transparent; border: none; }
''')

# --- switches ------------------------------------------------------------------------
# On/off settings are drawn as switches. The images are plain PNGs (with @2x copies) written
# once per theme, so they also work inside the packaged exe without an SVG image plugin.
_SWITCH = (34, 20)
_SWITCH_STATES = {  # name: (track colour role, switched on)
    "off": ("off", False), "off-disabled": ("line", False), "on": ("btn", True), "on-disabled": ("line", True),
}


def _draw_switch(path, track, on, scale) -> bool:
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    width, height = _SWITCH
    image = QImage(width * scale, height * scale, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.scale(scale, scale)
    painter.setPen(Qt.NoPen)
    painter.setBrush(theme.color(track))
    painter.drawRoundedRect(QRectF(0, 0, width, height), height / 2, height / 2)
    painter.setBrush(QColor("#FFFFFF"))
    painter.drawEllipse(QRectF(width - 18 if on else 2, 2, 16, 16))
    painter.end()
    return image.save(str(path))


def checkbox_rules() -> str:
    """Stylesheet rules that draw check boxes as switches, or '' if the images cannot be written."""
    import tempfile
    from pathlib import Path
    prefix = "switch-dark-" if theme.dark else "switch-light-"
    try:
        folder = Path(tempfile.gettempdir()) / "FlowWriterStudio-ui"
        folder.mkdir(parents=True, exist_ok=True)
        for name, (track, on) in _SWITCH_STATES.items():
            for scale, suffix in ((1, ""), (2, "@2x")):
                if not _draw_switch(folder / f"{prefix}{name}{suffix}.png", track, on, scale):
                    return ""
    except OSError:
        return ""

    def url(name):
        return f'url("{(folder / f"{prefix}{name}.png").as_posix()}")'
    return (
        f"QCheckBox::indicator {{ width: {_SWITCH[0]}px; height: {_SWITCH[1]}px; }}\n"
        f"QCheckBox::indicator:unchecked {{ image: {url('off')}; }}\n"
        f"QCheckBox::indicator:unchecked:disabled {{ image: {url('off-disabled')}; }}\n"
        f"QCheckBox::indicator:checked {{ image: {url('on')}; }}\n"
        f"QCheckBox::indicator:checked:disabled {{ image: {url('on-disabled')}; }}\n"
    )


def stylesheet() -> str:
    from .theme import COLORS
    family = ", ".join(f'"{name}"' for name in theme.families)
    colors = COLORS["dark" if theme.dark else "light"]
    return SHEET.substitute(colors, family=family) + checkbox_rules()


def configure_theme(app) -> None:
    """Style the app before the saved choices are known, for example for a start-up message."""
    theme.apply()
