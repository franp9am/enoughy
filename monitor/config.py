"""Fixed at install: paths, intervals, the version. Settings are in settings.py."""
import sys
from pathlib import Path

# The one place the version is written; release.ps1 tags from it. Shown on the
# parent's page, nothing branches on it.
MONITOR_VERSION = Path(__file__).with_name("VERSION").read_text(encoding="ascii").strip()

# A child is an account of the machine with `DATA_DIR/<child>/`, hidden from
# them, and `SHARED_DIR/<child>/`, where the child writes, so nothing in it is
# trusted. The installer creates both; every directory in DATA_DIR is a child.
# The code is elsewhere, in a release folder under Program Files or /opt/enoughy.
if sys.platform == "win32":
    DATA_DIR = Path(r"C:\ProgramData\Enoughy\data")
    SHARED_DIR = Path(r"C:\ProgramData\EnoughyShared")
else:
    # On Linux the shared folder is root's and the child owns only the file
    # the codes go into: in a folder the child could write, a link planted
    # under a name root writes to would aim that write at any file there is.
    DATA_DIR = Path("/var/lib/enoughy/data")
    SHARED_DIR = Path("/var/lib/enoughy/shared")
CRASH_LOG_FILE = DATA_DIR / "crash.log"  # the monitor's own, so not under any child
MAX_CRASH_LOG_BYTES = 1024 * 1024  # past this it becomes crash.log.old, replacing the last one

SYNC_TIMEOUT_SECONDS = 5  # a slow server must not stall the check loop

CHECK_INTERVAL_SECONDS = 30
# The grace period once the time is up or the night has begun: for the first
# shutdown since an ordinary tick, a grant, a code, a settings change or
# midnight, for the second, and for every one after that. The last is only
# for a server slow to reach: once it has answered without more time or a
# later night, one GRACE_CHECK_SECONDS is left.
SHUTDOWN_DELAYS_SECONDS = (180, 60, 40)
GRACE_CHECK_SECONDS = 10  # how often that grace period looks for extra time
NIGHT_WARNING_SECONDS = 5 * 60  # the child is told this long before the night

SIGNATURE_CHARS = 4  # changing it invalidates codes already handed out
MAX_REDEEM_FILE_BYTES = 128
# A signature is one of 16**SIGNATURE_CHARS, and a script would try one at every
# check. After this many wrong ones in a day no code is read until the next day.
MAX_WRONG_CODES_PER_DAY = 12
UNSENT_EVENTS_KEPT = 100  # a machine in offline mode, or long without a connection, drops the oldest
