"""The launch site window: search the sites, pick one, and add, change or delete them. And the
box with a Choose… button that opens it, for Set up and Recover.

Changes to the list are kept as they are made (sites_store.py), whether or not a site is then
picked.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from .. import community_sites, gridref, helptext, sites_store
from . import dialogs, share_dialog, theme
from .community_view import CommunityView, UpdatesDialog
from .dialogs import place
from .theme import M, S, XS, px
from .tooltip import attach
from .widgets import Table

HEADINGS = ("Site", "Latitude", "Longitude", "Grid ref", "Note")
WIDTHS = (250, 80, 80, 110, 280)
POSITION_HINT = "Latitude and longitude, such as 55.7266, -4.8116, or a grid reference, such as " \
                "NS 235 517."


class SiteDialog(tk.Toplevel):
    """result is the text picked: a site's name or one of the fixed choices, or None if the
    window was closed without picking."""

    def __init__(self, parent, fixed=(), current="", on_help=None):
        """fixed: (text, meaning) choices kept at the top of the list, whatever is searched for."""
        super().__init__(parent)
        self.fixed = list(fixed)
        self.result = None
        self.shown = []      # the sites in the list, under the fixed choices
        self.title("Launch site")
        self.transient(parent.winfo_toplevel())
        self.minsize(px(self, 620), px(self, 340))
        self.on_help = on_help
        self.listing = community_sites.kept()     # for the changes to sites got from it
        outer = ttk.Frame(self, padding=px(self, M))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)

        row = ttk.Frame(outer)
        row.grid(row=0, column=0, sticky="w", pady=(0, px(self, S)))
        self.view = tk.StringVar(value="mine")
        for text, value, key in (("My sites", "mine", "site_view_mine"),
                                 ("Community list", "community", "site_view_community")):
            button = ttk.Radiobutton(row, text=text, value=value, variable=self.view,
                                     command=self.switch)
            button.pack(side="left", padx=(0, px(self, M)))
            attach(helptext.SETTINGS[key], button)
        self.community = None       # made when first shown, so that nothing is fetched before

        body = self.mine = ttk.Frame(outer)
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        self.outer = outer

        self.update_line = ttk.Frame(outer)
        self.update_text = ttk.Label(self.update_line, style="Muted.TLabel")
        self.update_text.pack(side="left")
        button = ttk.Button(self.update_line, text="Update…", style="Inline.TButton",
                            command=self.update_sites)
        button.pack(side="left", padx=(px(self, S), 0))
        attach(helptext.SETTINGS["site_update"], button)

        row = ttk.Frame(body)
        row.grid(row=0, column=0, sticky="ew", pady=(0, px(self, S)))
        row.columnconfigure(1, weight=1)
        label = ttk.Label(row, text="Search")
        label.grid(row=0, column=0, padx=(0, px(self, S)))
        self.query = tk.StringVar()
        self.search_box = ttk.Entry(row, textvariable=self.query)
        self.search_box.grid(row=0, column=1, sticky="ew")
        attach(helptext.SETTINGS["site_search"], label, self.search_box)
        self.count = ttk.Label(row, style="Muted.TLabel")
        self.count.grid(row=0, column=2, padx=(px(self, S), 0))

        self.table = Table(body, HEADINGS, WIDTHS, height=13)
        self.table.grid(row=1, column=0, sticky="nsew")
        tree = self.table.tree
        tree.bind("<<TreeviewSelect>>", lambda e: self._update())
        tree.bind("<Double-1>", self._double)
        tree.bind("<Return>", lambda e: self.use())
        tree.bind("<Delete>", lambda e: self.delete())

        row = ttk.Frame(body)
        row.grid(row=2, column=0, sticky="ew", pady=(px(self, M), 0))
        self.add_button = ttk.Button(row, text="Add…", command=self.add)
        self.edit_button = ttk.Button(row, text="Edit…", command=self.edit)
        self.delete_button = ttk.Button(row, text="Delete", command=self.delete)
        self.restore_button = ttk.Button(row, text="Restore built-in sites", command=self.restore)
        self.share_button = ttk.Button(row, text="Share…", command=self.share)
        self.sent_button = ttk.Button(row, text="Shared sites…", command=self.shared_sites)
        for i, (button, key) in enumerate(((self.add_button, "site_add"),
                                           (self.edit_button, "site_edit"),
                                           (self.delete_button, "site_delete"),
                                           (self.restore_button, "site_restore"),
                                           (self.share_button, "site_share"),
                                           (self.sent_button, "site_shared"))):
            button.pack(side="left", padx=(px(self, S) if i else 0, 0))
            attach(helptext.SETTINGS[key], button)
        ttk.Button(row, text="Close", command=self.destroy).pack(side="right")
        self.use_button = ttk.Button(row, text="Use this site", style="Accent.TButton",
                                     command=self.use)
        self.use_button.pack(side="right", padx=px(self, S))
        if on_help:
            ttk.Button(row, text="Help", command=on_help).pack(side="right")

        self.search_box.bind("<Return>", lambda e: self.use())
        self.search_box.bind("<Down>", lambda e: self._step(1))
        self.search_box.bind("<Up>", lambda e: self._step(-1))
        self.bind("<Escape>", lambda e: self.destroy())
        self.query.trace_add("write", lambda *a: self.fill())
        self.fill(current)
        self.show_updates()
        self.search_box.focus_set()
        theme.repaint(self)
        theme.dress(self)

    # --- the list ------------------------------------------------------------

    def fill(self, select=None):
        """Show the sites that match, with the one named selected, else the one selected before,
        else the first match."""
        before = select or self.chosen()
        everything = sites_store.sites()
        self.shown = sites_store.search(self.query.get(), everything)
        rows = [(text, "", "", "", meaning) for text, meaning in self.fixed]
        for site in self.shown:
            rows.append((site.name, f"{site.latitude:.4f}", f"{site.longitude:.4f}",
                         gridref.grid_ref(*site.position, figures=6), self._note(site)))
        self.table.fill(rows)
        names = [row[0] for row in rows]
        searching = bool(self.query.get().strip())
        if before in names and not (searching and names.index(before) < len(self.fixed)):
            self.table.select(names.index(before))
        elif self.shown and (searching or not self.fixed):
            self.table.select(len(self.fixed))
        elif rows and not searching:
            self.table.select(0)
        self.count.configure(text=f"{len(self.shown)} of {len(everything)} sites" if searching
                             else f"{len(everything)} sites")
        self._update()

    @staticmethod
    def _note(site):
        kind = "Built in, changed" if site.changed else "Built in" if site.built_in else ""
        if community_sites.provenance(site):
            kind = "From the community list" + (", changed by you"
                                                if community_sites.edited(site) else "")
        return ". ".join(filter(None, (kind, site.note)))

    def chosen(self):
        """The text of the selected row, or None."""
        index = self.table.selected()
        return None if index is None else self.table.rows[index][0]

    def site(self):
        """The selected site, or None if a fixed choice or nothing is selected."""
        index = self.table.selected()
        return None if index is None or index < len(self.fixed) else \
            self.shown[index - len(self.fixed)]

    def _step(self, by):
        index = self.table.selected()
        index = 0 if index is None else min(max(index + by, 0), len(self.table.rows) - 1)
        self.table.select(index)
        return "break"

    def _update(self):
        self.use_button.state(["!disabled" if self.chosen() else "disabled"])
        for button in (self.edit_button, self.delete_button):
            button.state(["!disabled" if self.site() else "disabled"])
        self.restore_button.state(["!disabled" if sites_store.altered() else "disabled"])
        site = self.site()
        self.share_button.state(["!disabled" if site and share_dialog.shareable(site)
                                 else "disabled"])

    # --- the community list ---------------------------------------------------

    def switch(self):
        """Show the list the radio buttons say."""
        if self.view.get() == "community":
            if self.community is None:
                show_help = getattr(self._root(), "show_help", None)
                self.community = CommunityView(
                    self.outer, self.added, self.destroy,
                    (lambda: show_help("sharing")) if show_help else None)
                self.community.bind("<<ListChanged>>", lambda e: self._list_changed())
                theme.repaint(self)
            self.mine.grid_remove()
            self.community.grid(row=1, column=0, sticky="nsew")
            self.community.start()
        else:
            if self.community is not None:
                self.community.grid_remove()
            self.mine.grid()
            self.fill()
            self.search_box.focus_set()

    def _list_changed(self):
        self.listing = self.community.listing
        self.show_updates()

    def added(self, name):
        """Show a site just got from the community list, among one's own."""
        self.view.set("mine")
        self.query.set("")
        self.switch()
        self.fill(name)
        self.show_updates()

    def show_updates(self):
        count = len(community_sites.updates(self.listing)) if self.listing else 0
        if count:
            self.update_text.configure(
                text=f"{count} of your sites from the community list "
                     f"{'has' if count == 1 else 'have'} changed there.")
            self.update_line.grid(row=2, column=0, sticky="w", pady=(px(self, S), 0))
        else:
            self.update_line.grid_remove()

    def update_sites(self):
        if not self.listing:
            return
        window = UpdatesDialog(self, self.listing)
        dialogs.modal(window)
        if window.changed:
            self.fill()
        self.show_updates()

    def share(self):
        site = self.site()
        if site is None or not share_dialog.shareable(site):
            return
        wanted = community_sites.provenance(site) or site.built_in
        if wanted and share_dialog.listed_entry(site, self.listing) is None:
            # it may be a change to a listed site: the list is needed to say which
            self.share_button.state(["disabled"])
            dialogs.run(self, community_sites.fetch, lambda o, v: self._share(site, o, v))
        else:
            self._open_share(site)

    def _share(self, site, outcome, value):
        if outcome == "done":
            self.listing = value
        self._update()
        self._open_share(site)

    def _open_share(self, site):
        dialogs.modal(share_dialog.ShareDialog(self, site, self.listing))

    def shared_sites(self):
        dialogs.modal(share_dialog.SentDialog(self))

    # --- what the buttons do -------------------------------------------------

    def _double(self, event):
        if self.table.tree.identify_row(event.y):  # not the headings
            self.use()

    def use(self):
        if self.chosen():
            self.result = self.chosen()
            self.destroy()

    def _edited(self, editor):
        """The site from the window that edits one, kept and shown in the list."""
        site = editor.wait()
        self.grab_set()
        if site is None:
            return
        if self._keep(lambda: sites_store.save(site)):
            self.query.set("")  # so that it is in view
            self.fill(site.name)

    def add(self):
        self._edited(SiteEditor(self))

    def edit(self):
        if self.site():
            self._edited(SiteEditor(self, self.site()))

    def delete(self):
        site = self.site()
        if site is None:
            return
        back = ("It is a built-in site: Restore built-in sites brings it back." if site.built_in
                else "This cannot be undone.")
        if messagebox.askyesno("Delete this site?", f"Delete {site.name}?\n\n{back}",
                               icon="warning", default="no", parent=self):
            if self._keep(lambda: sites_store.delete(site.key)):
                self.fill()

    def restore(self):
        count = sites_store.altered()
        if count and messagebox.askyesno(
                "Restore built-in sites?",
                f"Put {'the built-in site' if count == 1 else f'the {count} built-in sites'} you "
                "changed or deleted back as they came? Sites you added stay.", parent=self):
            if self._keep(sites_store.restore):
                self.fill()

    def _keep(self, action):
        try:
            action()
        except OSError as exc:
            messagebox.showerror("The sites could not be saved", str(exc), parent=self)
            return False
        return True

    def wait(self):
        """Show it over the window and return the result."""
        place(self, self.master)
        self.grab_set()
        self.wait_window()
        return self.result


