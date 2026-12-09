import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import zstandard

from chat_import import import_chats
from chat_store import export_chats, scan_chats


BASE_ID = "019a8c08-c2f2-7d04-a71c-897c6233e712"
WORK_ID = "019a8c08-c2f2-7d04-a71c-897c6233e713"
PAGE_ID = "019a8c08-c2f2-7d04-a71c-897c6233e714"
TIME = "2026-11-16T11:00:00Z"


def record(kind, ordinal, **payload):
    return (json.dumps({"timestamp": TIME, "ordinal": ordinal, "type": kind, "payload": payload}) + "\n").encode()


def message(role, text, ordinal):
    return record("response_item", ordinal, type="message", role=role, content=[{"type": "input_text", "text": text}])


class BackupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.original = self.folder / "source"
        self.restored = self.folder / "destination"
        self.archive = self.folder / "backup.zip"
        active = self.original / "sessions" / "2026" / "11" / "16"
        archived = self.original / "archived_sessions"
        active.mkdir(parents=True)
        archived.mkdir()
        base = record("session_meta", 0, id=BASE_ID, originator="Codex Desktop", timestamp=TIME, history_mode="paginated")
        prefix = base + message("user", "Retained prompt", 1)
        (archived / f"rollout-2026-11-16T11-00-00-{BASE_ID}.jsonl.zst").write_bytes(
            zstandard.ZstdCompressor().compress(prefix + message("assistant", "Discarded future", 2))
        )
        (active / f"rollout-2026-11-16T11-01-00-{WORK_ID}_{PAGE_ID}.jsonl").write_bytes(
            record(
                "session_meta", 2, id=WORK_ID, originator="codex_work_desktop", timestamp=TIME,
                history_mode="paginated", history_base={"thread_id": BASE_ID, "end_byte_offset": len(prefix)},
            ) + message("assistant", "Work reply", 3)
        )
        index = {"id": WORK_ID, "thread_name": "Work project", "updated_at": TIME}
        (self.original / "session_index.jsonl").write_text(json.dumps(index) + "\n", encoding="utf-8")
        self.library = scan_chats(self.original)

    def test_bulk_restore_preserves_metadata_and_flattens_linked_history(self):
        export_chats(self.library.chats, self.library, self.archive)
        result = import_chats(self.archive, self.restored)
        self.assertCountEqual(result.imported, [BASE_ID, WORK_ID])
        restored = scan_chats(self.restored)
        chats = {chat.id: chat for chat in restored.chats}
        self.assertEqual(chats[WORK_ID].title, "Work project")
        self.assertEqual(chats[WORK_ID].app, "Work")
        self.assertTrue(chats[BASE_ID].rollout.archived)
        history = chats[WORK_ID].rollout.path.read_bytes()
        self.assertIn(b"Retained prompt", history)
        self.assertIn(b"Work reply", history)
        self.assertNotIn(b"Discarded future", history)
        records = [json.loads(line) for line in history.splitlines()]
        self.assertEqual(len(records), 3)
        self.assertTrue(all("ordinal" not in row for row in records))
        self.assertEqual(records[0]["payload"]["history_mode"], "legacy")
        self.assertNotIn("history_base", records[0]["payload"])
        self.assertEqual(import_chats(self.archive, self.restored).skipped, 2)
        self.assertEqual(chats[WORK_ID].rollout.path.read_bytes(), history)

    def test_v1_single_zip_restores_the_linked_chat(self):
        work = next(chat for chat in self.library.chats if chat.id == WORK_ID)
        export_chats([work], self.library, self.archive)
        legacy = self.folder / "v1.zip"
        with ZipFile(self.archive) as modern, ZipFile(legacy, "w") as old:
            old.writestr("history.jsonl", modern.read("history.jsonl"))
            old.writestr("transcript.md", modern.read("transcript.md"))
        self.assertEqual(import_chats(legacy, self.restored).imported, [WORK_ID])
        chat, = scan_chats(self.restored).chats
        self.assertEqual(chat.title, "Work project")
        self.assertIn(b"Retained prompt", chat.rollout.path.read_bytes())

    def test_damaged_bulk_zip_does_not_install_earlier_entries(self):
        good = self.folder / "good.zip"
        export_chats(self.library.chats, self.library, good)
        with ZipFile(good) as original, ZipFile(self.archive, "w") as modified:
            for entry in original.namelist():
                value = b'{"broken":true}\n' if entry == f"chats/{BASE_ID}/history.jsonl" else original.read(entry)
                modified.writestr(entry, value)
        with self.assertRaisesRegex(ValueError, "damaged"):
            import_chats(self.archive, self.restored)
        self.assertEqual(scan_chats(self.restored).chats, [])

    def test_unknown_or_unsafe_zip_members_are_never_extracted(self):
        with ZipFile(self.archive, "w") as archive:
            archive.writestr("../escaped.txt", "example")
            archive.writestr("history.jsonl", "{}")
        with self.assertRaises(ValueError):
            import_chats(self.archive, self.restored)
        self.assertFalse((self.folder / "escaped.txt").exists())


if __name__ == "__main__":
    unittest.main()
