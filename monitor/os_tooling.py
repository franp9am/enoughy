"""What the monitor and the updater ask of the operating system: who is at the
screen, a message for the child, the shutdown and calling it off, a logoff, a download,
whether the child is an administrator.
Each system answers in a module of its own, and the rest of the code knows only
this one."""
import os
import sys
from pathlib import Path

if sys.platform == "win32":
    from os_windows import (abort_shutdown, download, is_administrator, log_off, make_administrator, notify,
                            notify_shutdown, order_shutdown, someone_else_at_screen, user_logged_in)
else:
    from os_linux import (abort_shutdown, download, is_administrator, log_off, make_administrator, notify,
                          notify_shutdown, order_shutdown, someone_else_at_screen, user_logged_in)


def write_atomically(target: Path, text: str) -> None:
    """A reader sees the old content or the new, never an empty or half-written
    file; `open(..., "w")` truncates first, and a crash or a concurrent read can
    land between that and the write."""
    tmp_file = target.with_suffix(".tmp")
    tmp_file.write_text(text, encoding="utf-8")
    os.replace(tmp_file, target)
