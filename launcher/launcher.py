"""launcher.py -- what the service runs on Linux, as launcher.ps1 is the boot
task on Windows: keeps the monitor running from the latest release folder,
v<version> beside this file, and every ten minutes runs that folder's
update.py; when that brought a newer folder, it restarts the monitor from it.
No release replaces this file. --every and --look are for the test."""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UPDATE_EVERY_SECONDS = 600
LOOK_EVERY_SECONDS = 5  # how soon a monitor that died is started again
STOP_TIMEOUT_SECONDS = 10


def version(folder: Path) -> list:
    try:
        return [int(number) for number in folder.name[1:].split(".")]
    except ValueError:
        return []  # no release: it sorts lowest


def latest_release() -> Path:
    """The updater renames a folder to its version only once it is whole."""
    return max((folder for folder in ROOT.glob("v*") if folder.is_dir()), key=version)


def start_monitor(release: Path) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, str(release / "monitor.py")], cwd=ROOT)


def stop(monitor: subprocess.Popen) -> None:
    monitor.terminate()
    try:
        monitor.wait(STOP_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        monitor.kill()
        monitor.wait()


def option(name: str, default: float) -> float:
    return float(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def main() -> None:
    update_every = option("--every", UPDATE_EVERY_SECONDS)
    look_every = option("--look", LOOK_EVERY_SECONDS)
    release = latest_release()
    monitor = start_monitor(release)
    while True:
        before = release
        # a process of its own: nothing in it ends this one
        subprocess.run([sys.executable, str(release / "update.py")])
        release = latest_release()
        if release != before:
            stop(monitor)  # it runs the old release
            monitor = start_monitor(release)
        next_update = time.monotonic() + update_every
        while time.monotonic() < next_update:
            if monitor.poll() is not None:
                monitor = start_monitor(release)
            time.sleep(look_every)


if __name__ == "__main__":
    main()
