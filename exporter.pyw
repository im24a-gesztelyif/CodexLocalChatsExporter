from __future__ import annotations

import tkinter as tk
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from tkinter import filedialog, messagebox, ttk

from chat_import import import_chats
from chat_store import Library, codex_home, export_chats, scan_chats


class Exporter:
    def __init__(self, window: tk.Tk):
        self.window = window
        self.home = codex_home()
        self.library = Library([], {}, 0)
        self.visible = []
        self.query = tk.StringVar()
        self.status = tk.StringVar()
        self.busy = False

        window.title("Codex Local Chats Exporter")
        window.geometry("850x520")
        window.minsize(560, 320)
        ttk.Style(window).configure("Treeview", rowheight=28)

        frame = ttk.Frame(window, padding=18)
        frame.pack(fill="both", expand=True)
        toolbar = ttk.Frame(frame)
        toolbar.pack(fill="x", pady=(0, 12))
        ttk.Label(toolbar, text="Search").pack(side="left", padx=(0, 8))
        search = ttk.Entry(toolbar, textvariable=self.query)
        search.pack(side="left", fill="x", expand=True)
        self.refresh_button = ttk.Button(toolbar, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="left", padx=(8, 0))

        table = ttk.Frame(frame)
        table.pack(fill="both", expand=True)
        self.chats = ttk.Treeview(
            table, columns=("title", "app", "updated", "state"), show="headings", selectmode="extended"
        )
        for key, heading, width in (
            ("title", "Chat", 420), ("app", "App", 70), ("updated", "Updated", 140), ("state", "State", 80)
        ):
            self.chats.heading(key, text=heading)
            self.chats.column(key, width=width, minwidth=50, stretch=(key == "title"))
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=self.chats.yview)
        self.chats.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.chats.pack(side="left", fill="both", expand=True)

        footer = ttk.Frame(frame)
        footer.pack(fill="x", pady=(12, 0))
        self.import_button = ttk.Button(footer, text="Import ZIP…", command=self.import_zip)
        self.import_button.pack(side="right", padx=(8, 0))
        self.export_all_button = ttk.Button(footer, text="Export All…", command=self.export_all)
        self.export_all_button.pack(side="right", padx=(8, 0))
        self.export_button = ttk.Button(footer, text="Export Selected…", command=self.export_selected)
        self.export_button.pack(side="right", padx=(8, 0))
        ttk.Label(footer, textvariable=self.status, wraplength=240).pack(side="left", fill="x")

        self.query.trace_add("write", lambda *_: self.show_chats())
        self.chats.bind("<<TreeviewSelect>>", lambda _: self.update_buttons())
        self.chats.bind("<Return>", lambda _: self.export_selected())
        self.chats.bind("<Control-a>", self.select_visible)
        window.bind("<Control-f>", lambda _: search.focus_set())
        window.bind("<F5>", lambda _: self.refresh())
        search.focus_set()
        self.refresh()

    def update_buttons(self):
        self.refresh_button.configure(state="disabled" if self.busy else "normal")
        self.import_button.configure(state="disabled" if self.busy else "normal")
        has_chats = not self.busy and bool(self.library.chats)
        self.export_all_button.configure(state="normal" if has_chats else "disabled")
        enabled = not self.busy and bool(self.chats.selection())
        self.export_button.configure(state="normal" if enabled else "disabled")

    def run_job(self, task, on_success, label):
        self.busy = True
        self.status.set(label)
        self.update_buttons()
        result = Queue()

        def worker():
            try:
                result.put((True, task()))
            except Exception as error:
                result.put((False, error))

        def finished():
            try:
                success, value = result.get_nowait()
            except Empty:
                self.window.after(50, finished)
                return
            self.busy = False
            self.update_buttons()
            if success:
                on_success(value)
            else:
                self.status.set("The operation could not be completed.")
                messagebox.showerror("Codex Local Chats Exporter", str(value), parent=self.window)

        Thread(target=worker).start()
        self.window.after(50, finished)

    def refresh(self):
        if self.busy:
            return

        def loaded(library):
            self.library = library
            self.show_chats()

        self.run_job(lambda: scan_chats(self.home), loaded, "Scanning local chats…")

    def show_chats(self):
        selected = self.chats.selection()
        query = self.query.get().strip().casefold()
        self.visible = [
            chat for chat in self.library.chats
            if query in f"{chat.title} {chat.app} {chat.id}".casefold()
        ]
        self.chats.delete(*self.chats.get_children())
        for chat in self.visible:
            updated = datetime.fromtimestamp(chat.updated).strftime("%Y-%m-%d %H:%M")
            state = "Archived" if chat.rollout.archived else "Active"
            self.chats.insert("", "end", iid=chat.id, values=(chat.title, chat.app, updated, state))
        selected = [identifier for identifier in selected if self.chats.exists(identifier)]
        if selected:
            self.chats.selection_set(selected)
        elif self.visible:
            self.chats.selection_set(self.visible[0].id)
        if not self.busy:
            if self.library.chats:
                count = len(self.visible)
                status = f"{count} of {len(self.library.chats)} chats" if query else f"{count} local chats"
            else:
                status = f"No saved chats found in {self.home}"
            if self.library.skipped:
                status += f" · {self.library.skipped} unreadable files"
            self.status.set(status)
        self.update_buttons()

    def select_visible(self, _event):
        self.chats.selection_set(self.chats.get_children())
        return "break"

    def export_selected(self):
        selected = set(self.chats.selection())
        self.save_chats([chat for chat in self.visible if chat.id in selected])

    def export_all(self):
        self.save_chats(self.library.chats)

    def save_chats(self, chats):
        if self.busy or not chats:
            return
        count = len(chats)
        filename = filedialog.asksaveasfilename(
            parent=self.window,
            title=f"Export {count} chat" + ("s" if count != 1 else ""),
            initialfile=chats[0].filename if count == 1 else "Codex and Work chats.zip",
            defaultextension=".zip",
            filetypes=[("ZIP archives", "*.zip")],
        )
        if not filename:
            return
        destination = Path(filename)
        library = self.library

        def saved(_):
            self.status.set(f"Saved {count} chat" + ("s" if count != 1 else ""))
            messagebox.showinfo("Export complete", f"Saved to\n{destination}", parent=self.window)

        self.run_job(lambda: export_chats(chats, library, destination), saved, "Exporting chats…")

    def import_zip(self):
        if self.busy:
            return
        filename = filedialog.askopenfilename(
            parent=self.window, title="Import a chat backup", filetypes=[("ZIP archives", "*.zip")]
        )
        if not filename:
            return

        def restore():
            result = import_chats(Path(filename), self.home)
            return result, scan_chats(self.home)

        def restored(value):
            result, self.library = value
            if result.imported:
                self.query.set("")
            self.show_chats()
            imported = [identifier for identifier in result.imported if self.chats.exists(identifier)]
            if imported:
                self.chats.selection_set(imported)
                self.chats.see(imported[0])
            summary = f"Imported {len(result.imported)} chat" + ("s" if len(result.imported) != 1 else "")
            if result.skipped:
                summary += f" · {result.skipped} already present"
            self.status.set(summary)
            messagebox.showinfo("Import complete", summary, parent=self.window)

        self.run_job(restore, restored, "Importing chats…")


if __name__ == "__main__":
    root = tk.Tk()
    Exporter(root)
    root.mainloop()
