"""Windows: the session API for who is at the screen, a message box, shutdown.exe,
PowerShell for a download, the account API for the Administrators group."""
import ctypes
import os
import subprocess
from ctypes import wintypes
from pathlib import Path
from typing import Optional

WTS_CURRENT_SERVER = None  # the C macro is a null handle, and ctypes passes None as one
WTS_SESSION_INFO_EX = 25  # the info class that carries the lock state
WTS_ACTIVE = 0  # a disconnected session is nobody sitting at the screen
WTS_LOCKED = 0  # the one session flag that means locked; reversed on windows 7
SESSION_GONE = (2, 7022)  # ERROR_FILE_NOT_FOUND, ERROR_CTX_WINSTATION_NOT_FOUND
MESSAGE_BOX_OK = 0
NO_TIMEOUT = 0
WAIT_FOR_CLICK = False
WAIT_FOR_LOGOFF = True
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DOWNLOAD_TIMEOUT_SECONDS = 120  # for the whole of it; the launcher waits meanwhile
MAX_DOWNLOAD_ERROR_CHARS = 300  # of what PowerShell said of a download that failed
ADMINISTRATORS_SID = "S-1-5-32-544"  # the group by its SID: its name is localized
EVERY_ENTRY = wintypes.DWORD(-1)  # MAX_PREFERRED_LENGTH: a list as long as it is
NAME_CHARS = 256  # no group's name is longer
# None off windows, so importing this module never breaks tests of the pure logic
_wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True) if hasattr(ctypes, "WinDLL") else None
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True) if hasattr(ctypes, "WinDLL") else None
_netapi32 = ctypes.WinDLL("netapi32") if hasattr(ctypes, "WinDLL") else None
_kernel32 = ctypes.WinDLL("kernel32") if hasattr(ctypes, "WinDLL") else None


class SessionEntry(ctypes.Structure):
    _fields_ = [("id", wintypes.DWORD), ("station", wintypes.LPWSTR), ("state", ctypes.c_int)]


class SessionDetail(ctypes.Structure):
    """The front of WTSINFOEXW. The underscored fields are never read; they are
    declared because ctypes places a field by the size of everything before it."""

    _fields_ = [
        ("_level", wintypes.DWORD),
        ("_alignment", wintypes.DWORD),  # the record below it is 8-byte aligned
        ("_id", wintypes.DWORD),
        ("state", ctypes.c_int),
        ("flags", ctypes.c_long),
        ("_station", ctypes.c_wchar * 33),
        ("user", ctypes.c_wchar * 21),
    ]


