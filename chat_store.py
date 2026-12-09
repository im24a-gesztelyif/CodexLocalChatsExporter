from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import zstandard


ROLLOUT_ID = re.compile(r"([0-9a-f-]{36})(?:_([0-9a-f-]{36}))?\.jsonl(?:\.zst)?$", re.I)
WINDOWS_RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$", re.I)


@dataclass(frozen=True)
class Rollout:
    path: Path
    thread_id: str
    segment_id: str
    meta: dict
    backup: dict
    modified: float
    archived: bool


@dataclass(frozen=True)
class Chat:
    title: str
    app: str
    updated: float
    rollout: Rollout

    @property
    def id(self) -> str:
        return self.rollout.thread_id

    @property
    def filename(self) -> str:
        title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", self.title)[:80].strip(" .")
        if not title or WINDOWS_RESERVED.fullmatch(title.split(".")[0]):
            title = "Chat"
        return f"{title} - {self.id[-8:]}.zip"


@dataclass
class Library:
    chats: list[Chat]
    segments: dict[str, Rollout]
    skipped: int


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()


@contextmanager
def open_rollout(path: Path):
    with path.open("rb") as raw:
        if path.suffix == ".zst":
            stream = zstandard.ZstdDecompressor().stream_reader(raw, read_across_frames=True)
            with io.BufferedReader(stream) as decoded:
                yield decoded
        else:
            yield raw


def json_record(line: bytes) -> dict:
    try:
        value = json.loads(line)
    except (ValueError, UnicodeError):
        return {}
    return value if isinstance(value, dict) else {}


def read_rollout(path: Path, archived: bool) -> Rollout:
    with open_rollout(path) as source:
        header = json_record(source.readline())
    meta = header.get("payload")
    if header.get("type") != "session_meta" or not isinstance(meta, dict):
        raise ValueError("Missing session metadata")
    ids = ROLLOUT_ID.search(path.name)
    thread_id = clean_text(meta.get("id")) or (ids.group(1) if ids else "")
    if not thread_id:
        raise ValueError("Missing thread ID")
    # Continuation filenames carry the stable thread ID followed by the segment ID.
    segment_id = (ids.group(2) or ids.group(1)) if ids else thread_id
    backup = header.get("chat_exporter")
    if not isinstance(backup, dict):
        backup = {}
    return Rollout(path, thread_id.lower(), segment_id.lower(), meta, backup, path.stat().st_mtime, archived)


def index_names(home: Path) -> dict[str, dict]:
    names = {}
    try:
        with (home / "session_index.jsonl").open("rb") as index:
            for line in index:
                row = json_record(line)
                if isinstance(row.get("id"), str) and clean_text(row.get("thread_name")):
                    names[row["id"].lower()] = row
    except OSError:
        pass
    return names


def state_rows(home: Path) -> dict[str, dict]:
    sqlite_home = Path(os.environ.get("CODEX_SQLITE_HOME") or home).expanduser().resolve()
    databases = [path for path in sqlite_home.glob("state_*.sqlite") if path.stem[6:].isdigit()]
    for path in sorted(databases, key=lambda file: int(file.stem[6:]), reverse=True):
        try:
            with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=0.25)) as db:
                db.row_factory = sqlite3.Row
                fields = {row["name"] for row in db.execute("PRAGMA table_info(threads)")}
                wanted = (
                    "id", "rollout_path", "name", "title", "first_user_message",
                    "updated_at", "updated_at_ms", "originator", "thread_source",
                )
                if "id" in fields:
                    columns = ", ".join(field for field in wanted if field in fields)
                    return {row["id"].lower(): dict(row) for row in db.execute(f"SELECT {columns} FROM threads")}
        except sqlite3.Error:
            continue
    return {}


def clean_text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def index_timestamp(value: object) -> float:
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except (ValueError, OSError, OverflowError):
            pass
    return 0


def scan_chats(home: Path) -> Library:
    names, rows = index_names(home), state_rows(home)
    segments, heads = {}, {}
    skipped = 0
    for folder in ("sessions", "archived_sessions"):
        for path in (home / folder).rglob("rollout-*.jsonl*"):
            if not path.name.endswith((".jsonl", ".jsonl.zst")) or not path.is_file():
                continue
            try:
                rollout = read_rollout(path, archived=(folder == "archived_sessions"))
            except (OSError, ValueError, zstandard.ZstdError):
                skipped += 1
                continue
            key = rollout.segment_id
            previous = segments.get(key)
            # A live uncompressed copy takes precedence over its compressed sibling.
            if previous is None or (path.suffix != ".zst", rollout.modified) > (
                previous.path.suffix != ".zst", previous.modified
            ):
                segments[key] = rollout

    for rollout in segments.values():
        thread_id = rollout.thread_id
        row = rows.get(thread_id, {})
        indexed_path = Path(row.get("rollout_path") or "").name.lower().removesuffix(".zst")
        matches_index = rollout.path.name.lower().removesuffix(".zst") == indexed_path
        rank = (matches_index, rollout.path.name.lower(), rollout.modified)
        if thread_id not in heads or rank > heads[thread_id][0]:
            heads[thread_id] = (rank, rollout)

    chats = []
    for thread_id, (_, rollout) in heads.items():
        row = rows.get(thread_id, {})
        source = rollout.meta.get("source")
        thread_source = rollout.meta.get("thread_source") or row.get("thread_source")
        if (isinstance(source, dict) and "subagent" in source) or thread_source in (
            "subagent", "guardian_review"
        ):
            continue
        if rollout.meta.get("attached_thread"):
            continue

        indexed = names.get(thread_id, {})
        title = (
            clean_text(row.get("name"))
            or clean_text(indexed.get("thread_name"))
            or clean_text(rollout.backup.get("title"))
            or clean_text(row.get("title"))
            or clean_text(row.get("first_user_message"))
            or "Untitled chat"
        )
        originator = clean_text(rollout.meta.get("originator") or row.get("originator")).lower()
        app = "Work" if originator == "codex_work_desktop" or rollout.backup.get("app") == "Work" else "Codex"
        updated = (
            (row.get("updated_at_ms") or 0) / 1000
            or row.get("updated_at")
            or index_timestamp(indexed.get("updated_at"))
            or index_timestamp(rollout.backup.get("updated_at"))
            or rollout.modified
        )
        chats.append(Chat(title[:200], app, updated, rollout))
    return Library(sorted(chats, key=lambda chat: chat.updated, reverse=True), segments, skipped)


