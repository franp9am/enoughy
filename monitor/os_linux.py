"""Linux, through systemd and nothing of one desktop or one distribution: logind
for who is at the screen, the desktop's notifications for a message, a
transient timer for the shutdown's countdown, the display manager for the
login screen. The one desktop asked anything is Hyprland, whether its screen is
locked, since it never tells logind. The monitor runs as root."""
import json
import pwd
import socket
import subprocess
import urllib.request
from http.client import HTTPException
from pathlib import Path
from typing import Optional

SHUTDOWN_UNIT = "enoughy-shutdown"  # the countdown: a timer and the service it starts
COMMAND_TIMEOUT_SECONDS = 10  # a tool that hangs must not stall the check loop
SESSION_PROPERTIES = ("Id", "Name", "Class", "Active", "LockedHint", "Remote")
RUNTIME_DIR = Path("/run/user")
HYPRLAND_TIMEOUT_SECONDS = 2  # a desktop that hangs must not stall the check loop
# How a display manager is asked for its login screen, the session left running
# behind it: GDM's own way, then the one LightDM and SDDM share.
LOGIN_SCREEN_CALLS = (
    ("org.gnome.DisplayManager", "/org/gnome/DisplayManager/LocalDisplayFactory",
     "org.gnome.DisplayManager.LocalDisplayFactory", "CreateTransientDisplay"),
    ("org.freedesktop.DisplayManager", "/org/freedesktop/DisplayManager/Seat0",
     "org.freedesktop.DisplayManager.Seat", "SwitchToGreeter"),
)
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


def _hyprland_says_locked(user: str) -> bool:
    """Hyprland's locker never sets logind's mark, so Hyprland is asked, on
    its socket in the user's runtime folder. The folder is the child's, and
    anything may sit there and answer: see `user_logged_in` for why that is
    no harm. Whatever goes wrong is "not locked"."""
    try:
        sockets = sorted((RUNTIME_DIR / str(pwd.getpwnam(user).pw_uid) / "hypr").glob("*/.socket.sock"))
    except (KeyError, OSError):
        return False
    for path in sockets:
        try:
            with socket.socket(socket.AF_UNIX) as asked:
                asked.settimeout(HYPRLAND_TIMEOUT_SECONDS)
                asked.connect(str(path))
                asked.sendall(b"j/locked")
                if json.loads(asked.recv(4096))["locked"] is True:
                    return True
        except (OSError, ValueError, KeyError, TypeError):
            continue  # nobody behind it, no answer in time, or an answer that is none
    return False


def _show_login_screen() -> None:
    """Asks the display manager for its login screen. Where there is none, or
    it refuses, the session stays in front and goes on counting."""
    for call in LOGIN_SCREEN_CALLS:
        try:
            if _run(["busctl", "--system", "call", *call]).returncode == 0:
                return
        except OSError:
            pass


def user_logged_in(user: str) -> bool:
    """Whether that user's session is the one on the screen. That is logind's
    own word, and the child cannot bend it: a session that is not in front has
    no screen and no keyboard.

    "Locked" is another matter, the desktop's word or a mark the session's own
    user sets with one command, so it stops no count by itself. Instead a
    session that says it is locked has the screen taken from it: the login
    screen comes up, and from the next look on the session is not in front.
    A child who only says "locked" gets the login screen for it, so the lie
    buys nothing, and for the same reason anybody's word for it will do.

    Without an answer from logind it errs towards "the child is here" rather
    than towards unlimited screen time."""
    try:
        sessions = [s for s in _sessions() if _in_front(s) and s.get("Name") == user]
    except OSError:
        return True
    if sessions and (any(s.get("LockedHint") == "yes" for s in sessions) or _hyprland_says_locked(user)):
        _show_login_screen()
    return bool(sessions)


def someone_else_at_screen(users: list) -> Optional[str]:
    """The name of somebody who is none of those users at an unlocked screen,
    or None. Here the mark is believed, since a child cannot set another's:
    switching to a parent's locked screen must not call the shutdown off. Nor
    must a parent looking in over ssh, whose session is not the screen."""
    try:
        others = [s.get("Name") for s in _sessions()
                  if _in_front(s) and s.get("Name") not in users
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


def log_off(user: str) -> None:
    """Nothing to do: the countdown is the system's, and nothing of the child's stops it."""


def is_administrator(user: str) -> Optional[bool]:
    """Not told here: the setup makes no administrator and unmakes none."""
    return None


def make_administrator(user: str) -> None:
    raise OSError("only on Windows")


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
