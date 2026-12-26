"""Render the action wheel and the result card from synthetic data (for docs and visual checks).

Run: python scripts/preview_overlays.py --output-dir docs/screenshots
No hooks, API requests, keychain calls or real application data are used.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cryptography.fernet import Fernet
from PySide6.QtCore import QPoint, QTimer
from PySide6.QtGui import QImage, QLinearGradient, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from flowwriter.overlay import PreviewPopupCard
from flowwriter.radial import RadialMenuWindow
from flowwriter.storage import Store
from flowwriter.styles import configure_theme


def wallpaper(size: int) -> QImage:
    """A made-up desktop behind the glass, so no real screen is ever captured."""
    image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    colours = QLinearGradient(0, 0, size, size)
    for at, colour in ((0, "#123A7A"), (.5, "#4B4FA8"), (1, "#2C8FA6")):
        colours.setColorAt(at, colour)
    painter = QPainter(image)
    painter.fillRect(image.rect(), colours)
    painter.end()
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("docs/screenshots"))
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    configure_theme(app)
    with TemporaryDirectory(prefix="flowwriter-preview-") as temporary:
        store = Store(Path(temporary) / "preview.db", Fernet(Fernet.generate_key()))
        wheel = RadialMenuWindow()
        wheel.set_actions(store.actions())
        behind = wallpaper(wheel.SIZE * 2)
        wheel.show()
        card = PreviewPopupCard()
        card.show_loading(QPoint(100, 100), "Rephrase")
        card.show_result("Thanks for sharing your thoughts. I have updated the proposal and would love to hear what you think.",
                         "thanks for share your thoughts. I updated the proposal and would love to hear what you think.", 900)
        card.show()

        def capture():
            wheel.set_backdrop(behind)      # here, because the wheel drops its glass if the cursor is far away
            wheel.is_back_face = False      # a stray scroll event can flip it; always show the front
            for name, widget, ground in (("wheel", wheel, behind), ("result-card", card, wallpaper(card.width() * 2))):
                target = args.output_dir / f"{name}.png"
                shot = QPixmap.fromImage(ground).copy(0, 0, widget.width() * 2, widget.height() * 2)
                shot.setDevicePixelRatio(2)
                widget.render(shot, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
                if not shot.save(str(target)):
                    raise RuntimeError(f"Could not save {target}")
                print("Saved", target)
            app.quit()

        QTimer.singleShot(500, capture)
        app.exec()
        wheel.hide()
        card.hide()
        store.close()


if __name__ == "__main__":
    main()
