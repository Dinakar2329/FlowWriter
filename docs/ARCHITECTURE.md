# Architecture

## Application overview

One native PySide6 desktop process, **not** a remote web application or microservice. The radial menu lives in `flowwriter/radial.py` and the result card in `flowwriter/overlay.py`. The dashboard in `flowwriter/dashboard.py` is a separate view of the same application state and storage.

```text
 OS foreground selection     Scratchpad / history reuse
           |                          |
    SelectionBridge               Dashboard
           |                          |
           +--> Controller <----------+
                   |
             Prompt actions
                   |
             ChatClient (httpx)
                   |
              local/remote
          /v1/chat/completions
                   |
            Preview / status
              /         \
        Copy/Discard    Verified replacement
              \         /
              Store (SQLite)
                   |
        Fernet encrypted text blobs
                   |
       Keyring secret / optional env key
```

## Key modules

- `domain.py` — immutable profile/action/session contracts, URL validation, storage paths.
- `radial.py` — circular two-faced selection menu (inspired by Filee's radial menu), reading its actions from the database.
- `radial.py` — the action wheel. As it opens it reads the screen behind it once, keeps only a blurred copy for the glass, picks white or dark lettering with enough contrast, and drops the copy when it closes. Where the screen cannot be read (macOS, Wayland) it uses the theme colour. With more than eight tools on a side the slices show icons and the middle shows the name.
- `command.py` — the command window, opened by the global key with or without selected text. It lists actions and pages, runs a typed instruction, and shows a result beside the original or a summary in sections. The controller talks to it and to the result card through the same calls (`show_loading`, `show_stream`, `show_result` and so on); `Controller.view` is whichever one holds the current request. A summary that does not follow our layout is shown as written.
- `reply.py` — Qt-free: guided replies. `read` finds the sender and the questions with rules, `draft` builds the text. Code takes out how to write (`split_note`) and adds a missing "I" (`with_subject`); then the model corrects the note (Rephrase instruction) and says for each question whether the note answers it; an unclear answer keeps the question. It sees the message only for the line of thanks, which `safe_thanks` checks. Never let it write the answer or the gaps with the message in view: in tests it answered for the user. The guided card opens only for the unchanged built-in instruction (`REPLY_ACTION`).
- `chat.py` — Qt-free: the chat styles, what is sent to the model and what is left out when it does not fit (`build`), and the request for a chat's name.
- `markup.py` — Qt-free: reads the Markdown in an answer. It takes out only what is surely a mark, so `__init__` and `COUNT(*)` stay. `answer_view.py` shows it as parts (text, tables, code), each table and piece of code in a box that scrolls, and copies it as plain text; while an answer grows it writes only the part that changed. Answers are saved as the model wrote them.
- The chat styles: do not add worked examples to the styles: in a long chat a small model copied a sentence from one into a real reply. The reminder after the newest message does that job.
- `chat_session.py` — the open chat: sends, receives, stops, names and saves. A name from the model is used only while the chat is still called by its first words. It has its own request number and cancel event, so Chat and an action never stop each other. Only the interface thread touches the database.
- `chat_ui.py` — the Chat page. It only shows what `ChatSession` holds; one widget per message, and only the last one changes while an answer is written. The side panel has two `Section` halves that fold; `show_browser` swaps the page for the list alone.
- `glass.py` — the screen blur used by the wheel, and the soft shadow shared by the floating windows.
- `overlay.py` — the result card: review, edit, Copy, Replace, Try again, and an explicit replacement-failure state. For Rephrase and Fix Grammar it marks the changed words; the marks are drawn on top and never reach the text that is copied or replaced.
- `selection.py` — Qt clipboard MIME backup and native target restoration/revalidation.
- `rephrase.py` — Qt-free: splits a message for the built-in Rephrase. Each paragraph is its own request, because a small model that gets a long message at once drops points, swaps who does what and adds a sign-off. Greetings join the next paragraph, long texts go in larger parts, and labelled lines such as `Listing: …` and links are copied, not sent.
- `provider.py` — OpenAI-compatible Chat Completions with live SSE streaming. It reports reasoning tokens (`reasoning` / `reasoning_content`) as a "thinking" signal and hides a leading `<think>` block. Limits: 420 s for the reply to begin (a large local model can take minutes to load), then 300 s in total and 120 s of silence, 1M reply characters, 8 MB per reply, 50k input characters. The request guard closes the connection on Cancel or deadline so a stalled read stops at once and the model server stops generating. A random per-request boundary wraps the selected text, and copies of it that a small model echoes are removed from the reply. Rephrase and Summarize send worked examples as earlier chat turns instead (`WORKED_EXAMPLES` in `domain.py`), so the text is alone in the last user turn without a boundary. They apply only to the exact built-in instruction. Rephrase also takes out a currency sign that the text does not have. Errors never include server text.
- `shortcuts.py` — Qt-free trigger settings: hold-and-drag modifier choices, global key validation and conversion for pynput, and load/save to preferences.
- `labels.py` — the one table of status names and the one date format used by every screen.
- `storage.py` — SQLite migrations, encrypted content fields, history/statuses, chats and action/provider CRUD. The chat tables were added without raising the schema version, so an earlier FlowWriter can still open the file (its "Delete all history" does not know about chats).
- `vault.py` — OS keychain and Fernet history encryption key, fail closed without secret persistence.
- `controller.py` — UI coordination, nonblocking daemon model workers, cancel IDs and source integration.
- `instance.py` — the data-directory lock and local launch handoff. A repeated launch creates an empty activation marker watched by the lock owner. The owner reopens the dashboard with its current page and form state, then removes the marker.
- `dashboard.py` — Home, Chat, History, Scratchpad, Actions, Models, Privacy, Insights and Shortcuts pages. `personalization.py` holds the theme, font and icon choices.
- `theme.py` + `styles.py` — colours by role for the light and dark themes, bundled fonts, and the stylesheet built from them. Painted widgets ask `theme` for a colour each time they draw, so a change applies at once. `ElideLabel` is the only widget that shortens text to fit; `tests/ui_audit.py` fails the build when anything else is cut.
- `dialogs.py` — confirmation and message dialogs. The app palette/scheme and native captions are coordinated with the widget stylesheet, including on dark desktops; confirmation return values and safe defaults retain QMessageBox semantics.
- `dashboard_widgets.py` — shared presentation parts: page headings, setting rows, buttons, the Home hero card and recent rows, scroll fades; no storage or provider calls.
- `lists.py` — the painted list used by History, Chat, Actions, Models and the command window. Headings are rows too, so look a row up by its key, never by its position.
- `history_ui.py` — the reading pane that opens beside the History list when a result is chosen.
- `reading.py` — text that can be read, selected and copied as plain words: saved results and the summary. The summary is one document, so a selection can run across its lines; its rings and dividing lines are only painted.
- `icons.py` — shared original SVG outline icons rendered by Qt's vector icon engine, including disabled and high-DPI rendering. No icon fonts, downloads or asset package are required.
- `insights.py` — pure aggregation contracts for words generated, completed/used results, action/source counts, local-day activity and streaks.
- `insights_ui.py` — native Insights usage/writing tabs, directly labeled composition bars and accessible daily calendar. Reads the existing store in bounded batches using an owned Qt timer; no network, new persistence, or model inference.
- `__main__.py` — single process guard and startup lifecycle.
- `windows.py` — explicitly typed Windows handles/clipboard probes, application identity and optional native title-bar colors. Unsupported platforms retain their defaults.

## Invariants

1. **Never blind paste.** On Windows, restore the same source HWND, copy the selection again and require exact match before sending Paste. On unsupported OSes or any failed validation, use Copy. No network request is part of replacement.
2. **Only a real user action transmits selected text.** Global selection capture only stores session state; the chosen radial action starts the model request.
3. **Never persist sensitive text without encryption.** If keyring/env-key unavailable, SQLite history recording stops. Metadata rows aren't written without content.
4. **No credentials in SQLite.** Keyring or in-memory session only. Do not send API keys over insecure remote HTTP.
5. **No stale responses.** Request IDs and cancellation events discard results from superseded operations, separately for actions and for Chat.
6. **No model-specific logic.** Model is an opaque provider-supplied identifier. Only minimal Chat Completions fields are sent, plus a low `temperature` that is dropped for an endpoint that refuses it (HTTP 400 or 422).
7. **History survives profile deletion.** Snapshots of provider/model/action names are stored with each transformation, not foreign-keyed to the current profiles.

## Performance and limits

- Input and output are memory resident while a model call is in progress; no background telemetry.
- SQLite uses WAL mode. The History screen lists 20 entries per page beside a reading pane. The status filter runs in SQL; a text search scans all rows in batches of 100 on a background thread (progress shown, cancelled when the query changes) and returns matching ids, then decrypts only the visible page. The Home refresh reads statistics with SQL, only as many recent rows as fit (at most 10), and the 7-day chart from timestamps (`daily_counts`).
- Home's list and summary cards stack below 1000px window width; the lists on Actions, Models and History stay beside the form or reading pane at every size. On these three pages the list and the pane beside it scroll separately, the form's buttons stay in view, and the edge between them can be dragged (`PaneSplitter`, width saved as `pane_width:<name>`); the other pages scroll as a whole. Overview statistics keep their all-history counts; the weekly chart counts the last seven local calendar days from timestamps.
- Insights reads all saved history, independently of the history screen's search limit. A refresh pins the current maximum record ID, then reads/decrypts up to 128 rows per timer turn. Only word counts and source/action/day/outcome totals survive aggregation; input/output text is not cached or persisted by Insights. The calendar has 182 cells and the composition charts collapse long tails into an explicit Other row.
- Insights refreshes when opened, on explicit Refresh, and when history/privacy changes while visible. An unsuccessful read preserves the previous values with a visible retry message. Missing encryption excludes unreadable records from word/source counts, with a visible qualification; metadata totals remain available.
- Qt UI remains responsive while the model uses a separate daemon Python thread. Cancel closes the connection, so streaming and non-streaming calls both stop promptly. While a reply streams, the floating card shows the text read-only (updates are limited to about 25 a second) and enables Replace only when the reply is complete.
- The Controller takes its model client, selection bridge and hook start as arguments so the request lifecycle can be tested with fakes. Global hooks track which modifier keys are held and compare them with the chosen combination exactly; the global key is re-registered when Shortcuts are saved. `shutdown()` runs once from Quit or `aboutToQuit`, and the dashboard lets a Windows shutdown/sign-out close through instead of hiding to the tray.
- Local HTTP models and cloud APIs have no artificial retry loop, preventing duplicate billed requests without explicit user action.
- The Controller schedules one-token keep-alive completions for opted-in profiles while the app runs. They use a fixed synthetic prompt and the normal endpoint and credential checks. The result is discarded, the outcome is displayed in Providers, and disabling, editing or deleting the profile cancels its current check. Quit cancels all checks. Schema version 3 defaults existing profiles to off and replaces the stock Improve slice with Prompt when the original wheel slots are intact.
- Clipboard copy waits for modifier release, contention probes and a fresh clipboard revision, with target guards before and after copy. Paste rechecks the target immediately before the shortcut and defers best-effort MIME restoration for 1.2 seconds; a changed revision prevents overwriting later user clipboard operations. Qt event pumping excludes user-input events to reduce reentrant approval while servicing OLE. Issuing paste does not prove that a third-party editor accepted it.

## Future production hardening

- Native target-validation adapters for macOS, X11 and controlled web-editor integrations.
- Keyboard focus and clipboard integration QA across applications; atomic foreign-editor replacement is not generally possible.
- Native signing/notarization, accessibility permission onboarding, structured diagnostic logs, export and key migration workflow.
- OS integration and UI smoke tests in CI; tests can currently run the Qt dashboard offscreen where PySide6 is installed.
