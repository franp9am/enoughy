import asyncio
import hmac
import json
import logging
import os
import secrets
import sqlite3
from collections import deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, field_validator

import add_child
import add_parent
import db
import remove_family
from auth import (
    NotLoggedIn, Parent, authenticated_child_id, current_parent, end_session, local_path,
    parent_from_credentials, start_session,
)
from children import (
    SETUP_CODE_LIFETIME, children_in_family, children_with_codes, extra_time_code,
    make_setup_code, require_child_in_family,
)
from views import (
    DISPLAY_TIMEZONE, child_reported_settings, csv_download, export_filename,
    formatted_utc_time, in_first_week, last_seen, last_week, pending_grants, setting_from_form,
    settings_fields, settings_view, wanted_settings,
)

# Where a parent whose setup is stuck writes; on the pages of the setup and the manual.
CONTACT_EMAIL = "peter.franek@gmail.com"

# The download on enoughy.com/install: the exe of the newest release, which
# release.ps1 uploads under this name. The parent's page tells the address of
# that page, since it is typed on the child's computer, not clicked.
INSTALLER_URL = "https://github.com/franp9am/enoughy/releases/latest/download/enoughy-setup.exe"

# The command on enoughy.com/linux, the same as in the README. `- main` installs
# the branch and not the latest release, while Linux is tried out between releases.
LINUX_COMMAND = 'sudo bash -c "$(curl -fsSL https://raw.githubusercontent.com/franp9am/enoughy/main/linux/get.sh)" - main'

# The public pages, the ones worth finding by a search. The front page is
# listed as /, where a stranger meets it; /intro is the same page for a parent.
# /cs is the front page in Czech.
SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://enoughy.com/</loc></url>
  <url><loc>https://enoughy.com/cs</loc></url>
  <url><loc>https://enoughy.com/how</loc></url>
  <url><loc>https://enoughy.com/why</loc></url>
  <url><loc>https://enoughy.com/manual</loc></url>
</urlset>
"""

# For every crawler: the pages are open, the device API is not worth fetching,
# and the sitemap says which pages are. Nothing else is shut, not even on
# marwin.pfranek.cz: nginx marks that address noindex, and a crawler only sees
# that header on a page it is allowed to fetch.
ROBOTS = """User-agent: *
Disallow: /api/

