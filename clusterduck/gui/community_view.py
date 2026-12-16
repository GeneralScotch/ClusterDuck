"""The community list in the Launch site window: search the sites other people have shared, add
one to your own list, and bring your copies up to date (community_sites.py)."""

from __future__ import annotations

import datetime
import tkinter as tk
from tkinter import messagebox, ttk

from .. import community_sites, gridref, helptext, sites_store
from . import dialogs
from .theme import M, S, XS, px
from .tooltip import attach
from .widgets import Table

HEADINGS = ("Site", "Country", "Distance", "Latitude", "Longitude", "Checked", "Note")
WIDTHS = (230, 60, 75, 75, 80, 85, 260)
ANY_COUNTRY, ANY_DISTANCE = "Any", "Any distance"
DISTANCES = (ANY_DISTANCE, "25 km", "50 km", "100 km", "200 km", "500 km", "1000 km")
NOTICE = ("Shared by users and checked by the maintainer, but not measured by ClusterDuck. "
          "Check the position, and your permission to fly, with the club or landowner.")


def age(fetched, now=None):
    """How long ago the list was fetched, in words."""
    if fetched is None:
        return "No list yet."
    now = now or datetime.datetime.now(datetime.timezone.utc)
    seconds = max(0, (now - fetched).total_seconds())
    for size, word in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = int(seconds // size)
            return f"List fetched {count} {word}{'s' if count > 1 else ''} ago."
    return "List fetched just now."


def near_position(text):
    """The position "near" means: a position, a grid reference or the name of one of the user's
    sites. None if nothing is typed; raises ValueError if it is none of these."""
    if not text.strip():
        return None
    site = sites_store.named(text)
    if site:
        return site.position
    try:
        return gridref.parse(text)
    except ValueError:
        found = sites_store.search(text)
        if len(found) == 1:
            return found[0].position
        raise ValueError("Type a position, a grid reference or the name of one of your "
                         "sites.") from None


class CommunityView(ttk.Frame):
    """on_added(name) is called when a site has been added to the user's list."""

    def __init__(self, master, on_added, on_close, on_help=None):
        super().__init__(master)
        self.on_added = on_added
        self.listing = community_sites.kept() or community_sites.Listing([])
        self.shown = []             # [(entry, km or None)]
        self.busy = False
        self.started = False
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        row = ttk.Frame(self)
        row.grid(row=0, column=0, sticky="ew", pady=(0, px(self, XS)))
        row.columnconfigure(1, weight=1)
        label = ttk.Label(row, text="Search")
        label.grid(row=0, column=0, padx=(0, px(self, S)))
        self.query = tk.StringVar()
        self.search_box = ttk.Entry(row, textvariable=self.query)
        self.search_box.grid(row=0, column=1, sticky="ew")
        attach(helptext.SETTINGS["community_search"], label, self.search_box)
        label = ttk.Label(row, text="Country")
        label.grid(row=0, column=2, padx=(px(self, M), px(self, S)))
        self.country = tk.StringVar(value=ANY_COUNTRY)
        self.country_box = ttk.Combobox(row, textvariable=self.country, state="readonly", width=6)
        self.country_box.grid(row=0, column=3)
        attach(helptext.SETTINGS["community_country"], label, self.country_box)
        self.count = ttk.Label(row, style="Muted.TLabel")
        self.count.grid(row=0, column=4, padx=(px(self, S), 0))

        row = ttk.Frame(self)
        row.grid(row=1, column=0, sticky="ew", pady=(0, px(self, S)))
        row.columnconfigure(1, weight=1)
        label = ttk.Label(row, text="Near")
        label.grid(row=0, column=0, padx=(0, px(self, S)))
        self.near = tk.StringVar()
        near_box = ttk.Entry(row, textvariable=self.near)
        near_box.grid(row=0, column=1, sticky="ew")
        attach(helptext.SETTINGS["community_near"], label, near_box)
        label = ttk.Label(row, text="Within")
        label.grid(row=0, column=2, padx=(px(self, M), px(self, S)))
        self.within = tk.StringVar(value=ANY_DISTANCE)
        within_box = ttk.Combobox(row, textvariable=self.within, values=DISTANCES,
                                  state="readonly", width=13)
        within_box.grid(row=0, column=3)
        attach(helptext.SETTINGS["community_within"], label, within_box)

        self.table = Table(self, HEADINGS, WIDTHS, height=11)
        self.table.grid(row=2, column=0, sticky="nsew")
        tree = self.table.tree
        tree.bind("<<TreeviewSelect>>", lambda e: self._update())
        tree.bind("<Double-1>", self._double)
        tree.bind("<Return>", lambda e: self.open_details())

        self.status = ttk.Label(self, style="Muted.TLabel", justify="left",
                                wraplength=px(self, 760))
        self.status.grid(row=3, column=0, sticky="w", pady=(px(self, XS), 0))
        notice = ttk.Label(self, text=NOTICE, style="Muted.TLabel", justify="left",
                           wraplength=px(self, 760))
        notice.grid(row=4, column=0, sticky="w")

        row = ttk.Frame(self)
        row.grid(row=5, column=0, sticky="ew", pady=(px(self, M), 0))
        self.add_button = ttk.Button(row, text="Add to my list…", style="Accent.TButton",
                                     command=self.open_details)
        self.add_button.pack(side="left")
        self.refresh_button = ttk.Button(row, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="left", padx=(px(self, S), 0))
        attach(helptext.SETTINGS["community_add"], self.add_button)
        attach(helptext.SETTINGS["community_refresh"], self.refresh_button)
        ttk.Button(row, text="Close", command=on_close).pack(side="right")
        if on_help:
            ttk.Button(row, text="Help", command=on_help).pack(side="right", padx=px(self, S))

        for variable in (self.query, self.country, self.near, self.within):
            variable.trace_add("write", lambda *a: self.fill())
        self.search_box.bind("<Return>", lambda e: self.open_details())
        self.fill()

    # --- the list ------------------------------------------------------------

    def start(self):
        """Fetch the list the first time the view is shown, unless the kept one is new enough."""
        if not self.started:
            self.started = True
            self._fetch(False)
        self.search_box.focus_set()

    def refresh(self):
        self._fetch(True)

    def _fetch(self, refresh):
        if self.busy:
            return
        self.busy = True
        self.refresh_button.state(["disabled"])
        self.status.configure(text="Fetching the community list…")
        dialogs.run(self, lambda: community_sites.fetch(refresh), self._fetched)

    def _fetched(self, outcome, value):
        self.busy = False
        self.refresh_button.state(["!disabled"])
        if outcome == "done":
            self.listing = value
        else:
            self.listing.problem = value
        self.fill()
        self.event_generate("<<ListChanged>>")

    def fill(self):
        before = self.entry()
        sites = self.listing.sites
        codes = community_sites.countries(sites)
        self.country_box.configure(values=[ANY_COUNTRY, *codes])
        problem = ""
        try:
            near = near_position(self.near.get())
        except ValueError as exc:
            near, problem = None, str(exc)
        within = None if self.within.get() == ANY_DISTANCE else float(self.within.get().split()[0])
        country = self.country.get()
        self.shown = community_sites.search(
            sites, self.query.get(), near, within, None if country == ANY_COUNTRY else country)
        rows = []
        mine = sites_store.sites()
        for entry, km in self.shown:
            have = community_sites.mine(entry, mine)
            note = entry.note
            if have:
                note = f"In your list. {note}".strip()
            rows.append((entry.name, entry.country, "" if km is None else f"{km:.0f} km",
                         f"{entry.latitude:.4f}", f"{entry.longitude:.4f}", entry.checked, note))
        self.table.fill(rows)
        keys = [entry.key for entry, _ in self.shown]
        if before and before.key in keys:
            self.table.select(keys.index(before.key))
        elif keys:
            self.table.select(0)
        total = sum(not e.closed for e in sites)
        self.count.configure(text=f"{len(self.shown)} of {total}" if len(self.shown) != total
                             else f"{total} sites")
        words = [age(self.listing.fetched)]
        if self.listing.skipped:
            words.append(f"{self.listing.skipped} entries that could not be read were left out.")
        words += [self.listing.problem, problem]
        if within is not None and near is None and not problem:
            words.append("Type a place under Near to search by distance.")
        self.status.configure(text=" ".join(filter(None, words)))
        self._update()

    def entry(self):
        """The selected entry, or None."""
        index = self.table.selected()
        return None if index is None or index >= len(self.shown) else self.shown[index][0]

    def _update(self):
        self.add_button.state(["!disabled" if self.entry() else "disabled"])

    def _double(self, event):
        if self.table.tree.identify_row(event.y):
            self.open_details()

    def open_details(self):
        entry = self.entry()
        if entry is None:
            return
        km = self.shown[self.table.selected()][1]
        window = DetailsDialog(self, entry, km)
        dialogs.modal(window)
        if window.added:
            self.fill()
            self.on_added(window.added)


class DetailsDialog(tk.Toplevel):
    """Everything about one entry, and the button that adds it. added is the name it was added
    under, or None."""

    def __init__(self, parent, entry, km=None):
        super().__init__(parent)
        self.community_entry = entry
        self.added = None
        self.title("Community site")
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        body = ttk.Frame(self, padding=px(self, M))
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text=entry.name, style="Heading.TLabel", wraplength=px(self, 460),
                  justify="left").grid(row=0, column=0, columnspan=2, sticky="w")
        reference = gridref.grid_ref(*entry.position, figures=6)
        ceiling = (f"{entry.ceiling_ft:,} ft ({entry.ceiling_ft * 0.3048:,.0f} m)"
                   if entry.ceiling_ft else "")
        facts = (("Country", entry.country),
                 ("Position", f"{entry.latitude:.6f}, {entry.longitude:.6f}"
                              + (f"  ({reference})" if reference else "")),
                 ("Distance", "" if km is None else f"{km:.0f} km"),
                 ("Club", entry.club), ("Website", entry.website),
                 ("Permission height", ceiling), ("Note", entry.note),
                 ("Shared by", entry.submitted_by), ("Last checked", entry.checked))
        row = 1
        for label, value in facts:
            if not value:
                continue
            ttk.Label(body, text=label, style="Muted.TLabel").grid(
                row=row, column=0, sticky="nw", padx=(0, px(self, M)), pady=px(self, XS))
            if label in ("Website", "Position"):    # in a box, so that it can be copied
                box = ttk.Entry(body, width=52)
                box.insert(0, value)
                box.state(["readonly"])
                box.grid(row=row, column=1, sticky="ew", pady=px(self, XS))
            else:
                ttk.Label(body, text=value, wraplength=px(self, 400), justify="left").grid(
                    row=row, column=1, sticky="w", pady=px(self, XS))
            row += 1

        self.pad = tk.StringVar()
        self.pads = [("The site's point", 0)]
        self.pads += [(f"Launch pad {i}: {lat:.6f}, {lon:.6f}", i)
                      for i, (lat, lon) in enumerate(entry.pads, 1)]
        if entry.pads:
            label = ttk.Label(body, text="Fly from")
            label.grid(row=row, column=0, sticky="w", padx=(0, px(self, M)))
            box = ttk.Combobox(body, textvariable=self.pad, state="readonly", width=49,
                               values=[text for text, _ in self.pads])
            box.grid(row=row, column=1, sticky="ew", pady=px(self, XS))
            attach(helptext.SETTINGS["community_pad"], label, box)
            row += 1
        self.pad.set(self.pads[1 if entry.pads else 0][0])

        label = ttk.Label(body, text="Name in your list")
        label.grid(row=row, column=0, sticky="w", padx=(0, px(self, M)))
        have = community_sites.mine(entry)      # if it is there already, under the same name
        self.name = tk.StringVar(value=entry.name if have else community_sites.free_name(entry))
        box = ttk.Entry(body, textvariable=self.name, width=52)
        box.grid(row=row, column=1, sticky="ew", pady=px(self, XS))
        row += 1
        self.replace = tk.BooleanVar(value=False)
        self.replace_box = ttk.Checkbutton(body, variable=self.replace, command=self._update)
        self.replace_box.grid(row=row, column=1, sticky="w")
        row += 1
        ttk.Label(body, text=NOTICE, style="Muted.TLabel", wraplength=px(self, 460),
                  justify="left").grid(row=row, column=0, columnspan=2, sticky="w",
                                       pady=(px(self, S), 0))
        row += 1
        self.error = ttk.Label(body, style="Error.TLabel", wraplength=px(self, 460),
                               justify="left")
        self.error.grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1
        buttons = ttk.Frame(body)
        buttons.grid(row=row, column=0, columnspan=2, sticky="e", pady=(px(self, S), 0))
        self.add_button = ttk.Button(buttons, text="Add to my list", style="Accent.TButton",
                                     command=self.accept)
        self.add_button.pack(side="left")
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="left",
                                                                      padx=(px(self, S), 0))
        self.bind("<Escape>", lambda e: self.destroy())
        self.pad.trace_add("write", lambda *a: self._update())
        self.name.trace_add("write", lambda *a: self._update())
        self._update()
        dialogs.show(self)

    def pad_number(self):
        return dict(self.pads)[self.pad.get()]

    def _in_the_way(self):
        """The user's site that adding this would collide with, or None: one at that position,
        one that is this site already, or one with the name."""
        same_name, same_place = community_sites.clashes(self.community_entry, self.pad_number())
        here = same_place or community_sites.mine(self.community_entry)
        if here:
            return here
        name = " ".join(self.name.get().split()).casefold()
        return next((s for s in sites_store.sites() if s.name.casefold() == name), None)

    def _update(self):
        entry = self.community_entry
        have = community_sites.mine(entry)
        where = have and community_sites.provenance(have)
        self.error.configure(text="")
        if where and where[0] == entry.key:
            self.replace_box.grid_remove()
            self.error.configure(text=f"It is already in your list, as '{have.name}'.")
            self.add_button.state(["disabled"])
            return
        other = self._in_the_way()
        if other is None:
            self.replace_box.grid_remove()
            self.replace.set(False)
            self.add_button.state(["!disabled"])
            return
        self.replace_box.configure(text=f"Replace '{other.name}' with this one")
        self.replace_box.grid()
        if not self.replace.get():
            self.error.configure(text=f"'{other.name}' is in your list already, by that name or "
                                      "at that place. Tick the box to replace it, or cancel.")
        self.add_button.state(["!disabled" if self.replace.get() else "disabled"])

    def accept(self):
        if self.add_button.instate(["disabled"]):
            return
        other = self._in_the_way() if self.replace.get() else None
        try:
            site = community_sites.add(self.community_entry, self.name.get(), self.pad_number(),
                                       other.key if other else None)
        except ValueError as exc:
            self.error.configure(text=str(exc))
            return
        except OSError as exc:
            messagebox.showerror("The sites could not be saved", str(exc), parent=self)
            return
        self.added = site.name
        self.destroy()


