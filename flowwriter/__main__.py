"""Run FlowWriter Studio with: python -m flowwriter"""
from __future__ import annotations
import sys
import os
from pathlib import Path


def smoke_test(app):
    """Exercise bundled UI imports using disposable data, without OS hooks or keys."""
    from tempfile import TemporaryDirectory
    from cryptography.fernet import Fernet
    from PySide6.QtCore import QEvent, QPoint
    from .command import CommandWindow
    from .dashboard import MainWindow
    from .overlay import PreviewPopupCard
    from .radial import RadialMenuWindow
    from .storage import Store

    class NoSecrets:
        def get(self, _name):
            return ""

    with TemporaryDirectory(prefix="flowwriter-smoke-") as temporary:
        store = Store(Path(temporary) / "smoke.db", Fernet(Fernet.generate_key()))
        window = MainWindow(store, NoSecrets())
        wheel, card, command = RadialMenuWindow(), PreviewPopupCard(), CommandWindow()
        try:
            window.show()
            for index in range(len(window.page_names)):
                window.navigate(index)
                app.processEvents()
                if window.grab().isNull():
                    return 1
            wheel.set_actions(store.actions())
            command.set_context(None, store.actions())
            command.show_list()
            for view in (card, command):
                view.show_loading(QPoint(), "Summarize")
                view.show_result("In short: It works.\n\nNeeded:\n- Nothing more.", "It works.", 100)
            app.processEvents()
            return int(any(widget.grab().isNull() for widget in (wheel, card, command)))
        finally:
            for widget in (window, wheel, card, command):
                widget.hide()
                widget.deleteLater()
            app.sendPostedEvents(None, QEvent.DeferredDelete)
            store.close()


def main():
    if "--smoke-test" in sys.argv:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from .dialogs import MessageBox
    from .styles import configure_theme
    from .domain import data_directory
    from .instance import AppInstance
    from .windows import configure_process
    from .icons import app_icon

    configure_process()
    app = QApplication(sys.argv)
    app.setApplicationName("FlowWriter Studio")
    app.setOrganizationName("FlowWriter")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())
    configure_theme(app)
    if "--smoke-test" in sys.argv:
        return smoke_test(app)
    base = data_directory()
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    instance = AppInstance(base)
    try:
        if not instance.acquire():
            return 0
    except RuntimeError as exc:
        MessageBox.information(None, "FlowWriter Studio", str(exc))
        return 0

    from .storage import Store
    from .vault import SecretVault
    from .controller import Controller

    controller = None
    try:
        vault = SecretVault()
        cipher = vault.history_cipher(base / "flowwriter.db")
        store = Store(base / "flowwriter.db", cipher)
        controller = Controller(app, store, vault)
        try:
            instance.listen(controller.open_dashboard)
        except RuntimeError as exc:
            MessageBox.warning(None, "FlowWriter Studio", str(exc))
        return app.exec()
    finally:
        if controller is not None:
            controller.shutdown()
        instance.close()


if __name__ == "__main__":
    sys.exit(main())
