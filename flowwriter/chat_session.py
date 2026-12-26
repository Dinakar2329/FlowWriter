"""The open chat: sends messages, receives the answer and saves both. The Chat page only shows it."""
from __future__ import annotations

from datetime import datetime
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .chat import COMPLETE, CUT, FAILED, STOPPED, Chat, Message, TooLong, build, clean_name, name_request, title_for
from .provider import MAX_INPUT_CHARS, ProviderError, RequestCancelled

SLOW_MS = 6_000
TOO_LONG = ("This is more text than the model can hold at once. "
            "Send a shorter part, or raise the model's context length on its server.")


class _Events(QObject):
    """From the request thread to the interface thread."""
    fitted = Signal(int, int)           # request, earlier messages that did not fit
    thinking = Signal(int)
    progress = Signal(int, str)
    finished = Signal(int, str, bool)   # request, answer, ran out of room
    failed = Signal(int, str)
    named = Signal(object, str, str)    # chat, the name it had, a better one


class ChatSession(QObject):
    list_changed = Signal()
    opened = Signal()                   # another chat is on screen
    messages_changed = Signal()
    progress = Signal(str)              # the answer so far
    state_changed = Signal()

    def __init__(self, store, client, key_for):
        super().__init__()
        self.store, self.client, self.key_for = store, client, key_for
        self.chat = Chat()
        self.kept: list[Chat] = []      # used since the start, so text that may not be saved is not lost on a switch
        self.state = ""                 # "", waiting, slow, thinking or writing
        self.error = ""
        self.left_out = 0
        self.answered_by = ""           # the model that last answered
        self.partial = ""
        self._request = 0
        self._cancel = threading.Event()
        self.replacing: Message | None = None
        self._model = ""
        self._slow = QTimer(self)
        self._slow.setSingleShot(True)
        self._slow.setInterval(SLOW_MS)
        self._slow.timeout.connect(lambda: self._set_state("slow"))
        self._events = _Events()
        self._events.fitted.connect(self._on_fitted)
        self._events.thinking.connect(self._on_thinking)
        self._events.progress.connect(self._on_progress)
        self._events.finished.connect(self._on_finished)
        self._events.failed.connect(self._on_failed)
        self._events.named.connect(self._on_named)
        self._stop_naming = threading.Event()

    # -- which chat ----------------------------------------------------------------------
    @property
    def busy(self) -> bool:
        return bool(self.state)

    def listed(self) -> list[Chat]:
        """Saved chats and those only in memory, newest first."""
        unsaved = [c for c in self.kept if c.id is None and c.started]
        known = {c.id: c for c in self.kept if c.id is not None}        # may hold newer messages that are not saved
        return sorted(unsaved + [known.get(c.id, c) for c in self.store.chats()], key=lambda c: c.updated_at, reverse=True)

    def new(self, messages: list[Message] | None = None, style: str | None = None) -> None:
        self.stop()
        self._show(Chat(style=style or self.chat.style, messages=list(messages or [])))

    def open(self, chat: Chat) -> bool:
        """Open one from `listed`. False when it cannot be read."""
        if chat is self.chat or chat.id is not None and chat.id == self.chat.id:
            return True
        self.stop()
        found = next((c for c in self.kept if c is chat or c.id is not None and c.id == chat.id), None)
        found = found or self.store.open_chat(chat.id)
        if found is None:
            return False
        self._show(found)
        return True

    def _show(self, chat: Chat) -> None:
        self.chat = chat
        self.error, self.left_out = "", 0
        self.opened.emit()

    def delete(self) -> None:
        """Delete the open chat."""
        gone = self.chat
        self.stop()
        if gone.id is not None:
            self.store.delete_chat(gone.id)
        self.kept = [c for c in self.kept if c is not gone]
        self._show(Chat(style=gone.style))
        self.list_changed.emit()

    def forget_all(self) -> None:
        """All history was deleted, so nothing may stay in memory or be written again."""
        self._end()
        self.kept = []
        self._show(Chat(style=self.chat.style))
        self.list_changed.emit()

    def rename(self, chat: Chat, title: str) -> bool:
        """Give a chat a name of your own. A saved chat gets it for good, in private mode too: you asked for it."""
        title = " ".join(title.split())[:120]
        if not title:
            return False
        mine = next((c for c in [self.chat, *self.kept] if c is chat or c.id is not None and c.id == chat.id), chat)
        if mine.id is not None:
            self.store.rename_chat(mine.id, title)
        mine.title = title
        self.list_changed.emit()
        self.state_changed.emit()
        return True

    def set_style(self, style: str) -> None:
        self.chat.style = style

    # -- sending -------------------------------------------------------------------------
    def send(self, text: str) -> bool:
        text = text.strip()
        if not text or self.busy:
            return False
        if len(text) > MAX_INPUT_CHARS:
            self.error = TOO_LONG
            self.state_changed.emit()
            return False
        self.chat.messages.append(Message("user", text))
        if not self.chat.title:             # may already hold a result brought from another window
            self.chat.title = title_for(self.chat.messages)
        if not any(c is self.chat for c in self.kept):
            self.kept.append(self.chat)
        self._save()
        self.messages_changed.emit()
        self._ask()
        return True

    def again(self) -> None:
        """Another answer to the newest message. The old one stays until the new one is there."""
        if self.busy or not self.chat.started:
            return
        last = self.chat.messages[-1]
        self._ask(last if last.role == "assistant" else None)

    def _ask(self, replaces: Message | None = None) -> None:
        self._stop_naming.set()         # the server does one thing at a time, and this comes first
        self.replacing, self.partial, self.error, self.left_out = replaces, "", "", 0
        self._request += 1
        self._cancel = threading.Event()
        request, cancel, events = self._request, self._cancel, self._events
        profile = self.store.active_profile()
        key = self.key_for(profile)
        self._model = profile.model
        messages = [m for m in self.chat.messages if m is not replaces]
        style, today = self.chat.style, f"{datetime.now():%A %d %B %Y}"
        self._slow.start()
        self._set_state("waiting")
        shown = {"text": 0.0, "think": 0.0}

        def due(kind, seconds):
            now = time.monotonic()
            if now - shown[kind] < seconds:
                return False
            shown[kind] = now
            return True

        def work():
            try:
                fitting, left_out = build(messages, style, self.client.context_window(profile, key), today)
                if cancel.is_set():
                    return
                events.fitted.emit(request, left_out)
                cut = threading.Event()
                answer = self.client.chat(
                    profile, key, fitting, cancel=cancel, vary=replaces is not None, on_cut=cut.set,
                    on_delta=lambda text: due("text", 0.04) and events.progress.emit(request, text),
                    on_thinking=lambda: due("think", 0.3) and events.thinking.emit(request))
                events.finished.emit(request, answer, cut.is_set())
            except TooLong:
                events.failed.emit(request, TOO_LONG)
            except RequestCancelled:
                pass
            except ProviderError as exc:
                events.failed.emit(request, str(exc))
            except Exception:
                events.failed.emit(request, "An unexpected model request error occurred.")

        threading.Thread(target=work, name=f"flowwriter-chat-{request}", daemon=True).start()

    def stop(self, ended: int = STOPPED) -> None:
        """Stop the answer. What has arrived so far is kept, unless it was to replace a complete one."""
        partial, replaces = self.partial.strip(), self.replacing
        was_busy = self.busy
        self._end()
        if was_busy and partial and replaces is None:
            self._add(Message("assistant", partial, ended=ended))
        if was_busy:
            self.messages_changed.emit()

    def _end(self) -> None:
        self._cancel.set()
        self._stop_naming.set()
        self._request += 1              # nothing still on its way is for us
        self._slow.stop()
        self.partial, self.replacing = "", None
        self._set_state("")

    def _add(self, message: Message) -> None:
        self.chat.messages.append(message)
        self._save()

    def _save(self) -> None:
        chat = self.chat
        if not chat.private and not self.store.may_save():
            chat.private = True         # from here on: later answers would repeat what may not be saved
        if chat.private:
            chat.updated_at = self.store.now()
        else:
            self.store.save_chat(chat)
        self.list_changed.emit()

    # -- from the request ----------------------------------------------------------------
    def _set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.state_changed.emit()

    def _on_fitted(self, request: int, left_out: int) -> None:
        if request == self._request:
            self.left_out = left_out
            self.state_changed.emit()

    def _on_thinking(self, request: int) -> None:
        if request == self._request and self.state != "writing":
            self._slow.stop()
            self._set_state("thinking")

    def _on_progress(self, request: int, text: str) -> None:
        if request == self._request:
            self._slow.stop()
            self.partial = text
            self._set_state("writing")
            self.progress.emit(text)

    def _on_finished(self, request: int, answer: str, cut: bool) -> None:
        if request != self._request:
            return
        old, self.answered_by = self.replacing, self._model
        self._end()
        if old is not None:
            self.chat.messages = [m for m in self.chat.messages if m is not old]
        new = Message("assistant", answer.strip(), ended=CUT if cut else COMPLETE)
        self._add(new)
        if old is not None and old.id is not None and new.id is not None:
            self.store.delete_message(old.id)       # only once its replacement is saved
        self.messages_changed.emit()
        self._find_name()

    def _find_name(self) -> None:
        """Ask the model for a short name, as long as the chat is still called by its first words."""
        chat, now = self.chat, self.chat.title
        if now != title_for(chat.messages):
            return                      # it was named already, by the model or by you
        self._stop_naming = cancel = threading.Event()
        profile, events, request = self.store.active_profile(), self._events, name_request(chat.messages)
        key = self.key_for(profile)

        def work():
            try:
                name = clean_name(self.client.chat(profile, key, request, cancel=cancel))
            except Exception:
                return                  # the first words stay its name
            if name and not cancel.is_set():
                events.named.emit(chat, now, name)

        threading.Thread(target=work, name="flowwriter-chat-name", daemon=True).start()

    def _on_named(self, chat: Chat, before: str, name: str) -> None:
        if chat.title != before or not (chat is self.chat or any(c is chat for c in self.kept)):
            return                      # you were faster, or it was deleted
        chat.title = name
        if chat.id is not None and not chat.private and self.store.may_save():
            self.store.rename_chat(chat.id, name)
        self.list_changed.emit()
        self.state_changed.emit()

    def _on_failed(self, request: int, message: str) -> None:
        if request != self._request:
            return
        self.stop(FAILED)               # keeps what had arrived
        self.answered_by, self.error = "", message
        self.state_changed.emit()
