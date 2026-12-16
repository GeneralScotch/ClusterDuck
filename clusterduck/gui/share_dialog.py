"""Sharing one of your launch sites with the community list: the form, signing in to GitHub with
a code, and what became of the sites sent from this computer (sites_share.py)."""

from __future__ import annotations

import re
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from .. import community_sites, helptext, sites_share, sites_store
from . import dialogs, theme
from .theme import M, S, XS, px
from .tooltip import attach
from .widgets import Table

TICKS = sites_share.AGREEMENTS


def listed_entry(site, listing):
    """The community entry a site is a changed copy of, or None."""
    if listing is None:
        return None
    where = community_sites.provenance(site)
    key = where[0] if where else site.key if site.built_in else None
    return next((e for e in listing.sites if e.key == key), None)


def shareable(site):
    """Whether there is something of the user's own here to share: not a club field as it came,
    and not a site of the community list left as it was added."""
    if community_sites.provenance(site):
        return community_sites.edited(site)
    return not site.built_in or site.changed


def _guess_country(position):
    """"GB" for a position that can only be in Great Britain, else blank."""
    latitude, longitude = position
    return "GB" if 49.8 <= latitude <= 61.0 and -5.3 <= longitude <= 1.9 else ""


def starting_values(site, entry):
    """What the form holds to begin with. For a change to a listed site, only what the user's
    copy differs in is filled in."""
    if entry is None:
        return {"site_name": site.name, "latitude": f"{site.latitude:.6f}",
                "longitude": f"{site.longitude:.6f}", "note": site.note,
                "country": _guess_country(site.position)}
    values = {"site_key": entry.key, "action": sites_share.CHANGE}
    # a number put on the end only to tell it from another of the user's sites is not a new name
    if re.sub(r" \(\d+\)$", "", site.name) != entry.name and site.name != entry.name:
        values["site_name"] = site.name
    points = [entry.position, *entry.pads]
    if not any(sites_store._same(site.position, p) for p in points):
        values["latitude"] = f"{site.latitude:.6f}"
        values["longitude"] = f"{site.longitude:.6f}"
    if site.note != entry.note:
        values["note"] = site.note or "-"
    return values


