"""Linux, through systemd and nothing of one desktop or one distribution: logind
for who is at the screen, the desktop's notifications for a message, a
transient timer for the shutdown's countdown. The one thing a desktop is asked,
whether its screen is locked, is in linux_lock.py. The monitor runs as root."""
import pwd
import subprocess
import urllib.request
from http.client import HTTPException
from pathlib import Path
from typing import Optional

import linux_lock
from config import DATA_DIR

SHUTDOWN_UNIT = "enoughy-shutdown"  # the countdown: a timer and the service it starts
COMMAND_TIMEOUT_SECONDS = 10  # a tool that hangs must not stall the check loop
SESSION_PROPERTIES = ("Id", "Name", "Class", "Active", "LockedHint", "Remote")
LOCKED_SCREEN_FILE = "LOCKED_SCREEN"  # in a child's data folder: `counts` or `free`, the parent's answer at the setup
DOWNLOAD_TIMEOUT_SECONDS = 30
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024  # a release is a few dozen kilobytes; more is no release


def _run(command: list) -> subprocess.CompletedProcess:
    """Raises OSError alone, also for a tool that does not come back."""
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=COMMAND_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise OSError(f"{command[0]} gave no answer") from error


def _sessions() -> list[dict]:
    """The properties above of every session logind has. Raises when logind
    will not answer, which must never read as a screen nobody is at."""
    listed = _run(["loginctl", "list-sessions", "--no-legend"])
    if listed.returncode != 0:
        raise OSError(f"loginctl: {listed.stderr.strip()}")
    sessions = []
    for line in listed.stdout.splitlines():
        if not line.split():
            continue
        shown = _run(["loginctl", "show-session", line.split()[0],
                      *(f"--property={name}" for name in SESSION_PROPERTIES)])
        if shown.returncode != 0:
            continue  # ended between the list and this call, which is ordinary at logout
        sessions.append(dict(pair.split("=", 1) for pair in shown.stdout.splitlines() if "=" in pair))
    return sessions


def _in_front(session: dict) -> bool:
    """Somebody's own session, and the one on the screen. A session switched
    away from is not active, the login screen is of class `greeter`, and the
    user's service manager of class `manager`."""
    return session.get("Class") == "user" and session.get("Active") == "yes"


def _locked_screen_counts(user: str) -> bool:
    """The parent's answer at the setup; without one it counts."""
    try:
        return (DATA_DIR / user / LOCKED_SCREEN_FILE).read_text(encoding="ascii").strip() != "free"
    except (OSError, ValueError):
        return True


def user_logged_in(user: str) -> bool:
    """Whether that user's session is the one on the screen. A locked screen
    counts unless the parent chose otherwise, and then logind's mark is still
    not believed: a session's own user sets it with one command, so a child
    could stop the count and play on. The desktop itself is asked instead, and
    one that cannot be asked is not locked. Without an answer from logind it
    errs towards "the child is here" rather than towards unlimited screen time."""
    try:
        sessions = [s for s in _sessions() if _in_front(s) and s.get("Name") == user]
    except OSError:
        return True
    if not sessions or _locked_screen_counts(user):
        return bool(sessions)
    try:
        uid = pwd.getpwnam(user).pw_uid
    except KeyError:
        return True
    return not all(linux_lock.screen_locked(s.get("Id", ""), uid) for s in sessions)


def another_user_at_screen(user: str) -> Optional[str]:
    """The name of somebody other than that user at an unlocked screen, or
    None. Here the mark is believed, since the child cannot set another's:
    switching to a parent's locked screen must not call the shutdown off. Nor
    must a parent looking in over ssh, whose session is not the screen."""
    try:
        others = [s.get("Name") for s in _sessions()
                  if _in_front(s) and s.get("Name") != user
                  and s.get("LockedHint") != "yes" and s.get("Remote") != "yes"]
    except OSError:
        return None
    return others[0] if others else None


def notify(message: str, user: str) -> None:
    """A notification on that user's desktop, which stays until dismissed.
    It is sent as the user, on the message bus of their login; where they are
    not logged in there is no bus, and nothing to tell anyway."""
    try:
        uid = pwd.getpwnam(user).pw_uid
        _run(["runuser", "-u", user, "--",
              "env", f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus",
              "notify-send", "--app-name=Enoughy", "--urgency=critical", "Enoughy", message])
    except Exception:
        pass  # not critical


def notify_shutdown(message: str, delay_seconds: int, user: str) -> None:
    """The reason and how long is left, which nothing else here tells the child."""
    left = f"{delay_seconds // 60} min" if delay_seconds >= 60 else f"{delay_seconds} s"
    notify(f"{message} → ⏻ {left}", user)


def order_shutdown(delay_seconds: int) -> None:
    """Powers off once the delay is over, whatever an app has to say about it;
    returns at once. The child cannot stop the timer: it is the system's."""
    abort_shutdown()  # a timer left from an earlier order would refuse the name
    poweroff = ["systemctl", "poweroff", "--check-inhibitors=no"]
    if delay_seconds <= 0:
        _run(poweroff)
        return
    _run(["systemd-run", f"--unit={SHUTDOWN_UNIT}", f"--on-active={delay_seconds}s",
          "--timer-property=AccuracySec=1s", *poweroff])


def abort_shutdown() -> None:
    """Fails without a word when no shutdown is ordered."""
    _run(["systemctl", "stop", f"{SHUTDOWN_UNIT}.timer", f"{SHUTDOWN_UNIT}.service"])
    _run(["systemctl", "reset-failed", f"{SHUTDOWN_UNIT}.timer", f"{SHUTDOWN_UNIT}.service"])


def download(url: str, target: Path) -> None:
    """Raises ConnectionError when it does not come."""
    try:
        with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as answer:
            content = answer.read(MAX_DOWNLOAD_BYTES + 1)
    except (OSError, HTTPException) as error:
        raise ConnectionError(f"no {url}: {error!r}") from error  # with the reason: the updater reports it
    if len(content) > MAX_DOWNLOAD_BYTES:
        raise ValueError(f"{url} is too large to be a release")
    target.write_bytes(content)
