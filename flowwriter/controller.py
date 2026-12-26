"""Coordinates the wheel, command window, result card, model workers, dashboard and history."""
from __future__ import annotations
import sys
import threading
import time

from PySide6.QtCore import QObject, Signal, QPoint, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
from PySide6.QtGui import QAction
from . import reply, shortcuts
from .domain import SelectionContext, Provider, DEFAULT_EXCLUDED_TITLES, REPHRASE_PROMPT, REPLY_ACTION, REPLY_NOTE, SUMMARIZE_PROMPT
from .provider import ChatClient, ProviderError, RequestCancelled, MAX_INPUT_CHARS
from .selection import ClipboardError, SelectionBridge
from .radial import RadialMenuWindow
from .overlay import PreviewPopupCard
from .command import CommandWindow, tidy_summary
from .dashboard import MainWindow
from .icons import app_icon
from .vault import api_key_for
from .chat import Message

_AUTO = object()
KEEP_ALIVE_INTERVAL_MS = 120_000
COMMAND_COPY_WAIT = 0.5   # seconds to look for selected text; the window opens without it after that
SLOW_REPLY_MS = 6_000   # a loaded model starts within about a second


class WorkerEvents(QObject):
    progress = Signal(int, str)
    thinking = Signal(int)
    succeeded = Signal(int, str, int, bool)     # request, result, milliseconds, may be incomplete
    failed = Signal(int, str, str)
    tested = Signal(str, bool)
    keep_alive_finished = Signal(str, str)