class ShareDialog(tk.Toplevel):
    def __init__(self, parent, site, listing=None):
        super().__init__(parent)
        self.site = site
        self.entry = listed_entry(site, listing)
        self.change = self.entry is not None
        self.busy = False
        self.title("Send a change to a community site" if self.change else "Share a launch site")
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        body = ttk.Frame(self, padding=px(self, M))
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        intro = ("This is what will be sent. Leave a box empty to keep what the list says, or "
                 "type - to take that detail off the site."
                 if self.change else "This is what will be sent, and it will be public.")
        ttk.Label(body, text=intro, wraplength=px(self, 560), justify="left").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, px(self, S)))

        start = starting_values(site, self.entry)
        now = self._now()
        self.vars = {}
        row = 1
        fields = list(sites_share.CHANGE_FIELDS if self.change else sites_share.FIELDS)
        for key in fields:
            label = ttk.Label(body, text=sites_share.CHANGE_FIELDS[key])
            label.grid(row=row, column=0, sticky="nw", padx=(0, px(self, S)), pady=px(self, XS))
            if key == "pads":
                box = tk.Text(body, height=2, width=46, wrap="none", relief="flat",
                              highlightthickness=1, font="TkDefaultFont", undo=True)
                theme.paint(box, background="surface", foreground="text",
                            highlightbackground="border", highlightcolor="border",
                            insertbackground="text")
                box.insert("1.0", start.get(key, ""))
                self.pads = box
            else:
                variable = self.vars[key] = tk.StringVar(value=start.get(key, ""))
                if key == "action":
                    box = ttk.Combobox(body, textvariable=variable, state="readonly", width=44,
                                       values=(sites_share.CHANGE, sites_share.CLOSE))
                else:
                    box = ttk.Entry(body, textvariable=variable, width=48)
                    if key == "site_key":
                        box.state(["readonly"])
            box.grid(row=row, column=1, sticky="ew", pady=px(self, XS))
            attach(helptext.SETTINGS[f"share_{key}"], label, box)
            if now.get(key):
                text = now[key] if len(now[key]) <= 40 else now[key][:39] + "…"
                ttk.Label(body, text=f"now: {text}", style="Muted.TLabel").grid(
                    row=row, column=2, sticky="w", padx=(px(self, S), 0))
            row += 1

        self.ticks = []
        for text in TICKS:
            tick = tk.BooleanVar(value=False)
            ttk.Checkbutton(body, text=text, variable=tick, command=self._update).grid(
                row=row, column=0, columnspan=3, sticky="w",
                pady=(px(self, S) if not self.ticks else 0, 0))
            self.ticks.append(tick)
            row += 1
        self.note = ttk.Label(body, style="Muted.TLabel", wraplength=px(self, 560),
                              justify="left")
        self.note.grid(row=row, column=0, columnspan=3, sticky="w", pady=(px(self, S), 0))
        row += 1
        self.error = ttk.Label(body, style="Error.TLabel", wraplength=px(self, 560),
                               justify="left")
        self.error.grid(row=row, column=0, columnspan=3, sticky="w")
        row += 1

        buttons = ttk.Frame(body)
        buttons.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(px(self, S), 0))
        self.upload_button = ttk.Button(buttons, text="Upload", style="Accent.TButton",
                                        command=self.upload)
        self.browser_button = ttk.Button(buttons, text="Open in browser",
                                         command=self.open_browser)
        self.copy_button = ttk.Button(buttons, text="Copy text", command=self.copy)
        for i, (button, key) in enumerate(((self.upload_button, "share_upload"),
                                           (self.browser_button, "share_browser"),
                                           (self.copy_button, "share_copy"))):
            button.pack(side="left", padx=(px(self, S) if i else 0, 0))
            attach(helptext.SETTINGS[key], button)
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right")
        self.sign_out_button = ttk.Button(buttons, text="Sign out of GitHub",
                                          command=self.sign_out)
        attach(helptext.SETTINGS["share_sign_out"], self.sign_out_button)
        show_help = getattr(self._root(), "show_help", None)
        if show_help:
            ttk.Button(buttons, text="Help", command=lambda: show_help("sharing")).pack(
                side="right", padx=px(self, S))
        self.bind("<Escape>", lambda e: self.destroy())
        words = []
        if not self.change and (community_sites.provenance(site) or site.built_in):
            words.append("The community list could not be read, so this would go as a new site. "
                         "If it is in the list already, try again once the list can be fetched.")
        if not sites_share.can_upload():
            words.append("Uploading from ClusterDuck is not set up yet: use Open in browser, "
                         "which needs a GitHub account.")
        self.note.configure(text=" ".join(words))
        self._update()
        dialogs.show(self)

    def _now(self):
        """What the list holds now, by field, for a change."""
        e = self.entry
        if e is None:
            return {}
        return {"site_name": e.name, "latitude": f"{e.latitude:.6f}",
                "longitude": f"{e.longitude:.6f}", "country": e.country, "note": e.note,
                "club": e.club, "website": e.website,
                "ceiling_ft": "" if e.ceiling_ft is None else str(e.ceiling_ft),
                "pads": "; ".join(f"{a:.5f}, {b:.5f}" for a, b in e.pads)}

    def values(self):
        out = {key: variable.get() for key, variable in self.vars.items()}
        out["pads"] = self.pads.get("1.0", "end-1c")
        return sites_share.tidy(out)

    def agreed(self):
        return all(tick.get() for tick in self.ticks)

    def _update(self):
        ready = self.agreed() and not self.busy
        state = ["!disabled" if ready else "disabled"]
        self.browser_button.state(state)
        self.copy_button.state(state)
        self.upload_button.state(["!disabled" if ready and sites_share.can_upload()
                                  else "disabled"])
        if sites_share.signed_in():
            self.sign_out_button.pack(side="right", padx=px(self, S))
        else:
            self.sign_out_button.pack_forget()

    def _checked(self):
        """The values if they can be sent, else None with the reason shown."""
        values = self.values()
        wrong = sites_share.problems(values, self.change)
        if self.change and values.get("action") == sites_share.CHANGE \
                and set(values) <= {"site_key", "action", "reason"}:
            wrong = ["Nothing has been filled in to change."]
        self.error.configure(text=" ".join(wrong))
        return None if wrong or not self.agreed() else values

    def open_browser(self):
        values = self._checked()
        if values is None:
            return
        webbrowser.open(sites_share.form_url(values, self.change))
        self.note.configure(text="GitHub is opening with the form filled in. Sign in there, tick "
                                 "the boxes under Agreement and press Submit.")

    def copy(self):
        values = self._checked()
        if values is None:
            return
        self.clipboard_clear()
        self.clipboard_append(sites_share.title(values, self.change) + "\n\n"
                              + sites_share.body(values, self.change))
        self.note.configure(text="Copied. Send it to the maintainer of the site list, or paste "
                                 "it into a new issue on GitHub.")

    def sign_out(self):
        sites_share.sign_out()
        self._update()

    def upload(self):
        values = self._checked()
        if values is None or self.busy:
            return
        if not sites_share.signed_in():
            window = SignInDialog(self)
            dialogs.modal(window)
            self._update()
            if not window.signed_in:
                return
        self.busy = True
        self._update()
        self.note.configure(text="Uploading…")
        change = self.change

        def work():
            try:
                return sites_share.upload(values, change)
            except sites_share.ShareError as exc:
                return exc

        dialogs.run(self, work, lambda outcome, value: self._uploaded(outcome, value, values))

    def _uploaded(self, outcome, value, values):
        self.busy = False
        self.note.configure(text="")
        if outcome != "done" or isinstance(value, sites_share.ShareError):
            self.error.configure(text=str(value))
            self._update()
            return
        name = values.get("site_name") or (self.entry.name if self.entry else self.site.name)
        sites_share.remember(value.number, name)
        if messagebox.askyesno("Sent", "Sent: waiting for approval.\n\nShared sites in the "
                                       "Launch site window shows how it gets on. Open it on "
                                       "GitHub now?", parent=self):
            webbrowser.open(value.url)
        self.destroy()


