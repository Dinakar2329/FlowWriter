# Advanced guide

Details that do not belong on the front page: how selection and replacement behave, where data lives,
encryption keys, a zero-cost test server, and building the executable.

## Text selection flow

By default **hold Ctrl (Cmd on macOS) while drag-selecting text** (20+ pixels), or press `Ctrl + Alt + Space` (`Cmd + Option + Space` on macOS) for the command window, with or without a selection. Both can be changed or turned off in **Shortcuts**: pick another modifier combination for hold-and-drag, record your own global key, and choose whether terminals, file managers and the desktop are skipped (they are by default). Changes apply straight away. Hold-and-drag opens the wheel; its centre takes your own instruction. Actions can be changed on the Actions page.

When the model finishes, you may revise the text before choosing:

- **Approve & replace:** only performs a verified-target paste on Windows, after restoring the original source and re-copying the selected text to check it still matches. This is a conservative best-effort operation; an editor can still refuse synthetic paste or alter formatting. If verification fails, nothing is pasted and the card offers Copy Result.
- **Copy result:** copies the edited output into the clipboard, so it can be pasted manually into any app. Supported on Windows/macOS/Linux where Qt clipboard is available.
- **Discard:** does not change the source text.

**macOS and Linux currently use Copy Result instead of direct replacement** because target restoration has not been safely implemented/tested there. Password fields and custom editors are not guaranteed detectable; configure title exclusions under Privacy and avoid selecting secrets.

## Long texts

If a text or its result does not fit in the model's memory, the result shows a warning and the button says **Replace anyway**. With the usual 4,096 tokens this starts at roughly 6,000 to 8,000 characters for actions that write everything again, such as Improve. Rephrase sends a longer message in parts, so it gets there much later. Compare the result with your text, select a shorter part, or raise the limit on the server (see Chat below).

## Reply

Select a message you received and choose **Reply** on the wheel, in the command window, or under a summary. The card lists the questions and requests in the message, in the sender's own words. Type what you want to say in a few words and press Enter, for example `kochi is fixed today surat by 27 dec`. The draft thanks the sender, gives your answer in correct English, and lists each question you did not answer with a marked gap such as `[name]`. You can add how it should sound, such as `keep it professional` or `make it short`; those words are not put in the draft, and a short reply has no line of thanks. Leave the box empty to get the thanks and the questions with gaps.

- A reply can only be copied. It never replaces the message you selected. Ctrl+Enter copies it.
- The pencil goes back to change what you want to say. The chat button takes the message and the draft into Chat, for a longer or freer answer.
- The answer is written from your words only. The model sees the message just to write the line of thanks, and FlowWriter drops that line if it holds a number or name that is not in the message. In tests a small local model that wrote the answer with the message in view added things nobody had said.
- Questions are found with simple rules for English, so an unusual request can be missed. Read the message before you send. The greeting and your name are taken from the message when it has them; check them if it was written to somebody else.
- If you change the instruction of Reply on the Actions page, it runs like any other action, without the card.

## Scratchpad and history

Scratchpad lets you type/paste any text without using global selection, choose an action, customize an instruction and transform it. History lists saved results, 20 on a page. Click one (or press Enter) to open a pane with the full result, the original and how it was made. Drag its edge to resize it; the close button or Esc closes it. The status filter runs in SQL. Text search covers **every saved entry**; because content is encrypted it cannot use a database index, so it decrypts in small batches on a background thread, shows progress, and keeps nothing readable afterwards. The underlying SQLite database retains all entries unless deleted.

## Chat

Chat has three styles: **General**, **Email help** and **Explain simply**. The panel at the right shows the details of the open chat above and your chats, by date, below. Click **Details** or **Chats** to fold that half, drag the edges to resize, or close the panel to see only the conversation. The arrows beside **Chats** show only the list; click a chat to open it. FlowWriter remembers how you left the panel. Answers show lists, tables and code as such. **Copy** gives plain text; a table is copied with tabs, so it goes into cells in Excel. A table or code that is too wide or too long scrolls inside its own box; hold Shift to turn the wheel sideways. After the first answer the model gives the chat a short name. To choose your own, use the pencil beside the name, or right-click a chat in the list (F2). A name you gave is never changed.

Enter sends, Shift+Enter starts a new line and Esc stops the answer; what was already written is kept.

A model can hold only a limited amount of text (its *context length*). Ollama gives a model 4,096 tokens unless you change it, about 11,000 characters including the answer. When a chat is longer, Ollama cuts it **without saying so**, starting with the rules and the first messages, and the model then invents what it can no longer see. FlowWriter avoids this: it asks Ollama for the loaded context length and always sends the rules, the selected text and your newest message. It leaves out the oldest questions and answers first and tells you when it does. An answer that uses up the remaining room is marked as not complete. For longer chats, raise the limit on the server, for example with `OLLAMA_CONTEXT_LENGTH=8192`; it needs more graphics memory. FlowWriter picks up the new value by itself.

