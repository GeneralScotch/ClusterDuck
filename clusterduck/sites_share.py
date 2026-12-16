"""Sharing a launch site with the community list (community_sites.py).

The user signs in to GitHub as themselves with a short code typed on github.com (GitHub's "device
flow"), and ClusterDuck puts the site in as a submission on the ClusterDuck-Sites repository, to
wait for approval. The same form can be opened in the browser instead. ClusterDuck holds no key
of its own, and the sign-in is kept in memory only: it is never written to a file. No window code
here.
"""

from __future__ import annotations

import datetime
import http.client
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from . import __version__, safety, sites_store, terrain
from .community_sites import AGENT, CLUB_LIMIT, PAD_LIMIT, REPOSITORY, WEBSITE_LIMIT

# The client ID of the "ClusterDuck Sites" GitHub App, which is public by design. If it were
# blank, sharing would go by the browser form only.
CLIENT_ID = "Iv23liXB8otR7UadQO1z"
WEB = "https://github.com"
API = "https://api.github.com"
TIMEOUT = 30
REPLY_LIMIT = 1_000_000

# the headings of the issue forms in the ClusterDuck-Sites repository, which its check reads
FIELDS = {"site_name": "Site name", "latitude": "Latitude", "longitude": "Longitude",
          "country": "Country", "note": "Note", "club": "Club", "website": "Website",
          "ceiling_ft": "Permission height (feet)", "pads": "Launch pads"}
CHANGE_FIELDS = {"site_key": "Site key", "action": "What to do", **FIELDS, "reason": "Reason"}
AGREEMENTS = ("This is a real launch site that I may share (not a private home or garden).",
              "I understand the position will be public on GitHub for good.",
              "I give this information to the public domain (CC0).")
CHANGE, CLOSE = "Change the details", "Close this site"

WAITING, NEEDS_FIX, APPROVED, TURNED_DOWN = "waiting", "needs a fix", "approved", "turned down"


class ShareError(ValueError):
    """Why sharing did not work, in words for the user. again is True if signing in afresh
    should mend it."""

    def __init__(self, message, again=False):
        super().__init__(message)
        self.again = again


def client_id():
    return os.environ.get("CLUSTERDUCK_SITES_CLIENT_ID") or CLIENT_ID


def can_upload():
    return bool(client_id())


# --- what is sent -----------------------------------------------------------

def _one_line(text):
    return " ".join(str(text).split())


def tidy(values):
    """The form's values with nothing blank and no stray spaces; pads stay one a line."""
    out = {}
    for key, value in values.items():
        value = str(value)
        if key == "pads":
            value = "\n".join(_one_line(line) for line in value.splitlines() if line.strip())
        else:
            value = _one_line(value)
        if value:
            out[key] = value
    return out


def _number(text):
    if not re.fullmatch(r"[+-]?(\d+(\.\d*)?|\.\d+)", text) or len(text) > 30:
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def problems(values, change=False):
    """What is wrong with the values of a form, as a list. The repository checks them again."""
    values = tidy(values)
    out = []
    required = () if change else ("site_name", "latitude", "longitude", "country")
    for key in required:
        if key not in values:
            out.append(f"Fill in '{FIELDS[key]}'.")
    for key, limit in (("site_name", sites_store.NAME_LIMIT), ("note", sites_store.NOTE_LIMIT),
                       ("club", CLUB_LIMIT)):
        if len(values.get(key, "")) > limit:
            out.append(f"'{FIELDS[key]}' is too long: keep it to {limit} characters.")
    lat, lon = values.get("latitude"), values.get("longitude")
    if lat is not None and lon is not None:
        lat, lon = _number(lat), _number(lon)
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) \
                or terrain.real_site((lat, lon)) is None:
            out.append("The position cannot be a launch site.")
    if "country" in values and not re.fullmatch(r"[A-Za-z]{2}", values["country"]):
        out.append("The country is a two-letter code, such as GB or IE.")
    website = values.get("website")
    if website and website != "-" and not (len(website) <= WEBSITE_LIMIT
                                           and re.fullmatch(r"https?://[^\s<>\"'`]+", website)):
        out.append("The website is one address starting http:// or https://.")
    ceiling = values.get("ceiling_ft")
    if ceiling and ceiling != "-":
        number = _number(re.sub(r",|\s*(ft|feet)$", "", ceiling, flags=re.I))
        if number is None or not 0 < number <= 200_000:
            out.append("The permission height is a number of feet, such as 5000.")
    pads = values.get("pads")
    if pads and pads != "-":
        lines = pads.split("\n")
        points = []
        for line in lines:
            match = re.fullmatch(r"\s*([^,\s]+)\s*[, ]\s*([^,\s]+)\s*", line)
            point = match and (_number(match[1]), _number(match[2]))
            points.append(point if point and None not in point else None)
        if len(lines) > PAD_LIMIT or None in points:
            out.append(f"Give each launch pad its own line, latitude, longitude, and no more "
                       f"than {PAD_LIMIT}.")
    return out