class SignInDialog(tk.Toplevel):
    """signed_in is True once GitHub has allowed it."""

    def __init__(self, parent):
        super().__init__(parent)
        self.signed_in = False
        self.cancelled = threading.Event()
        self.url = None
        self.title("Sign in to GitHub")
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        body = ttk.Frame(self, padding=px(self, M))
        body.pack(fill="both", expand=True)
        self.words = ttk.Label(body, text="Getting a code from GitHub…", justify="left",
                               wraplength=px(self, 420))
        self.words.grid(row=0, column=0, columnspan=2, sticky="w")
        self.code = ttk.Label(body, font=getattr(self._root(), "value_font", None))
        self.code.grid(row=1, column=0, sticky="w", pady=px(self, S))
        self.copy_button = ttk.Button(body, text="Copy code", command=self.copy)
        self.open_button = ttk.Button(body, text="Open GitHub's page", command=self.open)
        self.waiting = ttk.Label(body, style="Muted.TLabel", justify="left",
                                 wraplength=px(self, 420))
        self.waiting.grid(row=3, column=0, columnspan=2, sticky="w")
        self.cancel_button = ttk.Button(body, text="Cancel", command=self.destroy)
        self.cancel_button.grid(row=4, column=1, sticky="e", pady=(px(self, M), 0))
        self.bind("<Escape>", lambda e: self.destroy())
        dialogs.show(self)

        def start():
            try:
                return sites_share.start_sign_in()
            except sites_share.ShareError as exc:
                return exc

        dialogs.run(self, start, self._got_code)

    def destroy(self):
        self.cancelled.set()    # stops the wait for GitHub
        super().destroy()

    def _fail(self, message):
        self.words.configure(text=message, style="Error.TLabel")
        self.code.configure(text="")
        self.copy_button.grid_remove()
        self.open_button.grid_remove()
        self.waiting.configure(text="")
        self.cancel_button.configure(text="Close")

    def _got_code(self, outcome, value):
        if outcome != "done" or isinstance(value, sites_share.ShareError):
            self._fail(str(value))
            return
        self.url = value.url
        self.words.configure(text="Sign in on the GitHub page that opens, type this code there "
                                  "and allow ClusterDuck Sites. It may only send launch sites "
                                  "to the community list.")
        self.code.configure(text=value.code)
        self.copy_button.grid(row=1, column=1, sticky="e")
        self.open_button.grid(row=2, column=0, sticky="w")
        self.waiting.configure(text=f"Waiting for you… The code lasts "
                                    f"{value.expires / 60:.0f} minutes.")
        self.open()

        def wait():
            try:
                return sites_share.wait_sign_in(value, cancelled=self.cancelled.is_set,
                                                sleep=self.cancelled.wait)
            except sites_share.ShareError as exc:
                return exc

        dialogs.run(self, wait, self._waited)

    def _waited(self, outcome, value):
        if outcome != "done" or isinstance(value, sites_share.ShareError):
            self._fail(str(value))
            return
        self.signed_in = value
        if value:
            self.destroy()

    def copy(self):
        self.clipboard_clear()
        self.clipboard_append(self.code.cget("text"))

    def open(self):
        if self.url:
            webbrowser.open(self.url)


