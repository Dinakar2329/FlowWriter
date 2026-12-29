# FlowWriter Studio v0.10.1

A better Rephrase. This version also contains everything listed under v0.10.0 in `RELEASE_NOTES.md`.

## Better

- **Rephrase** now writes the way a fluent colleague would. It works out misspelled words from the rest of the message, joins broken sentences and starts a new paragraph for a new topic. To correct only the grammar and keep your own words, use **Fix Grammar**.
- **Longer messages** are rewritten one paragraph at a time, so a small model loses fewer points and no longer adds a sign-off of its own.
- **Lines such as `Query: ...`, `Listing: ...` and links** are copied exactly.

## Fixed

- Rephrase could add a currency sign to a plain number.

## Good to know

- A small local model can still misread a typo or change a detail. Read the result before you use it, above all who does what.
- A Rephrase instruction you edited yourself is kept. To get the new one, open Rephrase on the Actions page and choose **Use tested instruction**. Yours can be restored.

# FlowWriter Studio v0.10.0

A new look, a chat with your own model, guided replies, and much better results from small local models.

## New

- **Reply.** Select a message you received. FlowWriter lists what it asks, takes a few words from you and drafts the answer, with a line of thanks first. Questions you did not answer stay in the draft as marked gaps, such as `[name]`. A reply can be copied; it never replaces the message.
- **Chat** with your own model. Start from selected text, a finished result or an empty page. Answers show lists, tables and code properly. Chats get a short name you can change, and are encrypted and grouped by date. When a chat gets too long for the model, FlowWriter says so instead of losing the beginning silently.
- **Command window** on the global key: find any action or page by name, or type your own instruction. Results open beside the original text.
- **Summaries in sections**, with what is needed from you first.
- **Personalization:** light, dark or the same as Windows, three fonts and two icon styles.
- **Keep model warm** (optional, off by default) for local servers that unload idle models.

## Better

- **Rephrase and Summarize** have new instructions, tested with a small local model. Rephrase corrects the English and keeps your words. Changed words are marked in the result.
- **Cut-off warning.** When a long text may not fit in the model's memory, the result says that part of it can be missing.
- **New design** for every page, the action wheel and the result card. Lists and forms scroll on their own and can be resized.
- Starting FlowWriter again opens the running app instead of a second one.

## Fixed

- Ctrl+Enter on the result card could go to the original app and send the message there. The card now takes the keyboard when it opens.
- Internal tags such as `<source_...>` no longer appear in results.
- Unsaved edits on the Actions page are kept when you leave the page.
- Turning the global shortcut off is now saved.
- Cancelling a custom instruction no longer marks the result before it as discarded.

## Before you upgrade

- **You cannot go back to v0.9.0 with the same data.** Your history, actions and settings are upgraded on the first start, and v0.9.0 cannot open them afterwards. To keep a way back, quit FlowWriter and copy its data folder first (see the [advanced guide](https://github.com/Dinakar2329/FlowWriter/blob/main/docs/ADVANCED.md)).
- **The global key now opens the command window**, not the wheel. Hold-and-drag still opens the wheel.
- Built-in actions you never edited get the new instructions. An unedited **Improve** is replaced by **Prompt**, and **Reply** is added if there is room. Actions you edited stay as they are.
- Quit the old version from the system tray before you start the new one.

## Known limits

- This is a preview. **Windows is the tested platform.** macOS and Linux builds pass the automated tests but have not been tried by hand, and they copy results instead of replacing text.
- The builds are not code-signed, so Windows may show a SmartScreen warning.
- Small models can change the meaning of a sentence. Read every result before you use it.
- Reply finds questions with rules for English and can miss an unusual one. It has not been tested with real text from Outlook or Teams yet.

# FlowWriter Studio v0.9.0 — desktop source release candidate

## Latest changes
- **Writing sources** (Insights) are grouped by app (Excel, Outlook, Microsoft Teams…). Click an app to fade in its details in the same card: transformations, words, results used, last 14 days, most-used actions and the window titles you wrote in. The app is read from the end of the window title, so it works for saved history without a migration.
- **Buttons**: icon and text are drawn as one centred group with an even 8 px gap; slightly heavier icon strokes; "Start writing" uses a pen icon and "Transform text" a sparkles icon.
- **Check boxes** now draw a dark box with a white tick (they were filled with the Windows accent colour and the tick could not be seen). The Windows accent colour is also kept out of other native controls.
- **Global shortcut on Windows** is registered with Windows itself. If another app already uses the combination, Shortcuts says so and you can pick another; while FlowWriter holds it, other apps no longer open from the same keys.
- New **Prompt** action on the front of the wheel: turns rough text into a structured prompt (Role, Task, Context, Requirements, Output format) without answering it. Added once to existing databases (schema 2); delete or edit it freely. Up to 8 actions per face.

## Changes after the review
- New **Shortcuts** page: choose the hold-and-drag modifier keys, record your own global key, skip terminals and file managers. Applies without a restart.
- Streaming is now visible: the floating card shows the reply as it is written, with a "Thinking…" step for reasoning models. Cancel stops the model server too.
- Recent transformations and History are paged (10 per page). History search covers every saved entry.
- Overview refresh no longer decrypts up to 1,300 rows (0.41 s freeze per refresh).
- Security: random prompt boundary, time and size limits on replies and input, environment API key no longer sent to other providers, saved key no longer loaded into the form, pinned CI actions and a hashed lock file.
- Consistency: one status vocabulary, one date format, page names match the sidebar, lining digits, better contrast, a real on/off look for Private mode.

The radial menu is inspired by Filee's. The wheel, result card and everything around them are original to this project. New local SQLite history dashboard, prompt action manager, OpenAI-compatible Chat Completions transport, multiple profiles, encryption/keyring integration, cancellation support, private mode, and safe copy/replacement paths are included.

## Validation completed in current environment
- Python source syntax: pass.
- Provider client + real loopback mock server: pass.
- Encrypted history and key management: pass.
- Replacement refusal on target mismatch and stale sessions: pass.
- 167 tests pass on Windows (Python 3.12, PySide6 6.12) as of November 17, 2026, including offscreen UI tests. The continuous-integration workflow has not yet run on macOS or Linux.

## Unverified before a production rollout
- Desktop Qt rendering and interactions in actual OS environments.
- Global input monitoring and permission setup on Windows/macOS/X11/Wayland.
- Windows verified-target paste reliability with real external editors.
- PyInstaller binaries on each target platform, signing and notarization.
- Security assessment for your particular model endpoint and organization.

This source distribution is runnable where dependencies are installed. It is **not** a signed installer or an enterprise-certified build.