def history_parts(rollout: Rollout, segments: dict[str, Rollout]) -> list[tuple[Rollout, int | None]]:
    parts = [(rollout, None)]
    seen = {rollout.segment_id}
    while base := rollout.meta.get("history_base"):
        if not isinstance(base, dict):
            raise ValueError("This chat has invalid linked history metadata.")
        source_id = str(base.get("thread_id", "")).lower()
        cutoff = base.get("end_byte_offset")
        if source_id in seen or source_id not in segments or not isinstance(cutoff, int) or cutoff <= 0:
            raise ValueError("An earlier part of this chat is missing or unreadable. Refresh and try again.")
        seen.add(source_id)
        rollout = segments[source_id]
        parts.append((rollout, cutoff))
    return parts[::-1]


def history_lines(parts: list[tuple[Rollout, int | None]]) -> Iterator[bytes]:
    for rollout, cutoff in parts:
        with open_rollout(rollout.path) as stream:
            remaining = cutoff
            while remaining is None or remaining > 0:
                line = stream.readline(-1 if remaining is None else remaining)
                if not line:
                    if remaining:
                        raise ValueError("An earlier part of this chat ends before its recorded history boundary.")
                    break
                if remaining is not None:
                    remaining -= len(line)
                if not line.endswith(b"\n"):
                    if remaining is not None:
                        raise ValueError("An earlier part of this chat has an invalid history boundary.")
                    # An active rollout may be mid-write. Keep a complete final JSON record.
                    if not json_record(line):
                        break
                    line += b"\n"
                yield line


def chat_message(record: dict) -> tuple[str, str] | None:
    payload = record.get("payload")
    if record.get("type") != "response_item" or not isinstance(payload, dict):
        return None
    role = payload.get("role")
    if payload.get("type") != "message" or role not in ("user", "assistant"):
        return None
    content = payload.get("content")
    if not isinstance(content, list):
        return None
    chunks = []
    for item in content:
        if not isinstance(item, dict):
            continue
        if item.get("type") in ("input_image", "output_image"):
            chunks.append("[Image]")
        elif isinstance(item.get("text"), str):
            chunks.append(item["text"])
    message = "\n\n".join(chunks).strip()
    if role == "user" and message.startswith(("<environment_context>", "<user_instructions>", "# AGENTS.md")):
        # Some older rollouts save injected context as a separate user-role message.
        close = message.find("</environment_context>")
        if message.startswith("<environment_context>") and close != -1:
            message = message[close + len("</environment_context>"):].strip()
        else:
            return None
    return (role.capitalize(), message) if message else None


def write_chat(archive: zipfile.ZipFile, chat: Chat, library: Library, prefix: str) -> None:
    parts = history_parts(chat.rollout, library.segments)
    metadata = {
        "id": chat.id,
        "title": chat.title,
        "app": chat.app,
        "updated_at": datetime.fromtimestamp(chat.updated, timezone.utc).isoformat(),
        "archived": chat.rollout.archived,
    }
    archive.writestr(prefix + "chat.json", json.dumps(metadata, ensure_ascii=True, indent=2) + "\n")
    with tempfile.TemporaryFile() as transcript:
        transcript.write(f"# {chat.title}\n\n{chat.app} chat · {chat.id}\n".encode("utf-8"))
        message_count = 0
        with archive.open(prefix + "history.jsonl", "w", force_zip64=True) as raw:
            for line in history_lines(parts):
                raw.write(line)
                message = chat_message(json_record(line))
                if message:
                    role, content = message
                    transcript.write(f"\n## {role}\n\n{content}\n".encode("utf-8"))
                    message_count += 1
        if not message_count:
            transcript.write(b"\nNo readable messages were found. See history.jsonl for the saved records.\n")
        transcript.seek(0)
        with archive.open(prefix + "transcript.md", "w", force_zip64=True) as output:
            while block := transcript.read(1024 * 1024):
                output.write(block)


def export_chats(chats: list[Chat], library: Library, destination: Path) -> None:
    if not chats:
        raise ValueError("Choose at least one chat to export.")
    if destination.suffix.lower() != ".zip":
        raise ValueError("Choose a filename ending in .zip.")
    # Build beside the destination so a failed export leaves any existing ZIP intact.
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as temp:
        temporary = Path(temp.name)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for chat in chats:
                prefix = f"chats/{chat.id}/" if len(chats) > 1 else ""
                try:
                    write_chat(archive, chat, library, prefix)
                except (OSError, ValueError, zstandard.ZstdError) as error:
                    raise ValueError(f"Could not export “{chat.title}”. {error}") from error
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def export_chat(chat: Chat, library: Library, destination: Path) -> None:
    export_chats([chat], library, destination)
