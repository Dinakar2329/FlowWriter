"""Colours, fonts and icon style chosen in Personalization, applied to the whole app at once.

Widgets ask for a colour by role when they paint, so a change shows straight away.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

COLORS = {
    "dark": {
        "win": "#1C1D21", "nav": "#17181B", "pane": "#232428", "line": "#313237", "pop": "#26272C",
        "ink": "#F3F4F6", "mut": "#A3A7B0", "hover": "#292A2F", "sel": "#33343A", "key": "#313238",
        "field": "#27282D", "edge": "#3D3F46", "off": "#656A75", "acc": "#7096F5", "btn": "#3F66E2",
        "btn_hover": "#4D73EA", "on_btn": "#FFFFFF", "mark": "#33457A",
        "ok": "#58CF9D", "ok_bg": "#1E3A30", "warn": "#F0B561", "warn_bg": "#3D3220", "bad": "#FF8F86", "bad_bg": "#432725",
        "heat0": "#2C2D32", "heat1": "#2A3A6B", "heat2": "#36509F", "heat3": "#4A70DE", "heat4": "#8DABFA",
    },
    "light": {
        "win": "#FBFBFD", "nav": "#F2F3F6", "pane": "#F5F6F9", "line": "#E2E4E9", "pop": "#FFFFFF",
        "ink": "#17191E", "mut": "#5D626D", "hover": "#ECEEF2", "sel": "#E3E5EA", "key": "#E9EBF0",
        "field": "#FFFFFF", "edge": "#CDD1D9", "off": "#878C98", "acc": "#3B63D8", "btn": "#3B63D8",
        "btn_hover": "#3157C9", "on_btn": "#FFFFFF", "mark": "#CFDBFB",
        "ok": "#1C7550", "ok_bg": "#E1F3EA", "warn": "#875208", "warn_bg": "#FCEFD9", "bad": "#B3261E", "bad_bg": "#FBE7E5",
        "heat0": "#E9EBF0", "heat1": "#CBD8FA", "heat2": "#96AFF2", "heat3": "#5F83E6", "heat4": "#2E51BC",
    },
}
MODES = ("system", "light", "dark")
FONTS = {  # key: (name shown, font families tried in order)
    "inter": ("Inter", ["Inter", "Segoe UI", "Arial"]),
    "geist": ("Geist", ["Geist", "Segoe UI", "Arial"]),
    "segoe": ("Segoe UI", ["Segoe UI Variable Text", "Segoe UI", "Inter", "Arial"]),
}
ICON_STYLES = ("colour", "quiet")
DEFAULTS = {"mode": "system", "font": "inter", "icons": "colour"}
ALLOWED = {"mode": MODES, "font": tuple(FONTS), "icons": ICON_STYLES}
FONT_FOLDER = Path(__file__).resolve().parent / "assets" / "fonts"


class Theme(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.choice = dict(DEFAULTS)
        self._fonts_loaded = False
        self._watching = False
        self._applying = False
        self._applied = None      # what the app was last styled with

    # -- reading -----------------------------------------------------------------------
    @property
    def dark(self) -> bool:
        mode = self.choice["mode"]
        if mode == "system":
            return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        return mode == "dark"

    def hex(self, role: str) -> str:
        """The colour for a role such as 'ink'. A literal '#RRGGBB' is returned as it is."""
        return role if role.startswith("#") else COLORS["dark" if self.dark else "light"][role]

    def color(self, role: str) -> QColor:
        return QColor(self.hex(role))

    @property
    def families(self) -> list[str]:
        return FONTS[self.choice["font"]][1]

    def font(self, pixels: float, weight: int = 400) -> QFont:
        """A font for hand-painted text, sized like the stylesheet (96 dots per inch)."""
        font = QFont(self.families)
        font.setPointSizeF(pixels * 0.75)
        font.setWeight(QFont.Weight(weight))
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        return font

    def palette(self) -> QPalette:
        palette = QPalette()
        for role, name in (
            (QPalette.Window, "win"), (QPalette.WindowText, "ink"), (QPalette.Base, "field"),
            (QPalette.AlternateBase, "pane"), (QPalette.Text, "ink"), (QPalette.Button, "key"),
            (QPalette.ButtonText, "ink"), (QPalette.Highlight, "mark"), (QPalette.HighlightedText, "ink"),
            (QPalette.PlaceholderText, "mut"), (QPalette.Link, "acc"), (QPalette.ToolTipBase, "pop"),
            (QPalette.ToolTipText, "ink"), (QPalette.Accent, "acc"),
        ):
            palette.setColor(role, self.color(name))
        for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
            palette.setColor(QPalette.Disabled, role, self.color("off"))
        return palette

    # -- changing ----------------------------------------------------------------------
    def load(self, store) -> None:
        for key, allowed in ALLOWED.items():
            value = store.get_pref("ui_" + key, DEFAULTS[key])
            self.choice[key] = value if value in allowed else DEFAULTS[key]
        self.apply()

    def set(self, store, key: str, value: str) -> None:
        if value not in ALLOWED[key]:
            raise ValueError(f"Unknown {key}: {value}")
        store.set_pref("ui_" + key, value)
        self.choice[key] = value
        self.apply()

    def apply(self) -> None:
        app = QApplication.instance()
        if app is None or self._applying:
            return
        self._applying = True
        try:
            if not self._fonts_loaded:
                self._fonts_loaded = True
                for path in sorted(FONT_FOLDER.glob("*.ttf")):
                    QFontDatabase.addApplicationFont(str(path))
            hints, mode = app.styleHints(), self.choice["mode"]
            if not self._watching:
                self._watching = True
                hints.colorSchemeChanged.connect(self._system_changed)
            if mode == "system":
                hints.unsetColorScheme()
            else:
                hints.setColorScheme(Qt.ColorScheme.Dark if mode == "dark" else Qt.ColorScheme.Light)
            wanted = (dict(self.choice), self.dark)
            if wanted == self._applied and app.styleSheet():
                return        # restyling every widget is slow, so do it only for a real change
            self._applied = wanted
            from .styles import stylesheet
            app.setFont(self.font(14))
            app.setPalette(self.palette())
            app.setStyleSheet(stylesheet())
        finally:
            self._applying = False
        self.changed.emit()

    def _system_changed(self, _scheme) -> None:
        if self.choice["mode"] == "system":
            self.apply()


theme = Theme()
