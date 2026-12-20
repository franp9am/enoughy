"""
The "Extra time" dialog: the child pastes the code from the parent, and the
dialog puts it where the monitor looks, <shared>/<account>/extra_time.txt.
One copy, in the release folder, serves every account of the machine.

On Windows its shortcut is in the Start menu of each child and of nobody else:
the widget makes it when it starts, which is at the child's logon. On Linux the
setup puts it among everybody's apps, and `enoughy-code <code>` does the same
from a terminal, without a window.
"""

import os
import subprocess
import sys
from pathlib import Path

# the monitor's SHARED_DIR
SHARED_DIR = Path(r"C:\ProgramData\EnoughyShared" if sys.platform == "win32" else "/var/lib/enoughy/shared")
STARTER = Path(__file__).resolve().parent.parent / "run_latest.py"  # beside the release folders
TITLE = "Extra time"
# Inside the profile and never moved by OneDrive, so the uninstaller finds it too.
START_MENU_SHORTCUT = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Extra time.lnk"


def make_shortcut(shortcut: Path):
    """A shortcut to this dialog, written again at every logon, so one that was
    deleted or points to an older install mends itself. It goes through the
    starter, so it opens the dialog of whatever release is the latest then.
    Windows has no simpler way to write one than its scripting object."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")  # no console window
    script = f"""
        $link = (New-Object -ComObject WScript.Shell).CreateShortcut('{shortcut}')
        $link.TargetPath = '{pythonw}'
        $link.Arguments = '"{STARTER}" enter_code.py'
        $link.Save()
    """
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", script],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def account() -> str:
    """Whose code it is. Off Windows the name comes from the process's user:
    `os.getlogin` asks the terminal, and a dialog opened from the apps has none."""
    if sys.platform == "win32":
        return os.getlogin()
    import pwd
    return pwd.getpwuid(os.getuid()).pw_name


def no_limit_message() -> str:
    return f"The account {account()} has no time limit here, so a code has nothing to add to."


def save_code(code: str, child_dir: Path) -> bool:
    """Hands the code to the monitor, which says so itself once it has added
    the time. False when the account is no child: the setup makes the folders."""
    if not child_dir.is_dir():
        return False
    (child_dir / "extra_time.txt").write_text(code.strip(), encoding="utf-8")
    return True


def main():
    # imported here, so the code given as an argument needs no Tk on the machine
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.title(TITLE)
    root.resizable(False, False)
    root.attributes("-topmost", True)
    tk.Label(root, text="Paste the code from your parent:").pack(padx=16, pady=(16, 4), anchor="w")
    entry = tk.Entry(root, width=40)
    entry.pack(padx=16)

    def submit(event=None):
        code = entry.get().strip()
        if code and not save_code(code, SHARED_DIR / account()):
            messagebox.showwarning(TITLE, no_limit_message(), parent=root)
        root.destroy()

    tk.Button(root, text="OK", width=10, command=submit).pack(pady=16)
    root.bind("<Return>", submit)
    root.bind("<Escape>", lambda event: root.destroy())
    root.eval("tk::PlaceWindow . center")
    entry.focus_force()
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) > 1:  # the code itself: no dialog
        if not save_code(sys.argv[1], SHARED_DIR / account()):
            sys.exit(no_limit_message())
    else:
        main()
