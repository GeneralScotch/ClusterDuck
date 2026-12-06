"""The Help window: a list of topics, a search box and the page of the chosen topic.

Pages are the small markdown subset described in helptext.py, drawn into a Text widget so they
follow light and dark mode.
"""

from __future__ import annotations

import re
import tkinter as tk
import webbrowser
from tkinter import font as tkfont
from tkinter import ttk

from .. import helptext
from . import theme
from .theme import px

INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*\s][^*]*\*|`[^`]+`|\[[^\]]+\]\([^)]+\))")
NUMBERED = re.compile(r"(\d+)\.\s+(.*)")


def plain(text):
    """Lower case letters and digits only, so "Monte Carlo" and "monte-carlo" match."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


class HelpWindow(tk.Toplevel):
    def __init__(self, app, topic="start"):
        super().__init__(app)
        self.app = app
        self.title("ClusterDuck - Help")
        self.transient(app)
        width, height = px(self, 920), px(self, 640)
        self.geometry(f"{min(width, app.winfo_screenwidth() - 40)}x"
                      f"{min(height, app.winfo_screenheight() - 80)}"
                      f"+{app.winfo_rootx() + px(self, 40)}+{app.winfo_rooty() + px(self, 40)}")
        self.minsize(px(self, 560), px(self, 360))
        self.pages = {name: helptext.page(name) for name in helptext.topic_ids()}
        self.history = []
        self.topic = None
        self.anchors = {}
        self.links = []     # a tag for each link on the page shown
        # a window opened over a modal one (the Weather window) must be usable too
        self._behind = app.grab_current()
        if self._behind is not None:
            self.grab_set()

        base = tkfont.nametofont("TkDefaultFont", root=self).actual()
        self.fonts = {}
        for name, options in (("bold", dict(weight="bold")), ("italic", dict(slant="italic")),
                              ("bolditalic", dict(weight="bold", slant="italic"))):
            self.fonts[name] = tkfont.Font(root=self, **dict(base, **options))
        self.fonts["code"] = tkfont.Font(root=self, **dict(tkfont.nametofont(
            "TkFixedFont", root=self).actual(), size=base["size"]))

        side = ttk.Frame(self, padding=(px(self, 8), px(self, 8), 0, px(self, 8)))
        side.pack(side="left", fill="y")
        self.query = tk.StringVar()
        search = ttk.Entry(side, textvariable=self.query, width=24)
        search.pack(fill="x")
        ttk.Label(side, text="Search the help", style="Muted.TLabel").pack(anchor="w")
        self.names = tk.StringVar()
        self.list = tk.Listbox(side, listvariable=self.names, exportselection=False,
                               activestyle="none", width=24, height=14, relief="flat",
                               highlightthickness=1, borderwidth=0)
        theme.paint(self.list, background="surface", foreground="text", selectbackground="select",
                    selectforeground="select_text", highlightbackground="border",
                    highlightcolor="border")
        self.list.pack(fill="both", expand=True, pady=(px(self, 8), 0))
        self.list.bind("<<ListboxSelect>>", self._picked)

        body = ttk.Frame(self, padding=px(self, 8))
        body.pack(side="left", fill="both", expand=True)
        bar = ttk.Frame(body)
        bar.pack(fill="x", pady=(0, px(self, 6)))
        self.back_button = ttk.Button(bar, text="‹ Back", command=self.back, state="disabled")
        self.back_button.pack(side="left")
        ttk.Button(bar, text="Close", command=self.close).pack(side="right")
        holder = ttk.Frame(body)
        holder.pack(fill="both", expand=True)
        self.text = tk.Text(holder, wrap="word", relief="flat", borderwidth=0,
                            font="TkDefaultFont",
                            highlightthickness=1, padx=px(self, 16), pady=px(self, 10),
                            spacing3=px(self, 4), cursor="arrow", state="disabled")
        scroll = ttk.Scrollbar(holder, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        self.text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self._tags()

        self.visible = list(helptext.topic_ids())
        self.query.trace_add("write", lambda *a: self.filter())
        self.bind("<Escape>", lambda e: self.close())
        self.bind("<Alt-Left>", lambda e: self.back())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.fill_list()
        theme.dress(self)
        self.show(topic)
        search.focus_set()

    # --- look ----------------------------------------------------------------

    def _tags(self):
        text, c = self.text, theme.DARK if theme.is_dark(self) else theme.LIGHT
        theme.paint(text, background="surface", foreground="text", selectbackground="select",
                    selectforeground="select_text", highlightbackground="border",
                    highlightcolor="border", insertbackground="surface")
        root = self._root()
        text.tag_configure("h1", font=root.title_font, spacing1=px(self, 2), spacing3=px(self, 8))
        text.tag_configure("h2", font=root.heading_font, spacing1=px(self, 14),
                           spacing3=px(self, 4))
        text.tag_configure("h3", font=self.fonts["bold"], spacing1=px(self, 10),
                           foreground=c["muted"])
        text.tag_configure("bold", font=self.fonts["bold"])
        text.tag_configure("italic", font=self.fonts["italic"])
        text.tag_configure("code", font=self.fonts["code"], background=c["button"])
        text.tag_configure("link", foreground=c["link"], underline=True)
        text.tag_configure("match", background=c["warning_bg"], foreground=c["warning"])
        indent = px(self, 22)
        text.tag_configure("item", lmargin1=px(self, 8), lmargin2=indent,
                           tabs=(indent,), spacing3=px(self, 3))

    def theme_changed(self):
        """Called when the mode changes: the tag colours are fixed numbers, so set them again."""
        self._tags()

    # --- the list of topics --------------------------------------------------

    def fill_list(self):
        self.names.set([helptext.TITLES[name] for name in self.visible])
        if self.topic in self.visible:
            self.list.selection_clear(0, "end")
            index = self.visible.index(self.topic)
            self.list.selection_set(index)
            self.list.see(index)

    def filter(self):
        """Keep the topics that mention every word typed."""
        words = self.query.get().lower().split()
        self.visible = [name for name in helptext.topic_ids()
                        if all(w in (helptext.TITLES[name] + " " + self.pages[name]).lower()
                               for w in words)]
        self.fill_list()
        if self.visible and self.topic not in self.visible:
            self.show(self.visible[0], remember=False)
        elif self.topic:
            self.show(self.topic, remember=False)
        if not self.visible:
            self._write(f"No topic mentions \"{self.query.get().strip()}\".", [])

    def _picked(self, event=None):
        chosen = self.list.curselection()
        if chosen and self.visible[chosen[0]] != self.topic:
            self.show(self.visible[chosen[0]])

    # --- showing a page ------------------------------------------------------

    def show(self, topic, anchor="", remember=True):
        if topic not in self.pages:
            return
        if remember and self.topic and self.topic != topic:
            self.history.append(self.topic)
        self.topic = topic
        self.back_button.configure(state="normal" if self.history else "disabled")
        self.fill_list()
        words = self.query.get().lower().split()
        self._write(self.pages[topic], words)
        target = self.anchors.get(plain(anchor)) if anchor else None
        self.text.yview_moveto(0)
        if target:
            self.text.see(target)
            self.text.yview(target)

    def back(self):
        if self.history:
            topic = self.history.pop()
            self.show(topic, remember=False)

    def _write(self, markdown, words):
        text = self.text
        text.configure(state="normal")
        text.delete("1.0", "end")
        self.anchors = {}
        if self.links:
            text.tag_delete(*self.links)
            self.links = []
        paragraph = []

        def flush():
            if paragraph:
                self._inline(" ".join(paragraph))
                text.insert("end", "\n")
                paragraph.clear()

        for line in markdown.splitlines():
            stripped = line.strip()
            heading = re.match(r"(#{1,3})\s+(.*)", stripped)
            numbered = NUMBERED.fullmatch(stripped)
            if not stripped:
                flush()
            elif heading:
                flush()
                level = len(heading.group(1))
                self.anchors.setdefault(plain(heading.group(2)), text.index("end-1c"))
                text.insert("end", heading.group(2) + "\n", f"h{level}")
            elif stripped.startswith("- ") or numbered:
                flush()
                mark = "•" if not numbered else numbered.group(1) + "."
                text.insert("end", f"{mark}\t", "item")
                start = text.index("end-1c")
                self._inline(stripped[2:] if not numbered else numbered.group(2))
                text.tag_add("item", start, "end-1c")
                text.insert("end", "\n", "item")
            else:
                paragraph.append(stripped)
        flush()
        for word in words:
            start = "1.0"
            while True:
                found = text.search(word, start, "end", nocase=True)
                if not found:
                    break
                start = f"{found}+{len(word)}c"
                text.tag_add("match", found, start)
        text.configure(state="disabled")

    def _inline(self, content):
        text = self.text
        for part in INLINE.split(content):
            if not part:
                continue
            if part.startswith("**") and part.endswith("**") and len(part) > 4:
                text.insert("end", part[2:-2], "bold")
            elif part.startswith("`") and part.endswith("`"):
                text.insert("end", part[1:-1], "code")
            elif part.startswith("[") and "](" in part:
                label, target = part[1:-1].split("](", 1)
                self._link(label, target)
            elif part.startswith("*") and part.endswith("*") and len(part) > 2:
                text.insert("end", part[1:-1], "italic")
            else:
                text.insert("end", part)

    def _link(self, label, target):
        tag = f"link{len(self.links)}"
        self.links.append(tag)
        self.text.insert("end", label, ("link", tag))
        self.text.tag_bind(tag, "<Enter>", lambda e: self.text.configure(cursor="hand2"))
        self.text.tag_bind(tag, "<Leave>", lambda e: self.text.configure(cursor="arrow"))
        self.text.tag_bind(tag, "<Button-1>", lambda e: self.follow(target))

    def follow(self, target):
        if target.startswith("help:"):
            topic, _, anchor = target[5:].partition("#")
            self.show(topic, anchor)
        else:
            webbrowser.open(target)

    def close(self):
        if self._behind is not None:
            self.grab_release()
            try:
                self._behind.grab_set()
            except tk.TclError:
                pass
        self.app.help_window = None
        self.destroy()