class SiteEditor(tk.Toplevel):
    """Type or change a site. result is the Site, or None if it was cancelled."""

    def __init__(self, parent, site=None):
        super().__init__(parent)
        self.site, self.result = site, None
        self.title("Edit site" if site else "Add a site")
        self.transient(parent)
        self.resizable(False, False)
        self.name = tk.StringVar(value=site.name if site else "")
        self.where = tk.StringVar(
            value=f"{site.latitude:.6f}, {site.longitude:.6f}" if site else "")
        self.note = tk.StringVar(value=site.note if site else "")
        body = ttk.Frame(self, padding=px(self, M))
        body.pack(fill="both", expand=True)
        self.boxes = {}
        for row, (key, text, variable) in enumerate((("site_name", "Name", self.name),
                                                     ("site_where", "Position", self.where),
                                                     ("site_note", "Note", self.note))):
            label = ttk.Label(body, text=text)
            label.grid(row=row * 2, column=0, sticky="w", pady=px(self, XS))
            box = self.boxes[key] = ttk.Entry(body, textvariable=variable, width=52)
            box.grid(row=row * 2, column=1, sticky="ew", padx=(px(self, S), 0), pady=px(self, XS))
            attach(helptext.SETTINGS[key], label, box)
        self.read = ttk.Label(body, style="Muted.TLabel", justify="left", wraplength=px(self, 400))
        self.read.grid(row=3, column=1, sticky="w", padx=(px(self, S), 0))
        self.error = ttk.Label(body, style="Error.TLabel", justify="left", wraplength=px(self, 460))
        self.error.grid(row=6, column=0, columnspan=2, sticky="w", pady=(px(self, XS), 0))
        row = ttk.Frame(body)
        row.grid(row=7, column=0, columnspan=2, sticky="e", pady=(px(self, S), 0))
        ttk.Button(row, text="Save", style="Accent.TButton", command=self.accept).pack(side="left")
        ttk.Button(row, text="Cancel", command=self.destroy).pack(side="left", padx=(px(self, S), 0))
        self.bind("<Return>", lambda e: self.accept())
        self.bind("<Escape>", lambda e: self.destroy())
        self.where.trace_add("write", lambda *a: self._show())
        self._show()
        self.boxes["site_name"].focus_set()
        theme.repaint(self)
        theme.dress(self)

    def _show(self):
        """Say under the box where the typed position is, in the other form."""
        try:
            latitude, longitude = gridref.parse(self.where.get())
        except ValueError:
            self.read.configure(text=POSITION_HINT)
            return
        words = f"{latitude:.5f}, {longitude:.5f}"
        reference = gridref.grid_ref(latitude, longitude)
        self.read.configure(text=f"{words}, grid reference {reference}" if reference else words)

    def accept(self):
        where = self.where.get()
        try:
            self.result = sites_store.check(self.name.get(), where, self.note.get(),
                                            self.site.key if self.site else None)
        except ValueError as exc:
            self.error.configure(text=str(exc))
            return
        self.destroy()

    def wait(self):
        place(self, self.master)
        self.grab_set()
        self.wait_window()
        return self.result