def body(values, change=False):
    """The submission's text, laid out as the issue form on GitHub lays it out."""
    values = tidy(values)
    parts = [f"### {label}\n\n{values.get(key) or '_No response_'}\n"
             for key, label in (CHANGE_FIELDS if change else FIELDS).items()]
    parts.append("### Agreement\n\n" + "\n".join(f"- [X] {text}" for text in AGREEMENTS))
    kind = "change" if change else "share"
    parts.append(f"\n<!-- clusterduck-sites: {kind} app={__version__} -->")
    return "\n".join(parts)


def title(values, change=False):
    values = tidy(values)
    return (f"Change site: {values.get('site_key', '')}" if change
            else f"Add site: {values.get('site_name', '')}")


def form_url(values, change=False):
    """The address of the form on GitHub, filled in. The boxes under Agreement are left for the
    user to tick there."""
    query = {"template": "change.yml" if change else "site.yml", "title": title(values, change),
             **tidy(values)}
    return f"{WEB}/{REPOSITORY}/issues/new?" + urllib.parse.urlencode(query)


# --- talking to GitHub ------------------------------------------------------

def _request(url, form=None, send=None, token=None):
    """(status, reply) of a request. form is sent as a form, send as JSON."""
    headers = {"User-Agent": AGENT, "Accept": "application/json"}
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
    elif send is not None:
        data = json.dumps(send).encode()
        headers["Content-Type"] = "application/json"
    if url.startswith(API):
        headers["Accept"] = "application/vnd.github+json"
        headers["X-GitHub-Api-Version"] = "2022-11-28"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            status, raw, reply_headers = response.status, response.read(REPLY_LIMIT), \
                response.headers
    except urllib.error.HTTPError as exc:
        status, raw, reply_headers = exc.code, exc.read(REPLY_LIMIT), exc.headers
    except (OSError, http.client.HTTPException) as exc:
        reason = getattr(exc, "reason", exc)
        raise ShareError(f"GitHub could not be reached ({reason}).") from None
    try:
        reply = json.loads(raw.decode("utf-8")) if raw else None
    except (ValueError, RecursionError):
        reply = None
    if status in (403, 429) and reply_headers.get("x-ratelimit-remaining") == "0":
        raise ShareError("GitHub has had too many requests from here: try again in an hour.")
    return status, reply


# --- signing in -------------------------------------------------------------

_session = None     # (token, when it runs out by time.monotonic); in memory and nowhere else


@dataclass
class SignIn:
    code: str       # what the user types
    url: str        # where
    device: str
    interval: float
    expires: float  # seconds the code lasts


def signed_in():
    return bool(_session) and time.monotonic() < _session[1]


def sign_out():
    global _session
    _session = None


def _refused(error):
    if error == "access_denied":
        return "You turned the sign-in down on GitHub."
    if error == "unverified_user_email":
        return "GitHub needs your email address verified first: do that on github.com, then " \
               "try again."
    if error == "expired_token":
        return "The code ran out before it was used. Try again for a new one."
    if error in ("device_flow_disabled", "incorrect_client_credentials", "unauthorized_client"):
        return "Signing in from ClusterDuck is not set up properly on GitHub. Use Open in " \
               "browser instead."
    return f"GitHub did not allow the sign-in ({error or 'no reason given'})."


def start_sign_in():
    """The SignIn to show the user."""
    if not can_upload():
        raise ShareError("Uploading from ClusterDuck is not set up yet. Use Open in browser.")
    status, reply = _request(f"{WEB}/login/device/code", form={"client_id": client_id()})
    reply = reply if isinstance(reply, dict) else {}
    code, device = reply.get("user_code"), reply.get("device_code")
    if status != 200 or not (isinstance(code, str) and isinstance(device, str)
                             and re.fullmatch(r"[A-Za-z0-9-]{4,16}", code)):
        raise ShareError(_refused(reply.get("error")))
    url = reply.get("verification_uri")
    if not (isinstance(url, str) and url.startswith(WEB + "/")):
        url = f"{WEB}/login/device"     # only ever a page of GitHub's own
    return SignIn(code, url, device, _seconds(reply.get("interval"), 5, 1, 60),
                  _seconds(reply.get("expires_in"), 900, 60, 3600))