Sitemap: https://enoughy.com/sitemap.xml
"""

# The offline code page, the one file in parent/; the same repo checkout serves it.
EXTRA_TIME_PAGE = Path(__file__).parent.parent / "parent" / "extra_time.html"

# The first family's address from before enoughy.com. It is their private door,
# not a front page, so a stranger there meets the login form, not the intro.
LOGIN_FIRST_HOST = "marwin.pfranek.cz"

# A breaker, not a filter: nginx limits one address, and one attacker can have
# many. Past this many new parents in a day the form closes until the oldest
# is a day old, so a flood fills neither the disk nor the nightly copies. The
# times are kept in memory; a restart forgets them, which only opens the form.
REGISTRATIONS_PER_DAY = 1000
registered_at: deque[datetime] = deque()

# The same breaker for setup codes. A code is six digits and good for a day,
# and nginx's one request a second per address is 86,400 guesses a day from
# each; past this many wrong codes in a day, across all addresses, the server
# trades none, the right ones included, until the oldest wrong one is a day old.
# Fifty is far more than parents mistype in a day, and leaves a guesser one
# chance in twenty thousand per code that is pending. A restart forgets them.
SETUP_FAILURES_PER_DAY = 50
failed_setups_at: deque[datetime] = deque()

# What the server prints goes to the journal under systemd, read with
# `journalctl -u enoughy`; the journal adds the time. Only what is rare and
# worth a look is logged here: a login, a child set up, a change answered,
# and the entries of a monitor's event log as they arrive. Those are about
# the terms (grants, codes, settings, shutdowns), never about what the child
# did, which is nobody's business. Requests are uvicorn's lines, and a sync
# is routine.
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)


class SettingsChangeOutcome(BaseModel):
    id: int  # of the settings change
    taken: bool


def today() -> date:
    return datetime.now(timezone.utc).date()


# Whoever registers holds a child's token, so a sync is a stranger's word and
# every part of it that is kept has an end. A monitor sends the date of its
# own clock, a day off the server's at most; one further off is refused, or a
# token could write a row for every date there is. The event log is not kept
# here, only printed, and is taken whole, since a monitor sends what it has
# until the server answers; but only so much of it is printed. A megabyte of
# empty entries was five seconds of printing, on the one core there is.
MAX_EVENTS_PRINTED = 1000
MAX_EVENT_CHARS = 4000  # a crash with its traceback fits
SYNC_DAYS_FROM_TODAY = 2
MAX_REPORTED_SETTINGS_CHARS = 4096  # as JSON; a monitor's are under 200
Seconds = Annotated[int, Field(ge=-10**9, le=10**9)]  # thirty years either way
GrantId = Annotated[int, Field(ge=0, lt=2**63)]  # what SQLite holds


class SyncRequest(BaseModel):
    date: str
    time_spent_sec: Seconds
    carryover_sec: Seconds
    granted_sec: Seconds
    remaining_sec: Seconds
    last_tick: Annotated[str, Field(max_length=40)] | None
    applied_grant_ids: Annotated[list[GrantId], Field(max_length=10_000)]
    # the settings in force on the child; None from a client too old to say
    settings: dict | None = None
    # of the last change delivered to the child; None before any
    settings_change_outcome: SettingsChangeOutcome | None = None
    monitor_version: Annotated[str, Field(max_length=40)] | None = None
    # how far the child's clock is ahead of UTC; None from a monitor too old to say
    utc_offset_minutes: Annotated[int, Field(ge=-14 * 60, le=14 * 60)] | None = None
    # whether the child's account is a Windows administrator; None from a monitor too old to say, and from Linux
    child_is_admin: bool | None = None
    # the child's event log entries since the last sync; none from an old monitor
    event_log: list[str] = []

    @field_validator("date")
    @classmethod
    def a_day_near_today(cls, value: str) -> str:
        day = date.fromisoformat(value)  # ValueError for anything else
        if abs((day - today()).days) > SYNC_DAYS_FROM_TODAY:
            raise ValueError("the date is too far from today")
        return day.isoformat()  # one spelling of a day, so one row

    @field_validator("settings")
    @classmethod
    def settings_of_a_monitors_size(cls, value: dict | None) -> dict | None:
        if value is not None and len(json.dumps(value)) > MAX_REPORTED_SETTINGS_CHARS:
            raise ValueError("the settings are too long")
        return value


class SetupRequest(BaseModel):
    code: str


class SetupResponse(BaseModel):
    token: str
    secret: str


class ApiGrant(BaseModel):
    minutes: Annotated[int, Field(ge=-10**7, le=10**7)]  # negative takes time away, as on the dashboard


class PendingGrant(BaseModel):
    id: int
    seconds: int


class SettingsChange(BaseModel):
    id: int
    settings: dict


class SyncResponse(BaseModel):
    pending_grants: list[PendingGrant]
    settings_change: SettingsChange | None = None
    # a parent forgot the administrator password: the monitor puts the child back into Administrators
    make_admin: bool = False





db.create_schema()

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
templates.env.globals["contact_link"] = f"mailto:{CONTACT_EMAIL}"
templates.env.globals["contact_shown"] = CONTACT_EMAIL


@app.exception_handler(NotLoggedIn)
def send_to_login(request: Request, error: NotLoggedIn) -> RedirectResponse:
    """To the login page, which brings the browser back here once logged in."""
    if request.method != "GET":
        return RedirectResponse("/login", status_code=303)
    next_path = request.url.path
    if request.url.query:
        next_path += "?" + request.url.query
    return RedirectResponse("/login?" + urlencode({"next": next_path}), status_code=303)


@app.post("/api/sync")
def sync(http_request: Request, sync_request: SyncRequest) -> SyncResponse:
    child_id = authenticated_child_id(http_request.headers.get("authorization", ""))
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    reported_settings = sync_request.settings
    connection = db.connect()
    with connection:
        # the child's first sync ever: the install worked, so its setup code has served
        connection.execute(
            """DELETE FROM setup_codes WHERE child_id = :child_id
               AND NOT EXISTS (SELECT 1 FROM status WHERE child_id = :child_id)""",
            {"child_id": child_id},
        )
        connection.execute(
            """INSERT INTO status (child_id, date, time_spent_sec, carryover_sec,
                                   granted_sec, remaining_sec, last_tick, updated_at,
                                   reported_settings, monitor_version, utc_offset_minutes,
                                   child_is_admin)
               VALUES (:child_id, :date, :time_spent_sec, :carryover_sec,
                       :granted_sec, :remaining_sec, :last_tick, :updated_at,
                       :reported_settings, :monitor_version, :utc_offset_minutes,
                       :child_is_admin)
               ON CONFLICT (child_id, date) DO UPDATE SET
                   time_spent_sec = :time_spent_sec,
                   carryover_sec = :carryover_sec,
                   granted_sec = :granted_sec,
                   remaining_sec = :remaining_sec,
                   last_tick = :last_tick,
                   updated_at = :updated_at,
                   reported_settings = :reported_settings,
                   monitor_version = :monitor_version,
                   utc_offset_minutes = :utc_offset_minutes,
                   child_is_admin = :child_is_admin""",
            {
                "child_id": child_id,
                "date": sync_request.date,
                "time_spent_sec": sync_request.time_spent_sec,
                "carryover_sec": sync_request.carryover_sec,
                "granted_sec": sync_request.granted_sec,
                "remaining_sec": sync_request.remaining_sec,
                "last_tick": sync_request.last_tick,
                "updated_at": now,
                # NULL, not "null": a client too old to report settings must not
                # look like one reporting nothing in particular
                "reported_settings": (
                    None if reported_settings is None else json.dumps(reported_settings)
                ),
                "monitor_version": sync_request.monitor_version,
                "utc_offset_minutes": sync_request.utc_offset_minutes,
                "child_is_admin": sync_request.child_is_admin,
            },
        )
        # "Forgot administrator password" is sent once, and the next report says how it went
        asked = connection.execute(
            "SELECT make_admin FROM children WHERE id = :child_id", {"child_id": child_id}
        ).fetchone()["make_admin"]
        make_admin = False
        if asked is not None:
            if sync_request.child_is_admin:
                asked = None
                log.info(f"child {child_id} is an administrator again")
            elif asked == "wanted":
                make_admin, asked = True, "sent"
            elif asked == "sent":
                asked = "failed"
                log.warning(f"child {child_id} was not made an administrator")
            connection.execute(
                "UPDATE children SET make_admin = :asked WHERE id = :child_id",
                {"asked": asked, "child_id": child_id},
            )
        connection.executemany(
            """UPDATE grants SET acked_at = :now
               WHERE id = :grant_id AND child_id = :child_id AND acked_at IS NULL""",
            [
                {"now": now, "grant_id": grant_id, "child_id": child_id}
                for grant_id in sync_request.applied_grant_ids
            ],
        )
        pending = connection.execute(
            """SELECT id, seconds FROM grants
               WHERE child_id = :child_id AND acked_at IS NULL
               ORDER BY id""",
            {"child_id": child_id},
        ).fetchall()
        change_to_send = None
        wanted = wanted_settings(connection, child_id)
        if wanted is not None and wanted["outcome"] is None:
            outcome = sync_request.settings_change_outcome
            if outcome is not None and outcome.id == wanted["id"]:
                connection.execute(
                    """UPDATE settings_changes SET outcome = :outcome
                       WHERE id = :change_id""",
                    {"outcome": "taken" if outcome.taken else "refused", "change_id": wanted["id"]},
                )
                if outcome.taken:
                    log.info(f"child {child_id} took settings change {wanted['id']}")
                else:
                    log.warning(f"child {child_id} refused settings change {wanted['id']}")
            else:
                change_to_send = SettingsChange(
                    id=wanted["id"], settings=json.loads(wanted["settings"])
                )
    connection.close()
    # The event log has no acknowledgement field: this answer is it. The monitor
    # drops the entries only when the answer arrives, and sends them again
    # after any error.
    for entry in sync_request.event_log[:MAX_EVENTS_PRINTED]:
        # a line break inside an entry is marked, so no entry passes for a line of the server's own
        entry = entry[:MAX_EVENT_CHARS].replace("\r", "").replace("\n", "\n    | ")
        log.info(f"child {child_id} event: {entry}")
    unprinted = len(sync_request.event_log) - MAX_EVENTS_PRINTED
    if unprinted > 0:
        log.warning(f"child {child_id} sent {unprinted} more events, not printed")
    return SyncResponse(
        pending_grants=[PendingGrant(id=row["id"], seconds=row["seconds"]) for row in pending],
        settings_change=change_to_send,
        make_admin=make_admin,
    )


@app.post("/api/setup")
def setup(request: SetupRequest) -> SetupResponse:
    """The installer trades the setup code for the child's token and secret.
    The code stays good after the trade, for a parent who goes back in the
    installer or starts it again; the child's first sync ends it. One past its
    lifetime is as unknown as a wrong one. A child from before secrets gets one here,
    since the installer is about to write what the server says. The code is
    the only credential, and what keeps it from being guessed is the rate
    limit in front of the server and the day's budget of wrong codes."""
    if setups_paused():
        raise HTTPException(status_code=503, detail="setup is paused, try again tomorrow")
    lifetime_ago = (datetime.now(timezone.utc) - SETUP_CODE_LIFETIME).isoformat(timespec="seconds")
    connection = db.connect()
    with connection:
        child = connection.execute(
            """SELECT children.id, token, secret FROM setup_codes
               JOIN children ON children.id = child_id
               WHERE code = :code AND created_at > :lifetime_ago""",
            {"code": request.code.strip(), "lifetime_ago": lifetime_ago},
        ).fetchone()
        if child is not None:
            secret = child["secret"] or secrets.token_hex(16)
            connection.execute(
                "UPDATE children SET secret = :secret WHERE id = :child_id",
                {"secret": secret, "child_id": child["id"]},
            )
    connection.close()
    if child is None:
        log.warning("setup with an unknown or expired code")
        failed_setups_at.append(datetime.now(timezone.utc))
        if setups_paused():
            log.warning(f"{SETUP_FAILURES_PER_DAY} wrong setup codes within a day, setup paused")
        raise HTTPException(status_code=401, detail="unknown or expired code")
    log.info(f"child {child['id']} set up")
    return SetupResponse(token=child["token"], secret=secret)