Chats are encrypted and saved like History, and **Delete all** on the Privacy page removes both. With private mode on, or history saving off, a chat stays in memory until you quit. Once one message of a chat may not be saved, nothing later in that chat is saved either, because an answer could repeat it.

SQLite content columns (`input`, `output`, `instruction`) are encrypted, while metadata such as timestamps, action names, model IDs and status remain readable; source window titles are encrypted. Encryption protects the database file at rest but **does not replace full-disk encryption**, nor does it prevent the operating system or other apps with access to your live session from reading clipboard text. Never commit the data directory or environment keys to source control.

If the OS keychain is not available, FlowWriter does **not** store sensitive text in plaintext. Enable an OS Secret Service (on Linux), or supply a stable `FLOWWRITER_HISTORY_KEY` environment variable, generated with:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep that key private and backed up securely. It must be **the same for every restart**. Losing or changing the key makes saved text unreadable; the app will not silently overwrite old encrypted history. On shared machines, use your own OS account and enable full-disk encryption.

Application data resides in:

- Windows: `%LOCALAPPDATA%\FlowWriterStudio\flowwriter.db`
- macOS: `~/Library/Application Support/FlowWriterStudio/flowwriter.db`
- Linux: `${XDG_DATA_HOME:-~/.local/share}/flowwriter-studio/flowwriter.db`

Override storage path for testing/portable profiles with `FLOWWRITER_DATA_DIR`. Provider keys are not saved in that database. `FLOWWRITER_API_KEY` is a session fallback when no provider key was saved. It is only sent to a local server (localhost / 127.0.0.1), or to the exact base URL named in `FLOWWRITER_API_KEY_URL`; it is never sent to other providers you add.

## Test with zero API cost

In a separate terminal run:

```bash
python scripts/mock_provider.py
```

Then add a provider with base URL `http://127.0.0.1:8765/v1`, model `mock-text-model`, **no API key**, and click Test. It responds with labeled mock text instead of using an LLM; both streaming and non-streaming work. Use model ID `mock-thinking-model` to see the "Thinking…" step that reasoning models show. This is designed to check UI, providers, SQLite and the full approval flow without model charges.

## Create a per-OS executable bundle

On Windows, double-click **`Build-Desktop-App.cmd`**. It installs the declared build/test dependencies, runs checks, builds the windowed app with its own icon, and creates a desktop shortcut, then waits for a key press and opens the new app (`--no-pause` skips both). The result is `dist\FlowWriterStudio\FlowWriterStudio.exe`; Python is not required on a machine running that bundle. Keep the entire `FlowWriterStudio` output folder together. The build machine needs Python 3.11+ and internet access for dependencies on the first build.

For a build without a desktop shortcut or a final pause:

```powershell
.\Build-Desktop-App.cmd --no-shortcut --no-pause
```

The app uses a contrast-safe badge in the taskbar/tray. Windows 11's native title bar takes the same light color as the app; other operating systems retain their supported native frame behavior. Existing pinned shortcuts can retain Windows' cached icon: unpin the old shortcut and pin the new executable if needed.

From a virtualenv on the actual operating system:

```bash
python -m pip install -e ".[build,test]"
python -m pytest -q
python scripts/build_release.py
```

Outputs an unsigned `dist/FlowWriterStudio` app directory (macOS may produce `FlowWriterStudio.app`). **PyInstaller cannot cross-build:** building for Windows requires Windows, macOS requires macOS, and Linux requires Linux. The included GitHub Actions workflow can produce unsigned artifacts on all three OS families after the repository is pushed to GitHub.

Before distributing to users, complete OS-level interaction QA, installer signing/notarization, vulnerability review and package smoke tests. The signed multi-OS installers are **not** bundled with this source ZIP.

The bundled executable accepts `--smoke-test` for an offscreen check using disposable encrypted data, without global hooks, live app data, keychain access or API calls.

## Publishing a release (maintainers)

The GitHub Actions workflow tests and builds the app on Windows, macOS and Linux for every push and pull request, and keeps each build as a downloadable artifact.

To publish a release, write its notes as the first section of `RELEASE_NOTES.md`, set the version in `pyproject.toml` and `flowwriter/__init__.py`, and push a version tag:

```bash
git tag v0.10.1
git push origin v0.10.1
```

When all three builds pass, the workflow creates a **pre-release** with the three zip files attached (`FlowWriterStudio-Windows.zip`, `-macOS.zip`, `-Linux.zip`). The builds are unsigned, so Windows may show a SmartScreen warning. The first section of `RELEASE_NOTES.md` becomes the text of the release.
