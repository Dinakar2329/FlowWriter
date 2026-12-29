"""Packaging arguments and Windows theme contracts; no real target is changed."""
import ctypes
import os
from pathlib import Path
import subprocess
import sys
from textwrap import dedent
import time


def test_native_titlebar_follows_the_theme(monkeypatch):
    from flowwriter import windows
    from types import SimpleNamespace
    calls = []
    def attribute(hwnd, key, pointer, size):
        value = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint32)).contents.value
        calls.append((hwnd, key, value))
        return 0
    monkeypatch.setattr(windows.sys, "platform", "win32")
    monkeypatch.setattr(windows.ctypes, "WinDLL", lambda name: SimpleNamespace(DwmSetWindowAttribute=attribute), raising=False)
    assert windows.apply_titlebar(123456789012, True, "#17181B", "#A3A7B0", "#313237")
    assert calls == [(123456789012, 20, 1), (123456789012, 35, 0x1B1817),
                     (123456789012, 36, 0xB0A7A3), (123456789012, 34, 0x373231)]


def test_unsupported_titlebar_api_is_optional(monkeypatch):
    from flowwriter import windows
    monkeypatch.setattr(windows.sys, "platform", "linux")
    assert not windows.apply_titlebar(1, False, "#FFFFFF", "#000000", "#FFFFFF")


def test_build_includes_windowed_executable_and_badge():
    from scripts.build_release import build_arguments, ROOT
    icon_path = ROOT / "build" / "flowwriter.ico"
    args = build_arguments(icon_path)
    assert "--windowed" in args
    assert "--onedir" in args
    assert args[args.index("--icon") + 1] == str(icon_path)
    assert args[-1] == str(ROOT / "run.py")
    source, target = args[args.index("--add-data") + 1].rsplit(os.pathsep, 1)
    assert target == "flowwriter/assets" and (Path(source) / "fonts" / "Inter.ttf").is_file()


def test_a_second_launch_is_noticed_even_if_the_system_does_not_report_it(tmp_path):
    from PySide6.QtCore import QCoreApplication
    from flowwriter.instance import AppInstance
    app = QCoreApplication.instance() or QCoreApplication([])
    first, seen = AppInstance(tmp_path), []
    assert first.acquire()
    first.listen(lambda: seen.append(1))
    first.watcher.removePath(str(tmp_path))         # as on macOS, where the report can be missing
    first.activation.mkdir()
    end = time.monotonic() + 5
    while not seen and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    assert seen == [1] and not first.activation.exists()
    first.close()


def where_it_waits(process, log: Path) -> str:
    """Stop a process that hangs and say where it was, newest call first."""
    import re
    import signal
    if process.poll() is None and sys.platform != "win32":
        process.send_signal(signal.SIGABRT)         # with PYTHONFAULTHANDLER it writes its stack first
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
    text = log.read_text(errors="replace")
    stack = text.rpartition("Current thread")[2]
    calls = re.findall(r'File "[^"]*?([^/\\"]+)", line (\d+) in (\S+)', stack)
    return " < ".join(f"{name}:{line} {call}" for name, line, call in calls[:5]) or f"exit {process.poll()}, {text[-150:]!r}"


def test_second_launch_reopens_the_existing_dashboard(tmp_path):
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "FLOWWRITER_DATA_DIR": str(tmp_path),
           "FLOWWRITER_HISTORY_KEY": "", "PYTHONFAULTHANDLER": "1"}
    logs = [tmp_path.parent / f"{tmp_path.name}-{name}.log" for name in ("first", "second")]     # a full pipe would stop a process
    script = dedent("""
        from PySide6.QtCore import QTimer
        from flowwriter import controller, vault
        from flowwriter.__main__ import main
        from flowwriter.domain import data_directory

        class NoKeys:
            def get_password(self, *args):
                return None

        class TestController(controller.Controller):
            def __init__(self, *args):
                super().__init__(*args, selection=None, start_hooks=False)
                self.dashboard.navigate(2)
                self.dashboard.scratch_input.setPlainText("unsaved draft")
                self.dashboard.close()
                assert not self.dashboard.isVisible()
                (data_directory() / "hidden").touch()

            def _on_macos_activate(self, state):
                pass            # macOS activates the app by itself, which would look like the second launch

            def open_dashboard(self, page=None):
                super().open_dashboard(page)
                assert self.dashboard.isVisible() and self.dashboard.pages.currentIndex() == 2
                (data_directory() / "reopened").write_text(self.dashboard.scratch_input.toPlainText())
                QTimer.singleShot(100, self.quit)

        vault_type = vault.SecretVault
        vault.SecretVault = lambda: vault_type(NoKeys())
        controller.Controller = TestController
        raise SystemExit(main())
    """)
    with logs[0].open("w") as one, logs[1].open("w") as two, \
            subprocess.Popen([sys.executable, "-c", script], cwd=root, env=env, stdout=one, stderr=one) as first:
        try:
            deadline = time.monotonic() + 30
            while not (tmp_path / "hidden").exists() and first.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            assert first.poll() is None, logs[0].read_text()
            assert (tmp_path / "hidden").exists()
            with subprocess.Popen([sys.executable, "-m", "flowwriter"], cwd=root, env=env, stdout=two, stderr=two) as second:
                try:
                    code = second.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    asked = (tmp_path / ".show-dashboard").exists()
                    code = f"hangs; asked={asked}; second: {where_it_waits(second, logs[1])}; first: {where_it_waits(first, logs[0])}"
                finally:
                    if second.poll() is None:
                        second.kill()
            assert code == 0, code if isinstance(code, str) else logs[1].read_text()
            assert first.wait(timeout=30) == 0, logs[0].read_text()
            assert (tmp_path / "reopened").read_text() == "unsaved draft"
        finally:
            if first.poll() is None:
                first.kill()