def setups_paused() -> bool:
    day_ago = datetime.now(timezone.utc) - timedelta(days=1)
    while failed_setups_at and failed_setups_at[0] < day_ago:
        failed_setups_at.popleft()
    return len(failed_setups_at) >= SETUP_FAILURES_PER_DAY


@app.post("/api/extra-time")
def api_extra_time(http_request: Request, grant: ApiGrant) -> dict:
    """A program of the parent's adds extra time for the child whose API token
    it sends. The grant is one like the dashboard's: it waits for the monitor's
    next sync, and is by the parent whose token it is."""
    scheme, _, token = http_request.headers.get("authorization", "").partition(" ")
    connection = db.connect()
    try:
        with connection:
            api_token = connection.execute(
                "SELECT child_id, parent_id FROM api_tokens WHERE token = :token", {"token": token}
            ).fetchone()
            if scheme != "Bearer" or api_token is None:
                raise HTTPException(status_code=401, detail="unknown token")
            connection.execute(
                "INSERT INTO grants (child_id, granted_by, seconds, created_at) VALUES (?, ?, ?, ?)",
                (
                    api_token["child_id"],
                    api_token["parent_id"],
                    grant.minutes * 60,
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                ),
            )
    finally:
        connection.close()
    return {"minutes": grant.minutes}