class Controller(QObject):
    show_wheel = Signal()
    show_command = Signal()
    escape_pressed = Signal()

    def __init__(self, app: QApplication, store, vault, *, client=None, selection=_AUTO, start_hooks=True):
        super().__init__()
        self.app, self.store, self.vault = app, store, vault
        self.client = client or ChatClient()
        self.dashboard = MainWindow(store, vault, self.client)
        self.radial = RadialMenuWindow()
        self.radial.set_actions(store.actions())
        self.card = PreviewPopupCard()
        self.command = CommandWindow()
        self.view = self.card            # where the current request is shown; both offer the same calls
        self.context: SelectionContext | None = None
        self.last_anchor = QPoint(400, 300)
        self.pending_action: tuple[str, str] | None = None
        self.pending_mode = "selection"
        self.pending_text = ""
        self.pending_start = 0.0
        self.pending_profile: Provider | None = None
        self.pending_source_name = ""
        self.inflight = False
        self.pending_history_id: int | None = None
        self.pending_output = ""
        self.pending_cut = False
        self.incoming = reply.read("")   # the message a reply is being written to
        self.reply_note = ""             # what the user wants to answer
        self.request_id = 0
        self.cancel_event = threading.Event()
        self.threads: list[threading.Thread] = []
        self._closed = False
        self._keep_alive_jobs: dict[str, threading.Event] = {}
        self._slow_timer = QTimer(self)
        self._slow_timer.setSingleShot(True)
        self._slow_timer.setInterval(SLOW_REPLY_MS)
        self._slow_timer.timeout.connect(self._on_slow_reply)
        self._keep_alive_timer = QTimer(self)
        self._keep_alive_timer.setInterval(KEEP_ALIVE_INTERVAL_MS)
        self._keep_alive_timer.timeout.connect(self._keep_alive_tick)
        self.selection_error = ""
        self.shortcuts = shortcuts.load(store)
        self._held: set[str] = set()
        self._drag_start = None
        self._listen_keys = None
        self._listen_mouse = None
        self._hotkeys = None
        self.hotkey_error = ""
        if selection is _AUTO:
            try:
                self.selection = SelectionBridge(app)
            except Exception as exc:
                self.selection = None
                self.selection_error = f"Global selection integration unavailable: {type(exc).__name__}"
        else:
            self.selection = selection
        self.worker_events = WorkerEvents()
        self.worker_events.progress.connect(self._on_progress)
        self.worker_events.thinking.connect(self._on_thinking)
        self.worker_events.succeeded.connect(self._on_success)
        self.worker_events.failed.connect(self._on_failure)
        self.worker_events.tested.connect(self.dashboard.test_finished)
        self.worker_events.keep_alive_finished.connect(self._on_keep_alive_finished)
        self.show_wheel.connect(self._on_selection_trigger)
        self.show_command.connect(self._on_command_trigger)
        self.escape_pressed.connect(self.radial.hide)
        self.radial.action_selected.connect(self._run_from_selection)
        self.radial.custom_prompt_requested.connect(self._open_custom)
        self.card.custom_submitted.connect(lambda prompt: self._run_from_selection("Custom", prompt))
        self.card.reply_submitted.connect(self._write_reply)
        self.card.note_requested.connect(self._change_reply)
        self.card.full_view_requested.connect(self._open_full_view)
        self.command.action_chosen.connect(lambda label, prompt: self._run_from_selection(label, prompt, self.command))
        self.command.page_requested.connect(self.open_dashboard)
        self.command.chat_requested.connect(self._chat_about_selection)
        self.command.reply_requested.connect(self._open_reply)
        for view in (self.card, self.command):
            view.approved.connect(self._attempt_replace)
            view.copied.connect(self._copy_result)
            view.cancelled.connect(self._reject)
            view.retry_requested.connect(self._retry)
            view.continue_requested.connect(self._continue_in_chat)
        self.dashboard.scratchpad_requested.connect(self._run_from_scratchpad)
        self.dashboard.action_changed.connect(lambda: self.radial.set_actions(self.store.actions()))
        self.dashboard.scratch_copied.connect(self._scratch_copied)
        self.dashboard.provider_test_requested.connect(self._test_provider)
        self.dashboard.provider_changed.connect(self._sync_keep_alive)
        self.dashboard.shortcuts_changed.connect(self.apply_shortcuts)
        self.tray = self._make_tray()
        if start_hooks:
            self._start_hooks()
        # Also runs when Windows is shutting down or signing out.
        app.aboutToQuit.connect(self.shutdown)
        if sys.platform == "darwin":
            app.applicationStateChanged.connect(self._on_macos_activate)
        self.dashboard.show()
        if self.selection_error:
            self.dashboard.statusBar().showMessage(self.selection_error)
        if self.hotkey_error:   # e.g. another app already uses the saved shortcut
            self.dashboard.show_shortcut_status(self.hotkey_error, False)
            self.dashboard.navigate(7)
        self._sync_keep_alive()

    def _make_tray(self):
        tray = QSystemTrayIcon(app_icon(), self.app)
        menu = QMenu()
        show = QAction("Open FlowWriter Studio", menu)
        show.triggered.connect(lambda: self.open_dashboard())
        menu.addAction(show)
        chat = QAction("New chat", menu)
        chat.triggered.connect(lambda: self._open_chat())
        menu.addAction(chat)
        new = QAction("Open Scratchpad", menu)
        new.triggered.connect(lambda: self.open_dashboard(2))
        menu.addAction(new)
        private = QAction("Toggle private mode", menu)
        private.triggered.connect(self.dashboard.toggle_private)
        menu.addAction(private)
        menu.addSeparator()
        quit_action = QAction("Quit FlowWriter Studio", menu)
        quit_action.triggered.connect(self.quit)
        menu.addAction(quit_action)
        tray.setContextMenu(menu)
        tray.activated.connect(lambda reason: self.open_dashboard() if reason == QSystemTrayIcon.DoubleClick else None)
        tray.setToolTip("FlowWriter Studio")
        tray.show()
        self._tray_menu = menu
        return tray

    def open_dashboard(self, page: int | None = None):
        if self._closed:
            return
        if page is not None:
            self.dashboard.navigate(page)
        self.dashboard.setWindowState(self.dashboard.windowState() & ~Qt.WindowState.WindowMinimized)
        self.dashboard.show()
        self.dashboard.raise_()
        self.dashboard.activateWindow()

    def _on_macos_activate(self, state):
        if state == Qt.ApplicationState.ApplicationActive and (
            not self.dashboard.isVisible() or self.dashboard.isMinimized()
        ):
            self.open_dashboard()

    # -- global input ------------------------------------------------------------------
    def _start_hooks(self):
        if self.selection is None:
            return
        try:
            from pynput import keyboard, mouse

            def on_press(key):
                name = shortcuts.modifier_name(getattr(key, "name", ""))
                if name:
                    self._held.add(name)
                if key == keyboard.Key.esc:
                    self.escape_pressed.emit()

            def on_release(key):
                name = shortcuts.modifier_name(getattr(key, "name", ""))
                if name:
                    self._held.discard(name)

            def on_click(x, y, btn, pressed):
                if btn != mouse.Button.left:
                    return
                if pressed:
                    self._drag_start = (x, y)
                elif self._drag_start:
                    start = self._drag_start
                    self._drag_start = None
                    moved = (start[0]-x)**2 + (start[1]-y)**2 >= 20**2
                    if moved and shortcuts.drag_matches(self.shortcuts.drag, self._held):
                        self.show_wheel.emit()

            self._listen_keys = keyboard.Listener(on_press=on_press, on_release=on_release)
            self._listen_mouse = mouse.Listener(on_click=on_click)
            self._listen_keys.start()
            self._listen_mouse.start()
            self.hotkey_error = self._start_hotkey()
        except Exception as exc:
            self.selection_error = f"Global input hooks could not start: {type(exc).__name__}"

    def _start_hotkey(self) -> str:
        """(Re)register the global key. Returns an error message, or '' when fine."""
        if self._hotkeys is not None:
            try:
                self._hotkeys.stop()
            except Exception:
                pass
            self._hotkeys = None
        if not self.shortcuts.hotkey or self.selection is None:
            return ""
        hook = self._make_hotkey(self.shortcuts.hotkey, lambda: self.show_command.emit())
        error = hook.start()
        if error:
            return error
        self._hotkeys = hook
        return ""

    @staticmethod
    def _make_hotkey(text: str, callback):
        """The global-key listener for this system. Tests replace this one method."""
        if sys.platform == "win32":
            # Register with Windows: it tells us when another app already owns the combination,
            # and while we hold it no other app is triggered by it.
            from .winhotkey import WindowsHotkey
            return WindowsHotkey(text, callback)
        return PynputHotkey(text, callback)

    def apply_shortcuts(self):
        """Take new shortcut settings from the saved preferences and use them at once."""
        self.shortcuts = shortcuts.load(self.store)
        self._held.clear()
        error = self._start_hotkey()
        self.dashboard.show_shortcut_status(error or self.shortcuts.describe(), not error)

    def _may_read_selection(self) -> bool:
        """False where copying the selection is unwanted: our own windows, terminals and excluded apps."""
        if self.selection is None or any(w.isActiveWindow() for w in (self.dashboard, self.card, self.command)):
            return False
        if self.shortcuts.skip_special_windows and self.selection.native.is_special_window():
            return False
        raw = self.store.get_pref("excluded_titles", DEFAULT_EXCLUDED_TITLES)
        excluded = [phrase.strip().casefold() for phrase in raw.split(",") if phrase.strip()]
        source_title = self.selection.native.source_name().casefold()
        return not any(phrase in source_title for phrase in excluded)

    def _on_selection_trigger(self):
        if self._closed or not self._may_read_selection():
            return
        try:
            ctx = self.selection.capture()
        except Exception:
            return
        if ctx is None:
            return
        self.cancel_current()
        self.card.hide()
        self.command.hide()
        self.context = ctx
        self.last_anchor = QCursor.pos()
        self.radial.set_actions(self.store.actions())
        self.radial.pop_at_cursor()

    def _on_command_trigger(self):
        """The global key. The window opens with the selected text if there is any, and without it otherwise."""
        if self._closed:
            return
        if self.command.isVisible():
            if self.command.isActiveWindow():
                self.command.dismiss()          # pressing the key again closes it
            else:
                self.command.raise_()
                self.command.activateWindow()
            return
        ctx, note = None, ""
        if self._may_read_selection():
            try:
                ctx = self.selection.capture(COMMAND_COPY_WAIT)
            except Exception as exc:
                note = str(exc) if isinstance(exc, ClipboardError) else "The selected text could not be read. Try again."
        elif self.selection is not None and not self.dashboard.isActiveWindow():
            note = "FlowWriter does not read text in this app. You can change that in Shortcuts and Privacy."
        self.cancel_current()
        self.radial.hide()
        self.card.hide()
        self.context = ctx
        self.last_anchor = QCursor.pos()
        self.command.set_context(ctx, self.store.actions(), self.store.active_profile().model, note)
        self.command.show_list()

    def _open_full_view(self):
        text = self.card.result_text()
        self.card.hide()
        self.view = self.command
        self.command.set_context(self.context, self.store.actions(), self.store.active_profile().model)
        self.command.show_finished((self.pending_action or ("Custom", ""))[0], text, self.pending_text, self.pending_cut,
                                   self._is_reply)

    def _open_chat(self, messages=None, text="", style=None):
        if not self._closed:
            self.dashboard.open_chat(messages, text, style)
            self.open_dashboard()

    def _selected(self) -> list[Message]:
        return [Message("source", self.context.text, self.context.app_name or "")] if self.context else []

    def _chat_about_selection(self, text: str):
        """From the command window: a new chat about the selected text, with the typed question if there is one."""
        self._open_chat(self._selected(), text)

    def _continue_in_chat(self, result: str):
        """Take a finished result into a chat, so it can be changed by asking."""
        label, instruction = self.pending_action or ("Custom", "")
        asked = " ".join(instruction.split()) if label == "Custom" else f"{label} this."
        if self._is_reply:
            asked = " ".join(f"Help me reply. {self.reply_note}".split())
        messages = [*self._selected(), Message("user", asked), Message("assistant", result)]
        self.cancel_current()
        self.view.hide()
        self._open_chat(messages, style="email" if self._is_reply else None)

    def _forget_result(self):
        """A new question to the user begins. Closing it must not change the record of the result before it."""
        self.cancel_current()
        self.pending_history_id, self.pending_output, self.pending_action = None, "", None
        self.view = self.card

    # -- replies -----------------------------------------------------------------------
    @property
    def _is_reply(self) -> bool:
        return bool(self.pending_action) and self.pending_mode == "selection" and self.pending_action[1] == REPLY_ACTION[1]

    def _open_reply(self, note: str = ""):
        """Show what the selected message asks, and ask what to answer."""
        if self.context is None:
            return
        self._forget_result()
        self.command.hide()
        self.incoming = reply.read(self.context.text)
        self.card.show_reply(self.last_anchor, self.incoming.sender, self.incoming.asks, note)

    def _write_reply(self, note: str):
        if self.context is not None:
            self.reply_note = note
            self._start_request(*REPLY_ACTION, self.context.text, "selection")

    def _change_reply(self):
        self.store.update_history(self.pending_history_id, "rejected", self.card.result_text())
        self._open_reply(self.reply_note)
        self.dashboard.refresh()

    def _open_custom(self):
        if self.context:
            self._forget_result()
            self.card.show_custom_prompt_mode(self.last_anchor)

    def _run_from_selection(self, label: str, instruction: str, view=None):
        if self.context is None:
            return
        if instruction == REPLY_ACTION[1]:      # an instruction of the user's own runs like any other action
            self._open_reply()
            return
        if view is None:        # from the wheel: a summary needs the room of the larger window
            view = self.command if label.strip().casefold() == "summarize" else self.card
            self.command.set_context(self.context, self.store.actions(), self.store.active_profile().model)
        self.view = view
        (self.card if view is self.command else self.command).hide()
        self._start_request(label, instruction, self.context.text, "selection")

    def _run_from_scratchpad(self, text: str, label: str, instruction: str):
        self.context = None
        self.last_anchor = QCursor.pos()
        self._start_request(label, instruction, text, "scratchpad")

    # -- requests ----------------------------------------------------------------------
    def _start_request(self, label: str, instruction: str, text: str, mode: str, vary: bool = False):
        self.cancel_current()
        self.pending_mode = mode
        self.pending_action = (label, instruction)
        self.pending_text = text
        self.pending_output = ""
        self.pending_cut = False
        self.pending_history_id = None
        self.pending_start = time.monotonic()
        self.pending_source_name = self.context.app_name if mode == "selection" and self.context else "Scratchpad"
        self.inflight = True
        self.request_id += 1
        rid = self.request_id
        cancel = self.cancel_event
        profile = self.store.active_profile()
        self.pending_profile = profile
        started = self.pending_start
        key = api_key_for(profile, self.vault)
        if mode == "selection":
            self.view.show_loading(self.last_anchor, label)
        else:
            self.dashboard.scratch_state.setText("Connecting...")
            self.dashboard.scratch_result.clear()
        self._slow_timer.start()

        events = self.worker_events
        gate = {"text": 0.0, "think": 0.0}

        def on_delta(chunk):
            # Keep the screen smooth: at most about 25 updates a second. The final
            # text always arrives through `succeeded`.
            now = time.monotonic()
            if now - gate["text"] >= 0.04:
                gate["text"] = now
                events.progress.emit(rid, chunk)

        def on_thinking():
            now = time.monotonic()
            if now - gate["think"] >= 0.3:
                gate["think"] = now
                events.thinking.emit(rid)

        incoming, note = (self.incoming, self.reply_note) if self._is_reply else (None, "")

        def write_reply(options):
            return reply.draft(
                incoming, note, on_body=on_delta,
                correct=lambda words: self.client.generate(profile, key, REPHRASE_PROMPT, words, **options),
                ask_model=lambda messages: self.client.chat(profile, key, messages, cancel=cancel, on_thinking=on_thinking))

        def work():
            cut = threading.Event()
            options = {"cancel": cancel, "on_thinking": on_thinking, "on_cut": cut.set, **({"vary": True} if vary else {})}
            try:
                output = write_reply(options) if incoming else self.client.generate(
                    profile, key, instruction, text, on_delta=on_delta, **options)
                events.succeeded.emit(rid, output, int((time.monotonic()-started)*1000), cut.is_set())
            except RequestCancelled:
                pass
            except ProviderError as exc:
                events.failed.emit(rid, str(exc), exc.code)
            except Exception:
                events.failed.emit(rid, "An unexpected model request error occurred.", "unexpected")

        t = threading.Thread(target=work, name=f"flowwriter-request-{rid}", daemon=True)
        self.threads = [w for w in self.threads if w.is_alive()] + [t]
        t.start()

    def _live(self, rid) -> bool:
        return rid == self.request_id and not self.cancel_event.is_set() and self.inflight

    def _on_slow_reply(self):
        """Nothing has arrived yet. The API does not say why, so do not claim to know."""
        if not self.inflight:
            return
        if self.pending_mode == "selection":
            self.view.show_slow()
        else:
            self.dashboard.scratch_slow()

    def _on_thinking(self, rid):
        if not self._live(rid):
            return
        self._slow_timer.stop()
        if self.pending_mode == "selection":
            self.view.show_thinking()
        else:
            self.dashboard.scratch_thinking()

    def _on_progress(self, rid, chunk):
        if not self._live(rid):
            return
        self._slow_timer.stop()
        self.pending_output = chunk
        if self.pending_mode == "selection":
            self.view.show_stream(chunk)
        else:
            self.dashboard.scratch_progress(chunk)

    def _on_success(self, rid: int, output: str, latency_ms: int, cut: bool = False):
        if rid != self.request_id or self.cancel_event.is_set():
            return
        self.inflight = False
        self._slow_timer.stop()
        profile = self.pending_profile or self.store.active_profile()
        action, instruction = self.pending_action or ("Custom", "")
        if instruction.strip() == SUMMARIZE_PROMPT:
            output = tidy_summary(output)
        self.pending_output, self.pending_cut = output, cut
        self.pending_history_id = self.store.log_action(
            action, source_app=(self.context.app_name if self.pending_mode == "selection" and self.context else "Scratchpad"),
            provider_name=profile.name, model=profile.model, instruction=self._instruction_to_log(),
            input_text=self.pending_text, output_text=output, status="generated",
            latency_ms=latency_ms,
        )
        if self.pending_mode == "selection":
            self.view.show_result(output, self.pending_text, latency_ms, cut, self._is_reply)
            self.dashboard.refresh()
        else:
            self.dashboard.scratch_complete(output, cut)  # refreshes the dashboard itself

    def _instruction_to_log(self) -> str:
        if self._is_reply:
            return REPLY_NOTE + (self.reply_note or "none given")
        return self.pending_action[1] if self.pending_action else ""

    def _on_failure(self, rid: int, message: str, error_code: str):
        if rid != self.request_id or self.cancel_event.is_set():
            return
        self.inflight = False
        self.pending_output = ""
        self._slow_timer.stop()
        action, instruction = self.pending_action or ("Custom", "")
        profile = self.pending_profile or self.store.active_profile()
        self.store.log_action(
            action, source_app=self.context.app_name if self.context else "Scratchpad",
            provider_name=profile.name, model=profile.model, instruction=self._instruction_to_log(),
            input_text=self.pending_text[:MAX_INPUT_CHARS], output_text="", status="failed", error_type=error_code,
        )
        if self.pending_mode == "selection":
            self.view.show_error(message)
        else:
            self.dashboard.scratch_error(message)
        self.dashboard.refresh()

    def _reject(self):
        self.store.update_history(self.pending_history_id, "rejected", self.view.result_text() if self.pending_output else None)
        self.cancel_current()
        self.dashboard.refresh()

    def _copy_result(self, text: str):
        QApplication.clipboard().setText(text)
        self.store.update_history(self.pending_history_id, "copied", text)
        self.cancel_current()
        self.dashboard.refresh()

    def _scratch_copied(self, text: str):
        if self.pending_mode == "scratchpad":
            self.store.update_history(self.pending_history_id, "copied", text)
            self.dashboard.refresh()

    def _attempt_replace(self, new_text: str):
        if self.pending_mode != "selection" or self.context is None or self.selection is None or self._is_reply:
            self.view.show_replace_failed()
            return
        # The result window may hold focus. Hide before trying to restore target.
        self.view.hide()
        QApplication.processEvents()
        ok = False
        try:
            ok = self.selection.replace(self.context, new_text)
        except Exception:
            ok = False
        if ok:
            self.store.update_history(self.pending_history_id, "replaced", new_text)
            self.cancel_current()
            self.dashboard.refresh()
        else:
            self.view.show_result(new_text, self.pending_text)
            self.view.show_replace_failed(
                getattr(self.selection, "last_failure", ""),
                retry=getattr(self.selection, "can_retry", False),
            )

    def _retry(self):
        if self.pending_action:
            # Asking again for a finished result: file that one as discarded, and let the model vary its wording.
            again = self.pending_history_id is not None or bool(self.pending_output)
            self.store.update_history(self.pending_history_id, "rejected", self.view.result_text())
            self._start_request(*self.pending_action, self.pending_text, self.pending_mode, vary=again)

    def _test_provider(self, profile: Provider, key: str):
        def work():
            try:
                result = self.client.test_connection(profile, key)
                self.worker_events.tested.emit(result, True)
            except ProviderError as exc:
                self.worker_events.tested.emit(str(exc), False)
            except Exception:
                self.worker_events.tested.emit("Unexpected connection test error.", False)
        t = threading.Thread(target=work, name="flowwriter-test", daemon=True)
        self.threads.append(t)
        t.start()

    def _sync_keep_alive(self, changed_id: str = "") -> None:
        if self._closed:
            return
        profiles = [p for p in self.store.profiles() if p.keep_alive]
        if profiles and not self._keep_alive_timer.isActive():
            self._keep_alive_timer.start()
        elif not profiles:
            self._keep_alive_timer.stop()
        if changed_id:
            existing = self._keep_alive_jobs.get(changed_id)
            if existing is not None:
                existing.set()
            self.dashboard.set_keep_alive_status(changed_id, "")
        for profile in profiles:
            if not changed_id or profile.id == changed_id:
                self._ping_model(profile)

    def _keep_alive_tick(self) -> None:
        if self._closed:
            return
        for profile in self.store.profiles():
            if profile.keep_alive:
                self._ping_model(profile)

    def _ping_model(self, profile: Provider) -> None:
        if profile.id in self._keep_alive_jobs:
            return
        key = api_key_for(profile, self.vault)
        cancel = threading.Event()
        self._keep_alive_jobs[profile.id] = cancel
        self.dashboard.set_keep_alive_status(profile.id, "Checking model…")

        def work():
            try:
                self.client.keep_alive(profile, key, cancel)
                message = "Model responded to the last background check."
            except RequestCancelled:
                message = ""
            except ProviderError as exc:
                message = f"Background check failed. {exc}"
            except Exception:
                message = "Background check failed. An unexpected error occurred."
            self.worker_events.keep_alive_finished.emit(profile.id, message)

        threading.Thread(target=work, name="flowwriter-keep-alive", daemon=True).start()

    def _on_keep_alive_finished(self, profile_id: str, message: str) -> None:
        cancel = self._keep_alive_jobs.pop(profile_id)
        if self._closed:
            return
        if cancel.is_set():
            self._sync_keep_alive(profile_id)
        else:
            self.dashboard.set_keep_alive_status(profile_id, message)

    def cancel_current(self):
        if self.inflight and self.pending_action and self.pending_profile:
            action = self.pending_action[0]
            self.store.log_action(
                action, source_app=self.pending_source_name,
                provider_name=self.pending_profile.name, model=self.pending_profile.model,
                instruction=self._instruction_to_log(), input_text=self.pending_text,
                output_text="", status="cancelled",
                latency_ms=int((time.monotonic() - self.pending_start) * 1000),
            )
        self.inflight = False
        self._slow_timer.stop()
        self.cancel_event.set()
        self.cancel_event = threading.Event()
        self.request_id += 1

    # -- shutdown ----------------------------------------------------------------------
    def shutdown(self):
        """Stop everything once. Safe to call again (quit, then aboutToQuit)."""
        if self._closed:
            return
        self._closed = True
        self._keep_alive_timer.stop()
        for event in self._keep_alive_jobs.values():
            event.set()
        self.cancel_current()
        self.dashboard.chat.session.stop()      # keeps what has been written so far
        for hook in (self._listen_keys, self._listen_mouse, self._hotkeys):
            if hook:
                try:
                    hook.stop()
                except Exception:
                    pass
        self.radial.hide()
        self.card.hide()
        self.command.hide()
        self.tray.hide()
        self.store.close()

    def quit(self):
        self.shutdown()
        self.app.quit()