class SentDialog(tk.Toplevel):
    """The sites sent from this computer, and where each has got to."""

    def __init__(self, parent):
        super().__init__(parent)
        self.entries = []
        self.title("Shared sites")
        self.transient(parent.winfo_toplevel())
        self.minsize(px(self, 560), px(self, 260))
        body = ttk.Frame(self, padding=px(self, M))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.table = Table(body, ("Sent", "Site", "State", "What to fix"), (80, 220, 90, 300),
                           height=8)
        self.table.grid(row=0, column=0, sticky="nsew")
        self.said = {}
        self.table.tree.bind("<<TreeviewSelect>>", lambda e: self._update())
        self.table.tree.bind("<Double-1>", lambda e: self.open())
        self.status = ttk.Label(body, style="Muted.TLabel", justify="left",
                                wraplength=px(self, 660))
        self.status.grid(row=1, column=0, sticky="w", pady=(px(self, XS), 0))
        row = ttk.Frame(body)
        row.grid(row=2, column=0, sticky="ew", pady=(px(self, M), 0))
        self.open_button = ttk.Button(row, text="Open on GitHub", command=self.open)
        self.open_button.pack(side="left")
        self.refresh_button = ttk.Button(row, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="left", padx=(px(self, S), 0))
        ttk.Button(row, text="Close", command=self.destroy).pack(side="right")
        self.bind("<Escape>", lambda e: self.destroy())
        self.fill()
        dialogs.show(self)
        if self.entries:
            self.refresh()

    def fill(self):
        chosen = self.table.selected()
        self.entries = sites_share.sent()
        self.table.fill([(e.date, e.name, e.state, self.said.get(e.number, ""))
                         for e in self.entries])
        if self.entries:
            self.table.select(chosen if chosen is not None and chosen < len(self.entries) else 0)
        else:
            self.status.configure(text="Nothing has been uploaded from this computer. A site "
                                       "sent with Open in browser is on GitHub only.")
        self._update()

    def _update(self):
        self.open_button.state(["!disabled" if self.table.selected() is not None
                                else "disabled"])

    def refresh(self):
        self.refresh_button.state(["disabled"])
        self.status.configure(text="Asking GitHub…")
        waiting = [e.number for e in self.entries
                   if e.state in (sites_share.WAITING, sites_share.NEEDS_FIX)][:20]

        def work():
            found, problem = {}, ""
            for number in waiting:
                try:
                    found[number] = sites_share.state_of(number)
                except sites_share.ShareError as exc:
                    problem = str(exc)
                    break
            return found, problem

        dialogs.run(self, work, self._refreshed)

    def _refreshed(self, outcome, value):
        self.refresh_button.state(["!disabled"])
        if outcome != "done":
            self.status.configure(text=str(value))
            return
        found, problem = value
        for number, (state, said) in found.items():
            sites_share.set_state(number, state)
            self.said[number] = said
        self.status.configure(text=problem)
        self.fill()

    def open(self):
        index = self.table.selected()
        if index is not None and index < len(self.entries):
            webbrowser.open(sites_share.submission_url(self.entries[index].number))