@app.head("/install")
@app.get("/install")
def install(request: Request) -> HTMLResponse:
    """The address a parent types on the child's computer: the download, which
    follows every release, and the steps with it, at the screen they happen on."""
    return templates.TemplateResponse(
        request,
        "install.html",
        {
            "parent": parent_if_logged_in(request),
            "installer_url": INSTALLER_URL,
            "on_windows": "Windows" in request.headers.get("user-agent", ""),
        },
    )


@app.head("/linux")
@app.get("/linux")
def linux(request: Request) -> HTMLResponse:
    """The setup for Linux: the command, too long to type, to copy on the child's computer."""
    return templates.TemplateResponse(
        request, "linux.html", {"parent": parent_if_logged_in(request), "command": LINUX_COMMAND}
    )


@app.get("/extra-time-codes")
def extra_time_codes() -> FileResponse:
    """The offline code page, no login: it signs in the browser with a key the parent types."""
    return FileResponse(EXTRA_TIME_PAGE)


@app.get("/sitemap.xml")
def sitemap() -> Response:
    """The public pages, for search engines."""
    return Response(SITEMAP, media_type="application/xml")


@app.get("/robots.txt")
def robots() -> Response:
    """What crawlers may fetch, and where the sitemap is."""
    return Response(ROBOTS, media_type="text/plain")


@app.get("/favicon.ico")
def favicon() -> FileResponse:
    """The icon, for the browsers and crawlers that ask at the root whatever the page says."""
    return FileResponse(Path(__file__).parent / "static" / "favicon.ico")


@app.head("/health")
@app.get("/health")
def health() -> dict[str, str]:
    connection = db.connect()
    connection.execute("SELECT count(*) FROM children").fetchone()
    connection.close()
    return {"status": "ok"}


def parent_if_logged_in(request: Request) -> Parent | None:
    """For the pages a stranger may read too: the parent, or None."""
    try:
        return current_parent(request)
    except NotLoggedIn:
        return None


@app.head("/")
@app.get("/")
def index(request: Request, child_id: int | None = None) -> Response:
    """The dashboard for a parent; anyone else sees what enoughy is, right here.

    Shown in place, not redirected to /intro, so the address people link to
    is itself the front page a search engine indexes.
    """
    parent = parent_if_logged_in(request)
    if parent is None:
        if request.url.hostname == LOGIN_FIRST_HOST:
            return RedirectResponse("/login", status_code=303)
        return templates.TemplateResponse(request, "landing.html", {"parent": None})
    connection = db.connect()
    children = children_in_family(connection, parent.family_id, datetime.now(timezone.utc))
    selected_child = next(
        (child for child in children if child["id"] == child_id),
        children[0] if children else None,
    )
    if selected_child is None:
        waiting, status, week, settings, notes = [], None, None, None, False
    else:
        notes = in_first_week(connection, selected_child["id"])
        waiting = pending_grants(connection, selected_child["id"])
        status = last_seen(connection, selected_child["id"])
        week = last_week(connection, selected_child["id"], datetime.now(timezone.utc))
        settings = settings_view(connection, selected_child["id"])
    connection.close()
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "parent": parent,
            "children": children,
            "selected_child": selected_child,
            "pending_grants": waiting,
            "last_seen": status,
            "settings": settings,
            "week": week,
            "notes": notes,
        },
    )


@app.head("/intro")
@app.get("/intro")
def intro(request: Request) -> HTMLResponse:
    """The front page: a drawing, six lines and the links to the three pages behind it."""
    return templates.TemplateResponse(request, "landing.html", {"parent": parent_if_logged_in(request)})


@app.head("/cs")
@app.get("/cs")
def intro_cs(request: Request) -> HTMLResponse:
    """The front page in Czech, where enoughy.cz leads; the pages behind it are English."""
    return templates.TemplateResponse(request, "landing_cs.html", {"parent": parent_if_logged_in(request)})


@app.head("/how")
@app.get("/how")
def how(request: Request) -> HTMLResponse:
    """What enoughy does, the long version of the landing page's first line."""
    return templates.TemplateResponse(request, "how.html", {"parent": parent_if_logged_in(request)})


@app.head("/why")
@app.get("/why")
def why(request: Request) -> HTMLResponse:
    """Why this one and not Family Safety, the long version of the second line."""
    return templates.TemplateResponse(request, "why.html", {"parent": parent_if_logged_in(request)})


