"""Fixed at install: paths, intervals, the version. Settings are in settings.py."""
from pathlib import Path

# The one place the version is written; release.ps1 tags from it. Shown on the
# parent's page, nothing branches on it.
MONITOR_VERSION = Path(__file__).with_name("VERSION").read_text(encoding="ascii").strip()

# A child is a Windows account with `DATA_DIR/<child>/`, hidden from them, and
# `SHARED_DIR/<child>/`, writable by every local account, so nothing in it is
# trusted. The installer creates both; every directory in DATA_DIR is a child.
# The code is elsewhere, in a release folder under Program Files.
DATA_DIR = Path(r"C:\ProgramData\Enoughy\data")
SHARED_DIR = Path(r"C:\ProgramData\EnoughyShared")
CRASH_LOG_FILE = DATA_DIR / "crash.log"  # the monitor's own, so not under any child
MAX_CRASH_LOG_BYTES = 1024 * 1024  # past this it becomes crash.log.old, replacing the last one

SYNC_TIMEOUT_SECONDS = 5  # a slow server must not stall the check loop

CHECK_INTERVAL_SECONDS = 30
# The grace period once the time is up or the night has begun: for the first
# shutdown since an ordinary tick, a grant, a code, a settings change or
# midnight, for the second, and for every one after that.
SHUTDOWN_DELAYS_SECONDS = (180, 60, 40)
GRACE_CHECK_SECONDS = 10  # how often that grace period looks for extra time
NIGHT_WARNING_SECONDS = 5 * 60  # the child is told this long before the night

SIGNATURE_CHARS = 4  # changing it invalidates codes already handed out
MAX_REDEEM_FILE_BYTES = 128
UNSENT_EVENTS_KEPT = 100  # a machine in offline mode, or long without a connection, drops the oldest
