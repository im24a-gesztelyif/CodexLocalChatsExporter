# Codex Local Chats Exporter

Export an individual Codex or ChatGPT Work chat to a ZIP. This portable Windows app finds active and archived chats saved on your computer, including compressed history. It works offline and reads the chat store without modifying it.

[**Download for Windows (x64)**](https://github.com/im24a-gesztelyif/CodexLocalChatsExporter/releases/latest/download/CodexLocalChatsExporter-windows-x64.zip) · [Release notes and checksum](https://github.com/im24a-gesztelyif/CodexLocalChatsExporter/releases/latest)

![The exporter showing example Codex and Work chats with a search field and an Export ZIP button](docs/screenshot.png)

## Export a chat

1. Extract the downloaded ZIP and open `CodexLocalChatsExporter.exe`. No installation or Python setup is required.
2. Find your chat by title, app, or chat ID. Click **Refresh** to rescan after starting or archiving a chat.
3. Select the chat, click **Export ZIP**, and choose where to save it.

| File | Contents |
| --- | --- |
| `transcript.md` | Readable user and assistant messages in Markdown. |
| `history.jsonl` | Saved chat records, including retained earlier history for linked chats. These records may contain prompts, tool output, file paths, and other private details. Review the ZIP before sharing it. |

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
