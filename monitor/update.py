"""update.py -- run by the launcher every ten minutes, from the latest release
folder: once a day it fetches the latest release and, when it is newer, unpacks
it beside this folder and renames it to v<version>. No file is copied: from
that folder the launcher restarts the monitor, and the widget and the "Extra
time" dialog start at the child's next login.

The same on every system but for the download, which os_tooling does, and with
no package installed, so the signature is checked here by hand, against the two
numbers of the key in release_key.txt. --url is for the test."""
import datetime
import hashlib
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

import os_tooling
from config import DATA_DIR

RELEASES_URL = "https://github.com/franp9am/enoughy/releases/latest/download"
RELEASE = Path(__file__).resolve().parent  # the folder this updater came in
STATE_DIR = DATA_DIR.parent  # what outlives a release: UPDATE_MODE and FETCHED, beside the children's data
RELEASE_FOLDER_NAME = re.compile(r"v\d+(\.\d+){1,3}")
# Without these a release would be the last one a machine takes: the updater,
# the line of PowerShell the launcher of Windows calls it through, and the key
# the release after it is checked with. Not what the updater imports: a machine
# would refuse every release after one of those is renamed; release.ps1 loads them.
MUST_BRING = ("update.py", "update.ps1", "release_key.txt")
# A day's first try is often at boot, before the network: only the third that
# reaches no release is told.
FAILED_DOWNLOADS_BEFORE_A_REPORT = 3
# What stands before the hash in a signature of SHA-256, by PKCS #1.
SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def parse_version(text: str) -> tuple:
    return tuple(int(number) for number in text.strip().split("."))


def read_file_or_empty(file: Path) -> str:
    try:
        return file.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def remove_releases_before(current: tuple, root: Path) -> None:
    """The monitor has left them. What is still held, the next run removes."""
    for folder in root.iterdir():
        if folder.is_dir() and RELEASE_FOLDER_NAME.fullmatch(folder.name) and parse_version(folder.name[1:]) < current:
            shutil.rmtree(folder, ignore_errors=True)


def public_key(key_file: Path) -> tuple:
    """The modulus and the exponent of the release's RSA key, a line of hex
    each: the public half of the key release.ps1 signs with."""
    modulus, exponent = key_file.read_text(encoding="ascii").split()
    return int(modulus, 16), int(exponent, 16)


def signature_matches(data: bytes, signature: bytes, key: tuple) -> bool:
    """RSA with PKCS #1 v1.5 padding over SHA-256, as release.ps1 signs. The
    whole padded block is built here and compared, so nothing of the signature
    is ever parsed, which is where such checks have gone wrong."""
    modulus, exponent = key
    size = (modulus.bit_length() + 7) // 8
    if len(signature) != size:
        return False
    digest = SHA256_DIGEST_INFO + hashlib.sha256(data).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    return pow(int.from_bytes(signature, "big"), exponent, modulus).to_bytes(size, "big") == expected


def unpack(zip_file: Path, folder: Path) -> None:
    """A release is flat; a name that leads elsewhere is none of ours."""
    with zipfile.ZipFile(zip_file) as release:
        for name in release.namelist():
            if "/" in name or "\\" in name or name.startswith("."):
                raise ValueError(f"the release has a file named {name}")
        release.extractall(folder)


def log(text: str, state_dir: Path) -> None:
    now = datetime.datetime.now().isoformat(timespec="seconds")
    with open(state_dir / "data" / "crash.log", "a", encoding="utf-8") as f:
        f.write(f"--- {now} update: {text}\n")


def tell_the_server(text: str, state_dir: Path) -> None:
    """Into every child's outbox, which the monitor's next sync takes to the
    server's journal: the one place that shows why a machine stays behind. The
    outbox is the monitor's, a list of entries as JSON, read and written here by
    hand, since the updater imports nothing of the monitor. Never raises: no
    update fails by its report."""
    try:
        now = datetime.datetime.now().isoformat(sep=" ", timespec="seconds")
        for child in (state_dir / "data").iterdir():
            if not child.is_dir():
                continue
            outbox = child / "events_unsent.json"
            try:
                unsent = [str(entry) for entry in json.loads(outbox.read_text(encoding="utf-8"))]
            except (OSError, ValueError, TypeError):
                unsent = []
            # no cap here: this adds one entry a day at most, and the monitor's next entry cuts the outbox to its newest 100
            os_tooling.write_atomically(outbox, json.dumps(unsent + [f"warning: update failed {now}: {text}"]))
    except Exception:
        pass


def count_failed_download(state_dir: Path, today: str) -> int:
    """How many tries of today reached no release, this one included."""
    file = state_dir / "DOWNLOAD_FAILED"  # the day and the count
    day, _, count = read_file_or_empty(file).partition(" ")
    count = int(count) + 1 if day == today and count.isdigit() else 1
    file.write_text(f"{today} {count}", encoding="utf-8")
    return count


def update(release: Path, state_dir: Path, url: str, today: str) -> None:
    root = release.parent  # the release folders, beside the launcher; only administrators write here
    zip_file, signature_file, unpacked = root / "enoughy.zip", root / "enoughy.zip.sig", root / "update.tmp"

    current = parse_version(read_file_or_empty(release / "VERSION"))
    remove_releases_before(current, root)

    if read_file_or_empty(state_dir / "UPDATE_MODE") == "manual":
        return
    if read_file_or_empty(state_dir / "FETCHED") == today:
        return

    try:
        os_tooling.download(f"{url}/enoughy.zip", zip_file)
        os_tooling.download(f"{url}/enoughy.zip.sig", signature_file)
    except ConnectionError as error:
        # no network, as at boot, or no release to reach: the next run tries again
        tries = count_failed_download(state_dir, today)
        if tries == FAILED_DOWNLOADS_BEFORE_A_REPORT:
            log(f"{error}, {tries} tries today", state_dir)
            tell_the_server(f"{error}, {tries} tries today", state_dir)
        return

    key = public_key(release / "release_key.txt")
    if not signature_matches(zip_file.read_bytes(), signature_file.read_bytes(), key):
        raise ValueError("the downloaded zip does not match its signature")
    if unpacked.exists():
        shutil.rmtree(unpacked)  # what a run cut off left
    unpack(zip_file, unpacked)

    new = read_file_or_empty(unpacked / "VERSION")
    if parse_version(new) > current:  # never downgrades: a rollback is a new version
        for name in MUST_BRING:
            if not (unpacked / name).is_file():
                raise ValueError(f"the release brings no {name}, so it would be the last one this machine takes")
        unpacked.rename(root / f"v{new}")  # at once: only now is it a release, and it is whole
        log(f"updated {read_file_or_empty(release / 'VERSION')} to {new}", state_dir)
    else:
        shutil.rmtree(unpacked)
    zip_file.unlink()
    signature_file.unlink()
    # the day's work is done; a run cut off before this line is done again by the next
    (state_dir / "FETCHED").write_text(today, encoding="utf-8")


def main() -> None:
    url = sys.argv[sys.argv.index("--url") + 1] if "--url" in sys.argv else RELEASES_URL
    today = datetime.date.today().isoformat()
    try:
        update(RELEASE, STATE_DIR, url, today)
    except Exception as error:  # a failure is logged and reported once and waits for tomorrow
        try:
            log(f"{type(error).__name__}: {error}", STATE_DIR)
            (STATE_DIR / "FETCHED").write_text(today, encoding="utf-8")
            tell_the_server(f"{type(error).__name__}: {error}", STATE_DIR)
        finally:
            sys.exit(1)


if __name__ == "__main__":
    main()
