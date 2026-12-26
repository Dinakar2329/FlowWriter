"""Hand a repeated launch to the instance that owns the data directory."""
from __future__ import annotations
from pathlib import Path
import time
from typing import Callable

from PySide6.QtCore import QFileSystemWatcher, QLockFile, QTimer

from .windows import allow_foreground_activation


class AppInstance:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.activation = directory / ".show-dashboard"
        self.lock = QLockFile(str(directory / "flowwriter.lock"))
        self.lock.setStaleLockTime(0)
        self.watcher = QFileSystemWatcher()
        self.timer = QTimer()

    def acquire(self) -> bool:
        """Return True if this launch owns the lock, or False after forwarding it."""
        if self.lock.tryLock(0):
            return True
        if self.lock.error() != QLockFile.LockError.LockFailedError:
            raise RuntimeError("Could not lock the FlowWriter data directory.")
        pid, _, _ = self.lock.getLockInfo()
        if pid > 0:
            allow_foreground_activation(pid)
        try:
            self.activation.mkdir(exist_ok=True)
        except OSError as exc:
            raise RuntimeError("FlowWriter Studio is already running. Open it from the system tray.") from exc
        deadline = time.monotonic() + 6
        while self.activation.is_dir():
            # If the existing instance quit before acknowledging, let this launch take over.
            if self.lock.tryLock(0):
                if self.activation.is_dir():
                    return True
                self.lock.unlock()
                return False
            if time.monotonic() >= deadline:
                raise RuntimeError("FlowWriter Studio is already running. Open it from the system tray.")
            time.sleep(0.05)
        return False

    def listen(self, activate: Callable[[], None]) -> None:
        def reopen():
            if not self.activation.is_dir():
                return
            self.activation.rmdir()     # answer first: opening the window can take longer than the other launch waits
            activate()

        self.watcher.directoryChanged.connect(reopen)
        # macOS does not always report a change in the folder, so look for it as well.
        self.timer.timeout.connect(reopen)
        self.timer.start(500)
        if not self.watcher.addPath(str(self.directory)):
            raise RuntimeError("Could not start the FlowWriter launch listener.")
        # A launch can arrive before the watcher has been installed.
        reopen()

    def close(self) -> None:
        self.timer.stop()
        if self.watcher.directories():
            self.watcher.removePath(str(self.directory))
        self.lock.unlock()
