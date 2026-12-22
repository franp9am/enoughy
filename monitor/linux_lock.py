"""Whether a screen is locked, asked of the desktop itself. logind's own mark
will not do: a session's user sets it with one command. So the answer is taken
only from the program that owns the screen, and only after a look at who it is.
Used where the parent chose that a locked screen does not count; every doubt
ends in "not locked", which is the answer that goes on counting."""
import json
import os
import pwd
import socket
import stat
import struct
import subprocess
from pathlib import Path
from typing import Optional

PROC = Path("/proc")
RUNTIME_DIR = Path("/run/user")
INPUT_DEVICE_MAJOR = 13  # the keyboards and mice of /dev/input
ANSWER_TIMEOUT_SECONDS = 2  # a desktop that hangs must not stall the check loop


def _hyprland_locked(pid: int, uid: int) -> bool:
    """Hyprland answers on a socket in the user's runtime folder. The folder is
    the child's, so anything may sit there: only the socket whose other end is
    that very process is asked."""
    for path in sorted((RUNTIME_DIR / str(uid) / "hypr").glob("*/.socket.sock")):
        try:
            with socket.socket(socket.AF_UNIX) as asked:
                asked.settimeout(ANSWER_TIMEOUT_SECONDS)
                asked.connect(str(path))
                credentials = asked.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
                if struct.unpack("3i", credentials)[0] != pid:
                    continue
                asked.sendall(b"j/locked")
                return json.loads(asked.recv(4096))["locked"] is True
        except (OSError, ValueError, KeyError, TypeError):
            continue  # nobody behind it, no answer in time, or an answer that is none
    return False


def _ask_on_the_bus(uid: int, destination: str, path: str, interface: str, method: str, *arguments: str) -> Optional[str]:
    """The answer to one call on that user's message bus as `busctl` prints
    it, a type and a value, or None. The bus takes its own user alone, not even
    root, so the question goes out as the user."""
    try:
        asked = subprocess.run(
            ["runuser", "-u", pwd.getpwuid(uid).pw_name, "--",
             "busctl", f"--address=unix:path={RUNTIME_DIR / str(uid) / 'bus'}",
             "call", destination, path, interface, method, *arguments],
            capture_output=True, text=True, timeout=ANSWER_TIMEOUT_SECONDS)
    except (OSError, KeyError, subprocess.TimeoutExpired):
        return None
    return asked.stdout.strip() if asked.returncode == 0 else None


# The shell's name for its lock screen: its own since GNOME 49 or so, where
# the old one went to a helper that only passes the question on; before that the old one.
GNOME_LOCK_SCREEN_NAMES = ("org.gnome.Shell.ScreenShield", "org.gnome.ScreenSaver")


def _gnome_locked(pid: int, uid: int) -> bool:
    """GNOME's shell answers for its lock screen on the user's message bus,
    under a name another process may hold. So the bus is asked first who has
    the name, and only that very process, the one that owns the screen, is asked.
    Its yes covers the lock screen shown without a password too, which is what
    GNOME puts over a screen left alone where the automatic lock is off."""
    bus = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus")
    for name in GNOME_LOCK_SCREEN_NAMES:
        owner = _ask_on_the_bus(uid, *bus, "GetNameOwner", "s", name) or ""
        if not (owner.startswith('s ":') and owner.endswith('"')):
            continue
        connection = owner[len('s "'):-1]  # of that process for as long as it lives, and never given out again
        if _ask_on_the_bus(uid, *bus, "GetConnectionUnixProcessID", "s", connection) == f"u {pid}":
            return _ask_on_the_bus(uid, connection, "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver", "GetActive") == "b true"
    return False


def _plasma_locked(pid: int, uid: int) -> bool:
    """Not written yet. KDE's lock screen answers as `org.freedesktop.ScreenSaver`,
    from another process than the one that owns the screen."""
    return False


# The programs that own a screen, by the file they run from, and how each is
# asked. A desktop that is not here has no locked screen as far as this goes.
COMPOSITORS = {
    "/usr/bin/Hyprland": _hyprland_locked,
    "/usr/bin/gnome-shell": _gnome_locked,
    "/usr/bin/kwin_wayland": _plasma_locked,
}


def _display_session(uid: int) -> Optional[str]:
    """The session logind takes a user's services to belong to."""
    try:
        shown = subprocess.run(["loginctl", "show-user", str(uid), "--property=Display", "--value"],
                               capture_output=True, text=True, timeout=ANSWER_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return shown.stdout.strip() or None


def _session_of(pid: int, uid: int) -> Optional[str]:
    """The session a process belongs to, by logind's own rule: the scope of a
    session it was started in, or for a service of the user (a desktop started
    by uwsm is one) the user's display session. A user cannot move a process
    into a session's scope."""
    names = (PROC / str(pid) / "cgroup").read_text(encoding="ascii").replace("\n", "/").split("/")
    for name in names:
        if name.startswith("session-") and name.endswith(".scope"):
            return name[len("session-"):-len(".scope")]
    if f"user@{uid}.service" in names:
        return _display_session(uid)
    return None


def _holds_an_input_device(pid: int) -> bool:
    """logind hands the keyboard and the mouse to the one program in control of
    a session. One started in a window of another has none."""
    folder = PROC / str(pid) / "fd"
    for name in os.listdir(folder):
        try:
            opened = (folder / name).stat()
        except OSError:
            continue  # closed meanwhile
        if stat.S_ISCHR(opened.st_mode) and os.major(opened.st_rdev) == INPUT_DEVICE_MAJOR:
            return True
    return False


def _screen_owners(session_id: str, uid: int) -> list:
    """Each process of that user that owns the screen of that session, with the
    way to ask it: it runs the very file of a known desktop (the same file, not
    one of the same name in a namespace of the user's making), holds an input
    device, and belongs to the session."""
    owners = []
    for entry in PROC.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
            program = os.readlink(entry / "exe")
            if program not in COMPOSITORS or not os.path.samestat((entry / "exe").stat(), os.stat(program)):
                continue
            pid = int(entry.name)
            if _holds_an_input_device(pid) and _session_of(pid, uid) == session_id:
                owners.append((pid, COMPOSITORS[program]))
        except OSError:
            continue  # ended meanwhile
    return owners


def screen_locked(session_id: str, uid: int) -> bool:
    """Whether the screen of that session, of that user, is locked. False for
    a desktop nobody here knows how to ask, and when two answer differently."""
    try:
        owners = _screen_owners(session_id, uid)
    except OSError:
        return False
    return bool(owners) and all(ask(pid, uid) for pid, ask in owners)


if __name__ == "__main__":
    # sudo python3 linux_lock.py <account>: what the monitor would see right now, for a look when it goes wrong
    import sys
    account = pwd.getpwnam(sys.argv[1])
    listed = subprocess.run(["loginctl", "list-sessions", "--no-legend"], capture_output=True, text=True).stdout
    for session in (line.split()[0] for line in listed.splitlines() if line.split()[2:3] == [account.pw_name]):
        owners = [(pid, ask.__name__) for pid, ask in _screen_owners(session, account.pw_uid)]
        print(f"session {session}: asked {owners or 'nobody'}, locked: {screen_locked(session, account.pw_uid)}")