class SiteBox(ttk.Frame):
    """The site chosen, with a Choose… button that opens the window. Without typing, the box only
    shows it."""

    def __init__(self, master, fixed, typing=False, width=30, on_pick=None, on_close=None,
                 on_help=None):
        """on_pick is called when a site is picked, on_close when the window has closed."""
        super().__init__(master)
        self.fixed, self.on_pick, self.on_close, self.on_help = fixed, on_pick, on_close, on_help
        self.text = tk.StringVar(value=fixed[0][0])
        self.entry = ttk.Entry(self, textvariable=self.text, width=width,
                               state="normal" if typing else "readonly")
        self.entry.pack(side="left")
        self.button = ttk.Button(self, text="Choose…", style="Inline.TButton", command=self.choose)
        self.button.pack(side="left", padx=(px(self, XS), 0))
        if not typing:
            self.entry.bind("<Button-1>", lambda e: self.choose())

    def get(self):
        return self.text.get()

    def set(self, text):
        self.text.set(text)

    def focus_set(self):
        self.button.focus_set()

    def choose(self):
        """Open the window. A site that was in use and is changed there stays in use, changed."""
        before = sites_store.named(self.get())
        picked = SiteDialog(self, self.fixed, self.get(), self.on_help).wait()
        if picked is None:
            picked = self._followed(before)
        if picked is not None:
            self.set(picked)
            if self.on_pick:
                self.on_pick()
        if self.on_close:
            self.on_close()
        self.button.focus_set()

    def _followed(self, before):
        """What to show in place of a site changed while the window was open, or None to leave
        things as they are. One deleted leaves its position, in a box that can be typed in."""
        if before is None:
            return None
        now = sites_store.get(before.key)
        if now is None:
            typed = str(self.entry.cget("state")) == "normal"
            return f"{before.latitude:.6f}, {before.longitude:.6f}" if typed else None
        return now.name if (now.name, now.position) != (before.name, before.position) else None
