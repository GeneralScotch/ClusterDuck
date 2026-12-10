"""The question asked before a run that would fly a forecast an earlier run downloaded."""

from __future__ import annotations

from tkinter import messagebox

from ..weatherdata import age_text
from . import jobs


def ask(parent, args, rocket):
    """Ask whether to download a fresh forecast when the run described by args would fly one
    that is kept. Returns True to download a fresh one (the caller adds --weather-refresh),
    False to fly the kept one or when nothing is kept, and None if the run is called off."""
    found = jobs.stored_forecast(args, rocket)
    if found is None:
        return False
    _, weather, age = found
    return messagebox.askyesnocancel(
        "Download a fresh forecast?",
        f"A forecast for this run is already stored:\n\n{weather.source}\n\n"
        f"It was downloaded {age_text(age)} ago ({weather.fetched}).\n\n"
        "Yes: download a fresh forecast.\n"
        "No: fly the stored one.\n"
        "Cancel: do not run.", parent=parent, default="no")
