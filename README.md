# Codex Local Chats Exporter

Back up and restore locally saved Codex and ChatGPT Work chats with a portable Windows app. It works offline with active and archived chats, including compressed and linked history.

[**Download for Windows (x64)**](https://github.com/im24a-gesztelyif/CodexLocalChatsExporter/releases/latest/download/CodexLocalChatsExporter-windows-x64.zip) · [Release notes and checksum](https://github.com/im24a-gesztelyif/CodexLocalChatsExporter/releases/latest)

![The exporter showing example Codex and Work chats with a search field and an Export ZIP button](docs/screenshot.png)

## Export chats

1. Extract the downloaded ZIP and open `CodexLocalChatsExporter.exe`. No installation or Python setup is required.
2. Find chats by title, app, or chat ID. Ctrl-click individual rows or Shift-click a range.
3. Click **Export Selected** or **Export All** and choose where to save the ZIP. Export All includes every listed local chat, regardless of the search filter.

| File | Contents |
| --- | --- |
| `transcript.md` | Readable user and assistant messages in Markdown. |
| `history.jsonl` | Saved chat records, including retained earlier history for linked chats. These records may contain prompts, tool output, file paths, and other private details. Review the ZIP before sharing it. |
| `chat.json` | Chat ID, title, app, date, and archive status for later import. |

A bulk ZIP stores each chat in a separate folder named after its ID.

## Import a backup

Click **Import ZIP** and select a single-chat or bulk ZIP made by this app. It restores missing chats into the local Codex store, skips IDs already present, and refreshes the list. The first release did not record archive status, so its ZIPs restore as active chats.

If Codex or Work is already open and a restored chat is missing, reopen the desktop app and look in its active or archived history. Use the original account for account-scoped chats. Import restores local chat history only, and keeps existing chats intact.

## Which chats appear?

The app scans `%USERPROFILE%\.codex` or the location set by `CODEX_HOME`. It shows chats with a local session file, so cloud-only chats are unavailable. Standalone workspace files and attachments are outside the export. Local chat formats may change in future Codex or Work versions.

If the list is empty, check the folder shown in the app. If export reports missing earlier history, click **Refresh** and confirm that the original chat and any earlier segments are present in the local store.

## Run from source

Requires Python 3.12 or later with Tkinter and Git.

```powershell
git clone https://github.com/im24a-gesztelyif/CodexLocalChatsExporter.git
cd CodexLocalChatsExporter
py -m pip install -r requirements.txt
py exporter.pyw
```

Build the portable executable with PyInstaller.

```powershell
py -m pip install pyinstaller
py -m PyInstaller --onefile --windowed --name CodexLocalChatsExporter exporter.pyw
```

The executable is written to `dist\CodexLocalChatsExporter.exe`.

## License and issues

The project is [MIT licensed](LICENSE). This is an independent utility. For a bug report, include your Windows version, exporter version, and a short description of the steps that reproduce the issue. [Open an issue](https://github.com/im24a-gesztelyif/CodexLocalChatsExporter/issues/new)