@app.head("/manual")
@app.get("/manual")
def manual(request: Request) -> HTMLResponse:
    """The parent's manual: the five steps of the setup first, then every part in detail."""
    return templates.TemplateResponse(request, "manual.html", {"parent": parent_if_logged_in(request)})


@app.head("/contact")
@app.get("/contact")
def contact(request: Request) -> HTMLResponse:
    """Where to write and who makes enoughy, then what helps it if somebody likes it."""
    return templates.TemplateResponse(request, "contact.html", {"parent": parent_if_logged_in(request)})


@app.get("/login")
def login_form(request: Request, logged_out: bool = False) -> HTMLResponse:
    """`logged_out` is how a wrong password typed to confirm something comes here."""
    next_path = request.query_params.get("next", "/")
    error = "That was not your password, so you are logged out. Nothing was changed." if logged_out else None
    return templates.TemplateResponse(
        request, "login.html", {"error": error, "next": local_path(next_path)}
    )


def logged_out_for_wrong_password(connection, request: Request, parent, next_path: str) -> RedirectResponse:
    """The answer to a wrong password where a logged-in parent is asked for it
    again: the session ends, and the next try is a login, which the server in
    front limits. So a browser left logged in gives one guess, not as many as
    somebody cares to make. After the login the parent is back at `next_path`."""
    log.warning(f"wrong password of parent {parent.id} to confirm, logged out")
    response = end_session(connection, request)
    response.headers["location"] = f"/login?logged_out=1&next={next_path}"
    return response


def parent_logging_in(login: str, password: str) -> Parent | None:
    """With a connection of its own, since it runs in a thread. A failure is
    logged without the login as typed: people sometimes type the password there."""
    connection = db.connect()
    try:
        parent = parent_from_credentials(connection, login, password)
        if parent is None:
            row = connection.execute("SELECT id FROM parents WHERE login = ? COLLATE NOCASE", (login,)).fetchone()
            log.warning(f"failed login of parent {row['id']}" if row else "failed login, no such login")
        return parent
    finally:
        connection.close()


@app.post("/login")
async def login(request: Request) -> Response:
    form = await request.form()
    # in a thread: bcrypt takes ~100 ms, and the devices' syncs must not wait for it
    parent = await asyncio.to_thread(parent_logging_in, form.get("login", "").strip(), form.get("password", ""))
    if parent is None:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": "Wrong login or password.", "next": local_path(form.get("next", "/"))},
            status_code=401,
        )
    log.info(f"parent {parent.id} logged in")
    connection = db.connect()
    response = start_session(connection, parent.id, form.get("next", "/"))
    connection.close()
    return response


@app.get("/register")
def register_form(request: Request, invitation: str = "") -> HTMLResponse:
    if not invited(invitation):
        return by_invitation_only(request)
    if registration_full():
        return paused_for_today(request)
    return templates.TemplateResponse(
        request, "register.html", {"error": None, "invitation": invitation}
    )


def invited(invitation: str) -> bool:
    """Registration is open while ENOUGHY_INVITE is unset; otherwise the link
    handed out by the maintainer carries the value, and the form passes it on."""
    wanted = os.environ.get("ENOUGHY_INVITE")
    return not wanted or hmac.compare_digest(invitation, wanted)


def by_invitation_only(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "register.html", {"closed": True}, status_code=403)


def registration_full() -> bool:
    day_ago = datetime.now(timezone.utc) - timedelta(days=1)
    while registered_at and registered_at[0] < day_ago:
        registered_at.popleft()
    return len(registered_at) >= REGISTRATIONS_PER_DAY


def paused_for_today(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "register.html", {"full": True}, status_code=503)


def new_parent(login: str, password: str) -> int:
    """With a connection of its own, since it runs in a thread."""
    connection = db.connect()
    try:
        return add_parent.add_parent(connection, login, password)
    finally:
        connection.close()


def registration_faults(login: str, password: str, password_again: str) -> list[str]:
    """Everything wrong with the form, said at once and the login first: a
    parent who fights the password should not hear only then that the login
    was taken all along. A family's name is as taken as a parent's login, see
    add_parent. With a connection of its own, since it runs in a thread."""
    connection = db.connect()
    try:
        taken = connection.execute(
            """SELECT 1 FROM parents WHERE login = :login COLLATE NOCASE
               UNION ALL SELECT 1 FROM families WHERE name = :login""",
            {"login": login},
        ).fetchone()
    finally:
        connection.close()
    fault = add_parent.password_fault(password, login)
    # the first letter only: capitalize() would lower a second sentence's
    return (
        ([f"{login} is taken."] if taken else [])
        + (["The two passwords differ."] if password != password_again else [])
        + ([fault[:1].upper() + fault[1:] + "."] if fault else [])
    )


