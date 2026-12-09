from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import zipfile
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from chat_store import ROLLOUT_ID, clean_text, index_timestamp, json_record, scan_chats

BULK_HISTORY = re.compile(r"chats/([a-f0-9-]{36})/history\.jsonl")
LEGACY_HEADER = re.compile(r"(Codex|Work) chat · ([a-f0-9-]{36})")


@dataclass
class ImportResult:
    imported: list[str]
    skipped: int


def chat_id(value: object) -> str:
    if isinstance(value, str):
        try:
            return str(UUID(value))
        except ValueError:
            pass
    raise ValueError("This ZIP contains an invalid chat ID.")


def archive_entries(archive: zipfile.ZipFile) -> list[tuple[str, dict]]:
    names = Counter(archive.namelist())
    prefixes = [f"chats/{match[1]}/" for name in names if (match := BULK_HISTORY.fullmatch(name))]
    if "history.jsonl" in names:
        if prefixes:
            raise ValueError("This ZIP mixes single-chat and bulk backup layouts.")
        prefixes = [""]
    if not prefixes:
        raise ValueError("Choose a ZIP created by Codex Local Chats Exporter.")

    entries = []
    seen = set()
    for prefix in prefixes:
        metadata_path = prefix + "chat.json"
        if names[prefix + "history.jsonl"] != 1 or names[metadata_path] > 1:
            raise ValueError("This ZIP contains conflicting copies of a chat.")
        if metadata_path in names:
            with archive.open(metadata_path) as source:
                data = source.read(8193)
            metadata = json_record(data)
            if not metadata or len(data) > 8192:
                raise ValueError("This ZIP contains invalid chat metadata.")
        elif not prefix and names["transcript.md"] == 1:
            with archive.open("transcript.md") as source:
                title = source.readline(4096).decode("utf-8", errors="replace").rstrip("\r\n")
                separator = source.readline(16).strip()
                label = source.readline(256).decode("utf-8", errors="replace").strip()
            if not title.startswith("# ") or separator or not (match := LEGACY_HEADER.fullmatch(label)):
                raise ValueError("This ZIP does not have a recognizable chat transcript.")
            metadata = {"id": match[2], "title": title[2:], "app": match[1], "archived": False}
        else:
            raise ValueError("This ZIP is missing chat metadata.")
        identifier = chat_id(metadata.get("id"))
        if identifier in seen or (prefix and prefix != f"chats/{identifier}/"):
            raise ValueError("This ZIP contains conflicting chat IDs.")
        seen.add(identifier)
        metadata["id"] = identifier
        entries.append((prefix + "history.jsonl", metadata))
    return entries