def _session_ids() -> list[int]:
    entries, count = ctypes.POINTER(SessionEntry)(), wintypes.DWORD()
    if not _wtsapi32.WTSEnumerateSessionsW(WTS_CURRENT_SERVER, 0, 1,
                                           ctypes.byref(entries), ctypes.byref(count)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return [entries[i].id for i in range(count.value)]
    finally:
        _wtsapi32.WTSFreeMemory(entries)


def _session_user(session_id: int) -> Optional[tuple]:
    """The user of that session and whether they are at an unlocked screen; the
    name is empty where nobody is logged in. None when the session ended between
    the enumeration and this call, which is ordinary at logoff. Raises when
    windows will not answer, which must never read as a screen nobody is at."""
    detail, size = ctypes.POINTER(SessionDetail)(), wintypes.DWORD()
    if not _wtsapi32.WTSQuerySessionInformationW(WTS_CURRENT_SERVER, session_id,
                                                 WTS_SESSION_INFO_EX,
                                                 ctypes.byref(detail), ctypes.byref(size)):
        error = ctypes.get_last_error()
        if error in SESSION_GONE:
            return None
        raise ctypes.WinError(error)
    try:
        session = detail.contents
        # Only an explicit lock counts as locked. Windows answers
        # WTS_SESSIONSTATE_UNKNOWN (-1) for sessions it holds no state for, and
        # reading that as a locked screen would hand out unlimited time.
        return session.user, session.state == WTS_ACTIVE and session.flags != WTS_LOCKED
    finally:
        _wtsapi32.WTSFreeMemory(detail)


def _sessions() -> dict[int, tuple]:
    """Session id to (user, at screen) for every session somebody is logged in to."""
    if _wtsapi32 is None:
        raise OSError("wtsapi32 exists only on windows")
    sessions = {}
    for session_id in _session_ids():
        answer = _session_user(session_id)
        if answer is not None and answer[0]:
            sessions[session_id] = answer
    return sessions


def users_at_screen() -> dict[int, str]:
    """Session id to user, for everyone logged in with the screen unlocked."""
    return {id_: user for id_, (user, at_screen) in _sessions().items() if at_screen}


def user_logged_in(user: str) -> bool:
    """Whether that user is logged in with the screen unlocked, which is the
    only question the monitor asks. The legacy fallback covers a windows whose
    session API will not answer; it cannot see a locked screen, so it errs
    towards "the child is here" rather than towards unlimited screen time."""
    try:
        return any(name.lower() == user.lower() for name in users_at_screen().values())
    except OSError:
        return legacy_user_logged_in(user)


def someone_else_at_screen(users: list) -> Optional[str]:
    """The name of somebody who is none of those users at an unlocked screen,
    or None; None too on the windows the legacy fallback above is for."""
    known = [user.lower() for user in users]
    try:
        others = [name for name in users_at_screen().values() if name.lower() not in known]
    except OSError:
        return None
    return others[0] if others else None


def notify(message: str, user: str) -> None:
    title = "Enoughy"
    clicked_button = wintypes.DWORD()
    try:
        for session_id, name in users_at_screen().items():
            if name.lower() == user.lower():
                _wtsapi32.WTSSendMessageW(WTS_CURRENT_SERVER, session_id,
                                          title, len(title.encode("utf-16-le")),
                                          message, len(message.encode("utf-16-le")),
                                          MESSAGE_BOX_OK, NO_TIMEOUT,
                                          ctypes.byref(clicked_button), WAIT_FOR_CLICK)
    except OSError:
        legacy_notify(message, user)


def notify_shutdown(message: str, delay_seconds: int, user: str) -> None:
    """The reason alone: Windows itself says how long is left."""
    notify(message, user)


def order_shutdown(delay_seconds: int) -> None:
    """Force-closes apps and powers off once the delay is over; returns at once."""
    order = ["shutdown", "/s", "/f", "/t", str(delay_seconds)]
    if subprocess.run(order, creationflags=CREATE_NO_WINDOW).returncode != 0:
        # windows refuses a second order while one is pending: the monitor's own
        # longer countdown, or one the child placed for next year
        abort_shutdown()
        subprocess.run(order, creationflags=CREATE_NO_WINDOW)


def abort_shutdown() -> None:
    subprocess.run(["shutdown", "/a"], creationflags=CREATE_NO_WINDOW)


def log_off(user: str) -> None:
    """Ends every session of that user, locked or not, and with it the
    programs running in it; returns once they are gone. For a child whose
    script orders and aborts shutdowns faster than the monitor can: the
    script goes, and the order after this one stands. Never raises: that
    order is placed whatever happens here."""
    try:
        for session_id, (name, _) in _sessions().items():
            if name.lower() == user.lower():
                _wtsapi32.WTSLogoffSession(WTS_CURRENT_SERVER, session_id, WAIT_FOR_LOGOFF)
    except OSError:
        pass


def download(url: str, target: Path) -> None:
    """Raises ConnectionError when it does not come. By PowerShell, since Python
    trusts only the root certificates Windows has already, while a connection
    of Windows' own fetches a missing one."""
    script = (
        # an older Windows 10 offers only SSL 3 and TLS 1.0 by itself, which GitHub refuses
        "[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12; "
        "Invoke-WebRequest -UseBasicParsing -TimeoutSec 30 -Uri $env:DOWNLOAD_URL -OutFile $env:DOWNLOAD_TARGET"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            env={**os.environ, "DOWNLOAD_URL": url, "DOWNLOAD_TARGET": str(target)},
            capture_output=True, check=True, timeout=DOWNLOAD_TIMEOUT_SECONDS, creationflags=CREATE_NO_WINDOW,
        )
    except subprocess.SubprocessError as error:
        # what PowerShell said of it, up to where it shows the command: the updater reports it
        said = " ".join((getattr(error, "stderr", None) or b"").decode("oem", errors="replace").split())
        said = said.split(" At line:")[0][:MAX_DOWNLOAD_ERROR_CHARS]
        raise ConnectionError(f"no {url}: {said or type(error).__name__}") from error


class NameEntry(ctypes.Structure):
    """One name: a group an account is in, or an account to put into a group."""
    _fields_ = [("name", wintypes.LPWSTR)]


def _administrators() -> str:
    """What this Windows calls the Administrators group: "Administratoren" on
    a German one. `byref` is where Windows writes an answer, None is this computer."""
    # the SID as text into the form Windows works with, in memory that Windows hands out
    sid = ctypes.c_void_p()
    if not _advapi32.ConvertStringSidToSidW(ADMINISTRATORS_SID, ctypes.byref(sid)):
        raise ctypes.WinError(ctypes.get_last_error())
    # the name that goes with that SID; the domain and the kind come with it, unasked
    name, domain = ctypes.create_unicode_buffer(NAME_CHARS), ctypes.create_unicode_buffer(NAME_CHARS)
    name_size, domain_size, kind = wintypes.DWORD(NAME_CHARS), wintypes.DWORD(NAME_CHARS), wintypes.DWORD()
    found = _advapi32.LookupAccountSidW(None, sid, name, ctypes.byref(name_size),
                                        domain, ctypes.byref(domain_size), ctypes.byref(kind))
    error = ctypes.get_last_error()
    _kernel32.LocalFree(sid)  # the memory goes back to Windows
    if not found:
        raise ctypes.WinError(error)
    return name.value


def is_administrator(user: str) -> Optional[bool]:
    """Whether the account is in the Administrators group; None when Windows
    will not say. Whatever goes wrong here is no answer and never an error:
    the monitor asks at every sync, before it counts the time."""
    try:
        groups, read, total = ctypes.POINTER(NameEntry)(), wintypes.DWORD(), wintypes.DWORD()
        administrators = _administrators().lower()
        # the groups the account is in, as a list Windows makes: `read` says how many
        if _netapi32.NetUserGetLocalGroups(None, user, 0, 0, ctypes.byref(groups), EVERY_ENTRY,
                                           ctypes.byref(read), ctypes.byref(total)) != 0:
            return None
        try:
            return any(groups[at].name.lower() == administrators for at in range(read.value))
        finally:
            _netapi32.NetApiBufferFree(groups)  # the list goes back to Windows
    except Exception:
        return None


def make_administrator(user: str) -> None:
    """Into the Administrators group, where the account was before the install
    took it out. OSError with Windows' reason and its number when it does not go."""
    # 3: the member is given by its name; 1: one member. The answer is 0, or the number of an error.
    status = _netapi32.NetLocalGroupAddMembers(None, _administrators(), 3, ctypes.byref(NameEntry(user)), 1)
    if status != 0:
        raise OSError(f"{ctypes.FormatError(status).strip()} ({status})")


# --- legacy ---
# What the monitor used before the session API above; neither tool exists on
# windows Home. Only reached when that API will not answer at all.


def legacy_query_users() -> str:
    """May only work on windows Pro"""
    r = subprocess.run(
        ["query", "user"],
        capture_output=True,
        text=True,
        errors="ignore"
    )
    return r.stdout


def legacy_user_has_tasks(user: str) -> bool:
    """Should also work on windows Home"""
    cmd = f'tasklist /V | findstr /I "{user}"'
    r = subprocess.run(
        cmd,
        shell=True,
        capture_output=True,
        text=True,
        errors="ignore"
    )
    return r.returncode == 0 and bool(r.stdout.strip())


def legacy_user_logged_in(user: str) -> bool:
    try:
        qu = legacy_query_users().lower()
        return user.lower() in qu
    except Exception:  # query user doesnt work or doesnt return a string
        return legacy_user_has_tasks(user)


def legacy_notify(message: str, user: str) -> None:
    """May only work on windows Pro"""
    try:
        subprocess.run(
            ["msg", user, message],
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception:
        # not critical
        pass