@app.post("/register")
async def register(request: Request) -> Response:
    form = await request.form()
    invitation = form.get("invitation", "")
    if not invited(invitation):
        return by_invitation_only(request)
    if registration_full():
        return paused_for_today(request)
    login = form.get("login", "").strip()
    password = form.get("password", "")

    def form_again(error: str) -> HTMLResponse:
        """With the login as typed, so only the password is typed again."""
        return templates.TemplateResponse(
            request, "register.html", {"error": error, "invitation": invitation, "login": login}, status_code=400
        )

    if form.get("website", ""):
        # the field no person sees: a robot that fills every field filled it.
        # The form comes back, in case a browser's autofill did it for a person.
        log.warning("registration with the hidden field filled, refused")
        return form_again("That did not go through.\nPlease type the fields yourself and try again.")
    # in threads, as the login is: the password is weighed, and then hashed
    faults = await asyncio.to_thread(registration_faults, login, password, form.get("password_again", ""))
    if faults:
        return form_again("\n".join(faults))
    try:
        parent_id = await asyncio.to_thread(new_parent, login, password)
    except ValueError as error:  # a login that is empty or too long, which the form does not send
        return form_again(str(error)[:1].upper() + str(error)[1:] + ".")
    except sqlite3.IntegrityError:  # taken in the meantime
        return form_again(f"{login} is taken.")
    log.info(f"parent {parent_id} registered as {login!r}")
    registered_at.append(datetime.now(timezone.utc))
    if registration_full():
        log.warning(f"{REGISTRATIONS_PER_DAY} parents registered within a day, registration paused")
    connection = db.connect()
    response = start_session(connection, parent_id, next_path="/parent")
    connection.close()
    return response


@app.get("/logout")
def logout(request: Request) -> RedirectResponse:
    connection = db.connect()
    response = end_session(connection, request)
    connection.close()
    return response


@app.get("/parent")
def parent_page(request: Request) -> HTMLResponse:
    """The parent's own page: the children and what is done to them, and the way out."""
    return render_parent_page(request, current_parent(request))


def render_parent_page(
    request: Request, parent, new_api_token: tuple | None = None
) -> HTMLResponse:
    """`new_api_token` is a child's id and the token just made for them: the
    page shows a token this once and never again."""
    connection = db.connect()
    children = children_in_family(connection, parent.family_id, datetime.now(timezone.utc))
    family = connection.execute(
        "SELECT name FROM families WHERE id = ?", (parent.family_id,)
    ).fetchone()["name"]
    with_api_token = {  # the children this parent has a token for
        row["child_id"]
        for row in connection.execute(
            "SELECT child_id FROM api_tokens WHERE parent_id = ?", (parent.id,)
        )
    }
    connection.close()
    return templates.TemplateResponse(
        request,
        "parent.html",
        {
            "parent": parent,
            "children": children,
            "with_api_token": with_api_token,
            "new_api_token": new_api_token,
            "lifetime_hours": SETUP_CODE_LIFETIME // timedelta(hours=1),
            "family": family,
        },
    )


@app.post("/family/delete")
async def delete_family(request: Request) -> Response:
    """The whole family off the server, for good. The password is asked again:
    a browser stays logged in for months, and this cannot be taken back. A
    wrong one logs the parent out. The
    monitors still installed are refused at their next sync and go on offline."""
    parent = current_parent(request)
    form = await request.form()
    connection = db.connect()
    try:
        if parent_from_credentials(connection, parent.login, form.get("password", "")) is None:
            return logged_out_for_wrong_password(connection, request, parent, "/parent")
        remove_family.remove_family(connection, parent.family_id)
        log.info(f"family {parent.family_id} removed by parent {parent.id}")
        return end_session(connection, request)  # to the front page, without the cookie
    finally:
        connection.close()


@app.post("/children")
async def create_child(request: Request) -> RedirectResponse:
    parent = current_parent(request)
    form = await request.form()
    name = form.get("name", "").strip()
    connection = db.connect()
    try:
        add_child.add_child(connection, parent.family_id, name)
        child_id = connection.execute("SELECT last_insert_rowid()").fetchone()[0]
        make_setup_code(connection, child_id, datetime.now(timezone.utc))
        log.info(f"child {child_id} added to family {parent.family_id}")
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=400, detail=f"you already have a child named {name}")
    finally:
        connection.close()
    return RedirectResponse("/parent", status_code=303)


@app.post("/children/setup-code")
async def new_setup_code(request: Request) -> RedirectResponse:
    """For a code that was let expire, or a reinstall of an existing child."""
    parent = current_parent(request)
    form = await request.form()
    connection = db.connect()
    try:
        child = require_child_in_family(connection, int(form.get("child_id", 0)), parent.family_id)
        make_setup_code(connection, child["id"], datetime.now(timezone.utc))
    finally:
        connection.close()
    return RedirectResponse("/parent", status_code=303)


@app.post("/children/api-token")
async def new_api_token(request: Request) -> HTMLResponse:
    """The parent's token for /api/extra-time for this child, in place of the
    one they had, which stops working: that is how one is revoked. The other
    parents' tokens for the child stay. The answer is the parent's page with
    the token on it, the only time it is shown."""
    parent = current_parent(request)
    form = await request.form()
    token = secrets.token_hex(16)
    connection = db.connect()
    try:
        child = require_child_in_family(connection, int(form.get("child_id", 0)), parent.family_id)
        with connection:
            connection.execute(
                "INSERT OR REPLACE INTO api_tokens (child_id, parent_id, token, created_at)"
                " VALUES (?, ?, ?, ?)",
                (
                    child["id"],
                    parent.id,
                    token,
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                ),
            )
    finally:
        connection.close()
    return render_parent_page(request, parent, new_api_token=(child["id"], token))