def encode_record(record: dict) -> bytes:
    return json.dumps(record, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"


def stage_rollout(
    archive: zipfile.ZipFile, history: str, metadata: dict, home: Path, staging: Path
) -> tuple[Path, Path, dict]:
    identifier = metadata["id"]
    header = None
    # Keep all retained messages but write one canonical header, so an exported fork
    # can be restored without any of the original rollout files.
    with tempfile.TemporaryFile(dir=staging) as body:
        with archive.open(history) as source:
            for line in source:
                if not line.strip():
                    continue
                record = json_record(line)
                payload = record.get("payload")
                if not isinstance(record.get("type"), str) or not isinstance(payload, dict):
                    raise ValueError(f"The saved history for “{clean_text(metadata.get('title'))}” is damaged.")
                if record["type"] == "session_meta":
                    if str(payload.get("id", "")).lower() == identifier:
                        header = record
                    continue
                record.pop("ordinal", None)
                if record["type"] == "event_msg" and payload.get("type") in ("item_started", "item_completed"):
                    payload["thread_id"] = identifier
                body.write(encode_record(record))

        if header is None:
            raise ValueError("The chat ID in the ZIP does not match its saved history.")
        meta = header["payload"]
        for key in (
            "history_base", "forked_from_id", "forked_from_ordinal_exclusive",
            "parent_thread_id", "subagent_history_start_ordinal",
        ):
            meta.pop(key, None)
        meta["session_id"] = identifier
        meta["id"] = identifier
        # A copied paginated rollout has no native SQLite projection. The legacy
        # format lets Codex load these records directly and index them itself.
        meta["history_mode"] = "legacy"
        header.pop("ordinal", None)
        archived = metadata.get("archived") is True
        backup = {
            "title": clean_text(metadata.get("title"))[:200] or "Untitled chat",
            "app": "Work" if metadata.get("app") == "Work" else "Codex",
            "updated_at": metadata.get("updated_at"),
        }
        header["chat_exporter"] = backup
        created = index_timestamp(meta.get("timestamp") or header.get("timestamp"))
        updated = index_timestamp(backup["updated_at"]) or created
        folder_time = datetime.fromtimestamp(created, timezone.utc) if created else datetime.now(timezone.utc)
        if not created:
            header["timestamp"] = meta["timestamp"] = folder_time.isoformat()
        directory = home / ("archived_sessions" if archived else "sessions")
        if not archived:
            directory = directory / folder_time.strftime("%Y/%m/%d")
        stamp = folder_time.strftime("%Y-%m-%dT%H-%M-%S")
        destination = directory / f"rollout-{stamp}-{identifier}.jsonl"
        temporary = staging / f"{identifier}.jsonl"
        with temporary.open("wb") as output:
            output.write(encode_record(header))
            body.seek(0)
            shutil.copyfileobj(body, output, length=1024 * 1024)
        if updated:
            os.utime(temporary, (updated, updated))
    info = {
        "id": identifier,
        "thread_name": backup["title"],
        "updated_at": datetime.fromtimestamp(updated, timezone.utc).isoformat() if updated else folder_time.isoformat(),
    }
    return temporary, destination, info


@contextmanager
def file_lock(path: Path, busy_message: str):
    with path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError(busy_message) from error
        yield


def existing_ids(home: Path) -> set[str]:
    # Include IDs from filenames even if their headers are currently unreadable.
    ids = {rollout.thread_id for rollout in scan_chats(home).segments.values()}
    for name in ("sessions", "archived_sessions"):
        for path in (home / name).rglob("rollout-*.jsonl*"):
            if match := ROLLOUT_ID.search(path.name):
                ids.add(match[1].lower())
    return ids


def install_rollouts(staged: dict[str, tuple[Path, Path, dict]], home: Path, result: ImportResult) -> None:
    if not staged:
        return
    # Imported titles use the same append-only index and lock as Codex itself.
    with file_lock(home / "session_index.jsonl.lock", "Codex is updating its chat list. Retry the import shortly."):
        names = []
        with (home / "session_index.jsonl").open("a+b") as index:
            try:
                for identifier, (temporary, destination, info) in staged.items():
                    try:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        if os.name == "nt":
                            temporary.rename(destination)
                        else:
                            os.link(temporary, destination)
                    except FileExistsError:
                        result.skipped += 1
                        continue
                    except OSError as error:
                        raise ValueError(
                            f"Imported {len(result.imported)} chats before a file could not be saved. "
                            f"{error} You can retry this ZIP."
                        ) from error
                    result.imported.append(identifier)
                    names.append(encode_record(info))
            finally:
                if names:
                    if index.tell():
                        index.seek(-1, os.SEEK_END)
                        if index.read(1) != b"\n":
                            index.write(b"\n")
                    index.write(b"".join(names))


def import_chats(source: Path, home: Path) -> ImportResult:
    try:
        with zipfile.ZipFile(source) as archive:
            entries = archive_entries(archive)
            home.mkdir(parents=True, exist_ok=True)
            busy = "Another import is in progress. Try again when it finishes."
            with file_lock(home / ".chat-exporter-import.lock", busy):
                with tempfile.TemporaryDirectory(prefix=".chat-import-", dir=home) as folder:
                    known = existing_ids(home)
                    staged = {}
                    result = ImportResult([], 0)
                    for history, metadata in entries:
                        identifier = metadata["id"]
                        if identifier in known:
                            result.skipped += 1
                        else:
                            staged[identifier] = stage_rollout(archive, history, metadata, home, Path(folder))
                    # Validate the whole ZIP before touching the session folders.
                    install_rollouts(staged, home, result)
                    return result
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as error:
        raise ValueError("This ZIP is damaged or uses an unsupported compression or encryption format.") from error