class UpdatesDialog(tk.Toplevel):
    """The sites got from the list whose entries have changed. changed is True if the user's
    list was altered."""

    def __init__(self, parent, listing):
        super().__init__(parent)
        self.listing = listing
        self.changed = False
        self.items = []
        self.title("Changed community sites")
        self.transient(parent.winfo_toplevel())
        body = ttk.Frame(self, padding=px(self, M))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        ttk.Label(body, text="The community list has changed since you added these.",
                  justify="left").grid(row=0, column=0, sticky="w", pady=(0, px(self, S)))
        self.table = Table(body, ("Site", "What has changed", "Your copy"), (220, 340, 130),
                           height=6)
        self.table.grid(row=1, column=0, sticky="nsew")
        self.table.tree.bind("<<TreeviewSelect>>", lambda e: self._update())
        row = ttk.Frame(body)
        row.grid(row=2, column=0, sticky="ew", pady=(px(self, M), 0))
        self.take_button = ttk.Button(row, text="Take the new details", command=self.take)
        self.keep_button = ttk.Button(row, text="Keep mine", command=self.keep)
        self.delete_button = ttk.Button(row, text="Delete from my list", command=self.delete)
        for i, button in enumerate((self.take_button, self.keep_button, self.delete_button)):
            button.pack(side="left", padx=(px(self, S) if i else 0, 0))
        ttk.Button(row, text="Close", command=self.destroy).pack(side="right")
        self.bind("<Escape>", lambda e: self.destroy())
        self.fill()
        dialogs.show(self)

    @staticmethod
    def what(site, entry):
        if entry.closed:
            return "The site is marked as no longer used."
        pad = community_sites.provenance(site)[3]
        position = community_sites.position_of(entry, pad if pad <= len(entry.pads) else 0)
        parts = []
        if entry.name != site.name:
            parts.append(f"name now '{entry.name}'")
        if not sites_store._same(position, site.position):
            parts.append(f"position now {position[0]:.5f}, {position[1]:.5f}")
        if entry.note != site.note:
            parts.append("new note")
        text = "; ".join(parts) or "other details"
        return f"{text[0].upper()}{text[1:]}."      # names keep their capitals

    def fill(self):
        self.items = community_sites.updates(self.listing)
        self.table.fill([(site.name, self.what(site, entry),
                          "Changed by you" if community_sites.edited(site) else "As added")
                         for site, entry in self.items])
        if self.items:
            self.table.select(0)
        self._update()

    def item(self):
        index = self.table.selected()
        return None if index is None or index >= len(self.items) else self.items[index]

    def _update(self):
        item = self.item()
        closed = bool(item) and item[1].closed
        self.take_button.state(["!disabled" if item and not closed else "disabled"])
        self.keep_button.state(["!disabled" if item else "disabled"])
        self.delete_button.state(["!disabled" if closed else "disabled"])

    def _do(self, action):
        try:
            action()
        except (ValueError, OSError) as exc:
            messagebox.showerror("It could not be done", str(exc), parent=self)
            return
        self.changed = True
        self.fill()
        if not self.items:
            self.destroy()

    def take(self):
        site, entry = self.item()
        if community_sites.edited(site) and not messagebox.askyesno(
                "Replace your changes?",
                f"You have changed {site.name} yourself. Replace your changes with the list's "
                "details?", icon="warning", default="no", parent=self):
            return
        self._do(lambda: community_sites.take_update(site, entry))

    def keep(self):
        site, entry = self.item()
        self._do(lambda: community_sites.keep_mine(site, entry))

    def delete(self):
        site, _ = self.item()
        if messagebox.askyesno("Delete this site?", f"Delete {site.name}?", icon="warning",
                               default="no", parent=self):
            self._do(lambda: sites_store.delete(site.key))
