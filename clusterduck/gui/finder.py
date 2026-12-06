"""A window that searches the computer for OpenRocket designs."""

from __future__ import annotations

import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, ttk

from ..files import default_search_folders, find_designs
from .jobs import ROOT
from .theme import dress
from .widgets import Table, px


class FinderDialog(tk.Toplevel):
    def __init__(self, master, on_import):
        super().__init__(master)
        self.title("Find OpenRocket designs")
        self.geometry(f"{px(self, 920)}x{px(self, 520)}")
        self.transient(master.winfo_toplevel())
        self.on_import = on_import
        self.found, self.shown = [], []
        self._stop = None
        self._queue = None

        top = ttk.Frame(self, padding=(10, 10, 10, 0))
        top.pack(fill="x")
        top.columnconfigure(1, weight=1)
        ttk.Label(top, text="Search in").grid(row=0, column=0, sticky="w", padx=(0, 8))
        folders = default_search_folders(ROOT)
        self.folder = tk.StringVar(value=folders[0] if folders else ROOT)
        box = ttk.Combobox(top, textvariable=self.folder, values=folders)
        box.grid(row=0, column=1, sticky="ew")
        box.bind("<<ComboboxSelected>>", lambda e: self.start())
        box.bind("<Return>", lambda e: self.start())
        ttk.Button(top, text="Browse…", command=self.browse).grid(row=0, column=2, padx=(8, 0))
        self.action = ttk.Button(top, text="Search", command=self.toggle)
        self.action.grid(row=0, column=3, padx=(8, 0))
        ttk.Label(top, text="Name contains").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.wanted = tk.StringVar()
        self.wanted.trace_add("write", lambda *a: self.refresh())
        entry = ttk.Entry(top, textvariable=self.wanted)
        entry.grid(row=1, column=1, sticky="ew", pady=(8, 0))

        self.table = Table(self, ("Design", "Folder", "Changed", "Size"),
                           (220, 430, 120, 80), height=14, sortable=True)
        self.table.pack(fill="both", expand=True, padx=10, pady=10)
        self.table.tree.bind("<Double-1>", self._double_click)
        self.table.tree.bind("<Return>", lambda e: self.accept())

        bottom = ttk.Frame(self, padding=(10, 0, 10, 10))
        bottom.pack(fill="x")
        self.status = ttk.Label(bottom, style="Muted.TLabel")
        self.status.pack(side="left")
        ttk.Button(bottom, text="Close", command=self.destroy).pack(side="right")
        ttk.Button(bottom, text="Import", command=self.accept).pack(side="right", padx=(0, 8))
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Destroy>", self._destroyed)
        entry.focus_set()
        dress(self)
        self.start()

    def browse(self):
        chosen = filedialog.askdirectory(parent=self, initialdir=self.folder.get() or ROOT)
        if chosen:
            self.folder.set(os.path.normpath(chosen))
            self.start()

    @property
    def searching(self):
        return self._stop is not None and not self._stop.is_set()

    def toggle(self):
        if self.searching:
            self._stop.set()
            self._finished("Stopped")
        else:
            self.start()

    def start(self):
        if self._stop is not None:
            self._stop.set()
        self.found = []
        self.refresh()
        folder = self.folder.get().strip()
        if not os.path.isdir(folder):
            self._stop = None
            self.status.configure(text="That folder does not exist")
            return
        self._stop, self._queue = threading.Event(), queue.Queue()
        threading.Thread(target=self._search, args=(folder, self._stop, self._queue),
                         daemon=True).start()
        self.action.configure(text="Stop")
        self.status.configure(text="Searching…")
        self._poll(self._stop)

    @staticmethod
    def _search(folder, stop, results):
        for design in find_designs(folder, stop.is_set):
            results.put(design)
        results.put(None)

    def _poll(self, stop):
        if stop is not self._stop or stop.is_set():
            return
        new, done = False, False
        while not self._queue.empty():
            item = self._queue.get()
            if item is None:
                done = True
            else:
                self.found.append(item)
                new = True
        if new:
            self.refresh()
        if done:
            stop.set()
            self._finished("Search finished")
        else:
            self.status.configure(text=f"Searching…  {len(self.found)} found")
            self.after(150, self._poll, stop)

    def _finished(self, word):
        count = len(self.found)
        self.action.configure(text="Search")
        self.status.configure(text=f"{word}: {count} design{'' if count == 1 else 's'} found")

    def refresh(self):
        chosen = self.table.selected() if hasattr(self, "table") else None
        keep = self.shown[chosen].path if chosen is not None and chosen < len(self.shown) else None
        if not hasattr(self, "table"):
            return
        text = self.wanted.get().strip().lower()
        self.shown = sorted((d for d in self.found if text in os.path.basename(d.path).lower()),
                            key=lambda d: d.modified, reverse=True)
        self.table.fill((os.path.basename(d.path), os.path.dirname(d.path),
                         time.strftime("%Y-%m-%d %H:%M", time.localtime(d.modified)),
                         f"{max(d.size / 1024, 1):.0f} kB") for d in self.shown)
        for i, design in enumerate(self.shown):
            if design.path == keep:
                self.table.select(i)

    def _double_click(self, event):
        if self.table.tree.identify_region(event.x, event.y) == "cell":
            self.accept()

    def accept(self):
        index = self.table.selected()
        if index is None and len(self.shown) == 1:
            index = 0
        if index is None:
            self.status.configure(text="Select a design in the list first")
            return
        path = self.shown[index].path
        self.destroy()
        self.on_import(path)

    def _destroyed(self, event):
        if event.widget is self and self._stop is not None:
            self._stop.set()