@app.get("/forgot-admin-password")
def forgot_admin_password(request: Request) -> HTMLResponse:
    """For a parent who forgot the administrator password of the child's
    computer: a button per child, and what to do once it has worked. No page
    links here, only the instructions: most parents never need it."""
    parent = current_parent(request)
    connection = db.connect()
    children = children_in_family(connection, parent.family_id, datetime.now(timezone.utc))
    connection.close()
    return templates.TemplateResponse(
        request, "forgot_admin_password.html", {"parent": parent, "children": children}
    )


@app.post("/children/make-admin")
async def ask_to_make_admin(request: Request) -> RedirectResponse:
    """The button of that page: at its next sync the monitor makes the child an
    administrator again, as before the install, and the parent sets a new
    password from there. The parent's own password is asked again: a browser
    stays logged in for months, and a child at it could lift their own limits.
    A wrong one logs the parent out."""
    parent = current_parent(request)
    form = await request.form()
    connection = db.connect()
    try:
        child = require_child_in_family(connection, int(form.get("child_id", 0)), parent.family_id)
        if parent_from_credentials(connection, parent.login, form.get("password", "")) is None:
            return logged_out_for_wrong_password(connection, request, parent, "/forgot-admin-password")
        with connection:
            connection.execute("UPDATE children SET make_admin = 'wanted' WHERE id = ?", (child["id"],))
        log.info(f"child {child['id']} is to be an administrator, asked by parent {parent.id}")
    finally:
        connection.close()
    return RedirectResponse("/forgot-admin-password", status_code=303)


@app.post("/children/delete")
async def delete_child(request: Request) -> RedirectResponse:
    """The child and everything the server holds about them. The monitor on
    their machine, if any, is refused at its next sync and goes on offline."""
    parent = current_parent(request)
    form = await request.form()
    connection = db.connect()
    try:
        child = require_child_in_family(connection, int(form.get("child_id", 0)), parent.family_id)
        with connection:
            for table in ("status", "grants", "settings_changes", "setup_codes", "api_tokens", "children"):
                connection.execute(
                    f"DELETE FROM {table} WHERE {'id' if table == 'children' else 'child_id'} = :child_id",
                    {"child_id": child["id"]},
                )
        log.info(f"child {child['id']} deleted from family {parent.family_id}")
    finally:
        connection.close()
    return RedirectResponse("/parent", status_code=303)


@app.get("/codes")
def codes_page(request: Request, child_id: int | None = None) -> HTMLResponse:
    parent = current_parent(request)
    connection = db.connect()
    children = children_with_codes(connection, parent.family_id)
    connection.close()
    selected_child = next(
        (child for child in children if child["id"] == child_id),
        children[0] if children else None,
    )
    return templates.TemplateResponse(
        request,
        "codes.html",
        {
            "parent": parent,
            "children": children,
            "selected_child": selected_child,
            "date": datetime.now(DISPLAY_TIMEZONE).date().isoformat(),
            "minutes": 60,
            "code": None,
        },
    )


@app.post("/codes")
async def make_code(request: Request) -> HTMLResponse:
    """A code for the day in the form, today unless the parent picked one,
    signed here so the secret stays on the server."""
    parent = current_parent(request)
    form = await request.form()
    kind = "nonight" if form.get("kind") == "nonight" else "time"
    try:
        child_id = int(form["child_id"])
        minutes = int(form.get("minutes", "")) if kind == "time" else 0
        if kind == "time" and minutes < 1:
            raise ValueError
        date = form.get("date", "").strip() or datetime.now(DISPLAY_TIMEZONE).date().isoformat()
        date = datetime.fromisoformat(date).date().isoformat()
    except (KeyError, ValueError, IndexError):
        raise HTTPException(status_code=400, detail="child_id and minutes must be whole numbers, date a day")
    connection = db.connect()
    try:
        child = require_child_in_family(connection, child_id, parent.family_id)
        if child["secret"] is None:
            raise HTTPException(status_code=404, detail="no secret for this child")
        children = children_with_codes(connection, parent.family_id)
    finally:
        connection.close()
    what = "nn" if kind == "nonight" else str(minutes)
    code = extra_time_code(child["secret"], date, what)
    return templates.TemplateResponse(
        request,
        "codes.html",
        {
            "parent": parent,
            "children": children,
            "selected_child": child,
            "date": date,
            "minutes": minutes or 60,
            "code": {"kind": kind, "text": code},
        },
    )


