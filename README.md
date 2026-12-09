# Codex Local Chats Exporter

A small Windows desktop app for exporting an individual Codex or ChatGPT Work chat from local storage.

1. Open the app. It scans the local Codex folder and lists active and archived chats.
2. Use **Search** to find a chat by title, app, or ID.
3. Select a chat, click **Export ZIP**, and choose where to save it.

## Run from source

With Python 3.12 or later and Tkinter installed:

```powershell
py -m pip install -r requirements.txt
pyw exporter.pyw
```

Use `py exporter.pyw` if the windowed launcher is unavailable.

## What gets exported

- `transcript.md` contains readable user and assistant messages.
- `history.jsonl` contains the chat's saved records, including retained history from earlier segments when applicable. These records can include tool calls, tool output, and other private details.

The app reads `%USERPROFILE%\.codex` by default, or the folder set by `CODEX_HOME`. It opens the chat store read-only and works offline. The list includes Work chats that have local session files. Cloud-only chats and standalone workspace files or attachments are outside the export.

## Build a portable executable

```powershell
py -m pip install -r requirements.txt pyinstaller
py -m PyInstaller --onefile --windowed --name CodexLocalChatsExporter exporter.pyw
```

Open `dist\CodexLocalChatsExporter.exe`.