def _seconds(value, default, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return min(max(value, low), high)


def wait_sign_in(sign_in, cancelled=lambda: False, sleep=time.sleep):
    """Wait for the user to type the code and allow it, then hold the sign-in. Returns False if
    cancelled() became true first. Raises ShareError."""
    global _session
    interval = sign_in.interval
    deadline = time.monotonic() + sign_in.expires
    while True:
        sleep(interval)
        if cancelled():
            return False
        if time.monotonic() > deadline:
            raise ShareError(_refused("expired_token"))
        status, reply = _request(f"{WEB}/login/oauth/access_token", form={
            "client_id": client_id(), "device_code": sign_in.device,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
        reply = reply if isinstance(reply, dict) else {}
        token = reply.get("access_token")
        if status == 200 and isinstance(token, str) and token:
            if cancelled():
                return False
            _session = token, time.monotonic() + _seconds(reply.get("expires_in"), 8 * 3600,
                                                          60, 8 * 3600)
            return True
        error = reply.get("error")
        if error == "slow_down":
            interval = _seconds(reply.get("interval"), interval + 5, interval + 5, 120)
        elif error != "authorization_pending":
            raise ShareError(_refused(error))


# --- uploading and following ------------------------------------------------

@dataclass
class Submission:
    number: int
    url: str


def upload(values, change=False):
    """Put the submission on GitHub as the signed-in user. Raises ShareError."""
    wrong = problems(values, change)
    if wrong:
        raise ShareError(wrong[0])
    if not signed_in():
        raise ShareError("Sign in to GitHub first.", again=True)
    try:
        status, reply = _request(f"{API}/repos/{REPOSITORY}/issues", token=_session[0],
                                 send={"title": title(values, change),
                                       "body": body(values, change)})
    except ShareError as exc:   # the reply may be all that was lost
        raise ShareError(f"{exc} It may still have arrived: look at the list's issues on GitHub "
                         "before sending it again.") from None
    if status == 201 and isinstance(reply, dict) and type(reply.get("number")) is int:
        number = reply["number"]
        return Submission(number, submission_url(number))
    if status == 401:
        sign_out()
        raise ShareError("The sign-in has run out: sign in again.", again=True)
    said = reply.get("message") if isinstance(reply, dict) else None
    raise ShareError(f"GitHub would not take it from ClusterDuck (answer {status}"
                     + (f": {said}" if isinstance(said, str) else "")
                     + "). Use Open in browser instead.")


def submission_url(number):
    return f"{WEB}/{REPOSITORY}/issues/{int(number)}"


def state_of(number):
    """(where a submission has got to, what the check says is wrong). Asks without signing in,
    which GitHub allows 60 times an hour."""
    base = f"{API}/repos/{REPOSITORY}/issues/{int(number)}"
    status, reply = _request(base)
    if status == 404:
        return TURNED_DOWN, "It is no longer on GitHub."
    if status != 200 or not isinstance(reply, dict):
        raise ShareError(f"GitHub did not say how it stands (answer {status}).")
    given = reply.get("labels")
    labels = {str(label.get("name")) for label in (given if isinstance(given, list) else [])
              if isinstance(label, dict)}
    if reply.get("state") == "closed":
        return (APPROVED if "published" in labels else TURNED_DOWN), ""
    if "needs-fix" not in labels:
        return WAITING, ""
    status, comments = _request(base + "/comments?per_page=50")
    said = []
    for comment in comments if status == 200 and isinstance(comments, list) else []:
        text = comment.get("body") if isinstance(comment, dict) else None
        user = comment.get("user") if isinstance(comment, dict) else None
        if isinstance(text, str) and isinstance(user, dict) and user.get("type") == "Bot" \
                and text.startswith("<!-- clusterduck-sites-check -->"):
            part = text.split("Worth a look:")[0]
            said = [line[2:].replace("`", "") for line in part.split("\n")
                    if line.startswith("- ")]
    return NEEDS_FIX, " ".join(said)[:600]


# --- what has been shared from this computer --------------------------------

@dataclass
class Sent:
    number: int
    date: str
    state: str
    name: str


def _list_path():
    return os.path.join(safety.config_folder(), "shared_sites.txt")


def sent():
    """What has been uploaded from here, the newest first."""
    out = []
    try:
        with open(_list_path(), encoding="utf-8", errors="replace") as handle:
            lines = handle.read(100_000).split("\n")
    except OSError:
        return out
    for line in lines:
        parts = line.split("\t")
        if len(parts) == 4 and re.fullmatch(r"\d{1,9}", parts[0]) \
                and parts[2] in (WAITING, NEEDS_FIX, APPROVED, TURNED_DOWN):
            out.append(Sent(int(parts[0]), parts[1][:10], parts[2], parts[3][:120]))
    return out


def _save_sent(entries):
    path = _list_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".new", "w", encoding="utf-8") as handle:
            for entry in entries[:100]:
                handle.write(f"{entry.number}\t{entry.date}\t{entry.state}\t"
                             f"{_one_line(entry.name)}\n")
        os.replace(path + ".new", path)
    except OSError:     # only the reminder of it is lost
        pass


def remember(number, name, today=None):
    today = today or datetime.date.today().isoformat()
    _save_sent([Sent(number, today, WAITING, name)]
               + [s for s in sent() if s.number != number])


def set_state(number, state):
    entries = sent()
    for entry in entries:
        if entry.number == number:
            entry.state = state
    _save_sent(entries)