@app.post("/grants")
async def create_grant(request: Request) -> RedirectResponse:
    parent = current_parent(request)
    form = await request.form()
    try:
        child_id = int(form["child_id"])
        seconds = int(form["minutes"]) * 60
    except (KeyError, ValueError):
        raise HTTPException(status_code=400, detail="child_id and minutes must be whole numbers")
    if abs(seconds) > 10**9:  # as a sync's seconds; past what SQLite holds it would be an error, not an answer
        raise HTTPException(status_code=400, detail="that is too many minutes")
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    connection = db.connect()
    try:
        require_child_in_family(connection, child_id, parent.family_id)
        with connection:
            connection.execute(
                """INSERT INTO grants (child_id, granted_by, seconds, created_at)
                   VALUES (:child_id, :granted_by, :seconds, :created_at)""",
                {
                    "child_id": child_id,
                    "granted_by": parent.id,
                    "seconds": seconds,
                    "created_at": created_at,
                },
            )
    finally:
        connection.close()
    target = request.url_for("index").include_query_params(child_id=child_id)
    return RedirectResponse(str(target), status_code=303)


@app.get("/settings")
def settings_page(request: Request, child_id: int) -> HTMLResponse:
    parent = current_parent(request)
    connection = db.connect()
    try:
        child = require_child_in_family(connection, child_id, parent.family_id)
        view = settings_view(connection, child_id)
        fields = settings_fields(connection, child_id)
        notes = in_first_week(connection, child_id)
    finally:
        connection.close()
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "parent": parent,
            "child": child,
            "settings": view,
            "fields": fields,
            "notes": notes,
        },
    )


@app.post("/settings")
async def change_settings(request: Request) -> RedirectResponse:
    parent = current_parent(request)
    form = await request.form()
    try:
        child_id = int(form["child_id"])
    except (KeyError, ValueError):
        raise HTTPException(status_code=400, detail="child_id must be a whole number")
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    connection = db.connect()
    try:
        require_child_in_family(connection, child_id, parent.family_id)
        # the child's report names the settings; the form must answer all of
        # them, since a change is every setting the parent wants, never a subset
        reported = child_reported_settings(connection, child_id)
        if reported is None:
            raise HTTPException(status_code=409, detail="this monitor has never reported settings")
        try:
            new_settings = {name: setting_from_form(name, form) for name in reported}
        except (KeyError, ValueError):
            raise HTTPException(
                status_code=400,
                detail="every setting needs a value: a number of minutes, or JSON like 3600 or true",
            )
        # A setting without a widget is whatever JSON the form sends, and the
        # names are the child's own report, so the whole change has the end
        # that a report has.
        if len(json.dumps(new_settings)) > MAX_REPORTED_SETTINGS_CHARS:
            raise HTTPException(status_code=400, detail="these settings are too long")
        # Any value goes through: the widgets convert shape, minutes to seconds,
        # and hold no opinion on ranges. The monitor's ranges and types are its
        # own, and the server talks to monitors of several versions at once. A
        # value the monitor will not take comes back refused, and is shown as sent.
        with connection:
            connection.execute(
                """INSERT INTO settings_changes (child_id, changed_by, settings, created_at)
                   VALUES (:child_id, :changed_by, :settings, :created_at)""",
                {
                    "child_id": child_id,
                    "changed_by": parent.id,
                    "settings": json.dumps(new_settings),
                    "created_at": created_at,
                },
            )
    finally:
        connection.close()
    target = request.url_for("settings_page").include_query_params(child_id=child_id)
    return RedirectResponse(str(target), status_code=303)


@app.get("/export/grants")
def export_grants(request: Request, child_id: int) -> Response:
    parent = current_parent(request)
    connection = db.connect()
    try:
        child_name = require_child_in_family(connection, child_id, parent.family_id)["name"]
        rows = connection.execute(
            """SELECT grants.id, grants.seconds, grants.created_at, grants.acked_at, parents.login
               FROM grants
               JOIN parents ON parents.id = grants.granted_by
               WHERE grants.child_id = :child_id
               ORDER BY grants.id""",
            {"child_id": child_id},
        ).fetchall()
    finally:
        connection.close()
    return csv_download(
        filename=export_filename(child_name, "grants"),
        header=["id", "minutes", "granted by", "created (UTC)", "applied (UTC)"],
        rows=[
            [
                row["id"],
                row["seconds"] // 60,
                row["login"],
                formatted_utc_time(row["created_at"]),
                formatted_utc_time(row["acked_at"]) if row["acked_at"] else "",
            ]
            for row in rows
        ],
    )


@app.get("/export/screen-time")
def export_screen_time(request: Request, child_id: int) -> Response:
    parent = current_parent(request)
    connection = db.connect()
    try:
        child_name = require_child_in_family(connection, child_id, parent.family_id)["name"]
        rows = connection.execute(
            """SELECT date, time_spent_sec, carryover_sec, granted_sec, remaining_sec,
                      last_tick
               FROM status
               WHERE child_id = :child_id
               ORDER BY date""",
            {"child_id": child_id},
        ).fetchall()
    finally:
        connection.close()
    return csv_download(
        filename=export_filename(child_name, "screen-time"),
        header=[
            "date",
            "time_spent_sec",
            "carryover_sec",
            "granted_sec",
            "remaining_sec",
            "last_tick (device clock)",
        ],
        rows=[
            [
                row["date"],
                row["time_spent_sec"],
                row["carryover_sec"],
                row["granted_sec"],
                row["remaining_sec"],
                row["last_tick"] or "",
            ]
            for row in rows
        ],
    )
