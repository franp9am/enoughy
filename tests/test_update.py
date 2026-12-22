"""update.py and launcher.py end to end, as test_launcher.py has the two of
PowerShell: the code's folder and the state's mirrored in tmp_path, the updater
run against a release served from a local HTTP server, the launcher with a stub
monitor.py that writes down each start. The keys and the signatures are
openssl's, so the updater's own arithmetic is checked against another's."""
import http.server
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

import update

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="the test signs with openssl")

REPO = Path(__file__).resolve().parent.parent
# A release's config.py names the machine's folders, and the updater finds the
# state by it; in a test it names the test's.
MACHINE_CONFIG = "from pathlib import Path\nDATA_DIR = Path(__file__).parent.parent.parent / 'state' / 'data'\n"
# the updater downloads by them
OS_MODULES = [REPO / "monitor" / name for name in ("os_tooling.py", "os_windows.py", "os_linux.py", "linux_lock.py")]


def openssl(*arguments) -> None:
    subprocess.run(["openssl", *map(str, arguments)], check=True, capture_output=True)


@pytest.fixture(scope="module")
def keys(tmp_path_factory) -> dict:
    """A throwaway key: the private half signs releases, the public half goes
    next to the updater as release_key.txt, its two numbers in hex."""
    d = tmp_path_factory.mktemp("keys")
    openssl("genrsa", "-out", d / "key.pem", "2048")
    (d / "release_key.txt").write_text(key_numbers("rsa", "-in", d / "key.pem"))
    return {"key": d / "key.pem", "txt": d / "release_key.txt"}


def key_numbers(*source) -> str:
    """The modulus and the exponent as openssl reads them out of a key, in
    release_key.txt's form."""
    text = subprocess.run(["openssl", *map(str, source), "-noout", "-text", "-modulus"],
                          check=True, capture_output=True, text=True).stdout
    modulus = re.search(r"^Modulus=([0-9A-F]+)$", text, re.M).group(1)
    exponent = re.search(r"xponent: \d+ \(0x([0-9a-f]+)\)", text).group(1)
    return f"{modulus.lower().lstrip('0')}\n{exponent.lstrip('0')}\n"


def make_release(served_dir: Path, version: str, keys: dict, monitor: str = "# new monitor\n", leave_out: str = "") -> Path:
    """The layout release.ps1 builds: flat, a release folder's content, with
    the key and the updater, here the real one with a line added, since the
    next update in a test runs it."""
    zip_path = served_dir / "enoughy.zip"
    files = {
        "VERSION": version,
        "monitor.py": monitor,
        "config.py": MACHINE_CONFIG,
        "update.py": (REPO / "monitor" / "update.py").read_text() + "# new updater\n",
        "update.ps1": "# the line that calls update.py\n",
        "release_key.txt": keys["txt"].read_text(),
        **{module.name: module.read_text(encoding="utf-8") for module in OS_MODULES},
    }
    with zipfile.ZipFile(zip_path, "w") as z:
        for name, content in files.items():
            if name != leave_out:
                z.writestr(name, content)
    openssl("dgst", "-sha256", "-sign", keys["key"], "-out", f"{zip_path}.sig", zip_path)
    return zip_path


@pytest.fixture
def machine(tmp_path, keys):
    """What the setup leaves behind, its two folders under tmp_path."""
    program, state = tmp_path / "program", tmp_path / "state"
    release = program / "v0.5.0"
    release.mkdir(parents=True)
    (state / "data").mkdir(parents=True)
    (state / "UPDATE_MODE").write_text("auto")
    shutil.copy(REPO / "launcher" / "launcher.py", program)
    for file in (REPO / "monitor" / "update.py", *OS_MODULES):
        shutil.copy(file, release)
    shutil.copy(keys["txt"], release)
    (release / "VERSION").write_text("0.5.0")
    (release / "monitor.py").write_text("# old monitor\n")
    (release / "config.py").write_text(MACHINE_CONFIG)
    return tmp_path


@pytest.fixture
def server(tmp_path):
    """Serves tmp_path/served like releases/latest/download/ does."""
    served = tmp_path / "served"
    served.mkdir()
    handler = lambda *a, **kw: http.server.SimpleHTTPRequestHandler(*a, directory=str(served), **kw)
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield {"dir": served, "url": f"http://127.0.0.1:{httpd.server_port}"}
    httpd.shutdown()


def releases(machine: Path) -> list:
    return sorted(p.name for p in (machine / "program").glob("v*.*.*"))


def latest_release(machine: Path) -> Path:
    return max((machine / "program").glob("v*.*.*"), key=lambda p: [int(n) for n in p.name[1:].split(".")])


def run_update(machine: Path, url: str) -> dict:
    """One run of the updater as the launcher makes it, from the latest release
    folder, against the local server; what the launcher would run afterwards."""
    subprocess.run([sys.executable, str(latest_release(machine) / "update.py"), "--url", url],
                   capture_output=True, text=True, timeout=120)
    release = latest_release(machine)
    log = machine / "state" / "data" / "crash.log"
    return {
        "releases": releases(machine),
        "version": (release / "VERSION").read_text(),
        "monitor": (release / "monitor.py").read_text(),
        "updater_updated": (release / "update.py").read_text().endswith("# new updater\n"),
        "log": log.read_text() if log.exists() else "",
        "fetched": (machine / "state" / "FETCHED").exists(),
        "left": sorted(p.name for p in (machine / "program").iterdir() if p.name in ("update.tmp", "enoughy.zip", "enoughy.zip.sig")),
    }


def test_a_newer_release_is_installed(machine, server, keys):
    make_release(server["dir"], "0.6.0", keys)
    result = run_update(machine, server["url"])
    assert result["releases"] == ["v0.5.0", "v0.6.0"]  # the monitor still runs from the old one
    assert result["version"] == "0.6.0"
    assert result["monitor"] == "# new monitor\n"
    assert result["updater_updated"]
    assert "update: updated 0.5.0 to 0.6.0" in result["log"]
    assert result["left"] == []


def test_the_updater_a_release_brought_removes_the_releases_before_it(machine, server, keys):
    make_release(server["dir"], "0.6.0", keys)
    run_update(machine, server["url"])
    assert run_update(machine, server["url"])["releases"] == ["v0.6.0"]


def test_it_fetches_once_a_day_and_the_updater_a_release_brought_installs_the_next(machine, server, keys):
    make_release(server["dir"], "0.6.0", keys)
    run_update(machine, server["url"])
    make_release(server["dir"], "0.7.0", keys)
    assert run_update(machine, server["url"])["version"] == "0.6.0"
    (machine / "state" / "FETCHED").write_text("2020-01-01")  # the day is over
    result = run_update(machine, server["url"])
    assert "update: updated 0.6.0 to 0.7.0" in result["log"]


def test_a_tampered_zip_is_never_unpacked(machine, server, keys):
    zip_path = make_release(server["dir"], "0.6.0", keys)
    data = bytearray(zip_path.read_bytes())
    data[-1] ^= 1
    zip_path.write_bytes(data)
    result = run_update(machine, server["url"])
    assert "update.tmp" not in result["left"]
    assert result["releases"] == ["v0.5.0"]
    assert result["monitor"] == "# old monitor\n"
    result = run_update(machine, server["url"])
    assert result["log"].count("the downloaded zip does not match its signature") == 1  # logged once, then it waits a day


def test_a_release_signed_with_another_key_is_not_installed(machine, server, keys, tmp_path):
    zip_path = make_release(server["dir"], "0.6.0", keys)
    openssl("genrsa", "-out", tmp_path / "other.pem", "2048")
    openssl("dgst", "-sha256", "-sign", tmp_path / "other.pem", "-out", f"{zip_path}.sig", zip_path)
    result = run_update(machine, server["url"])
    assert result["releases"] == ["v0.5.0"]
    assert "does not match its signature" in result["log"]


def test_a_release_is_checked_with_the_key_of_the_machine_and_never_with_the_one_it_brings(machine, server, tmp_path):
    openssl("genrsa", "-out", tmp_path / "theirs.pem", "2048")
    (tmp_path / "release_key.txt").write_text(key_numbers("rsa", "-in", tmp_path / "theirs.pem"))
    theirs = {"key": tmp_path / "theirs.pem", "txt": tmp_path / "release_key.txt"}
    make_release(server["dir"], "0.6.0", theirs)  # whole and well signed, by a key of its own that it brings along
    result = run_update(machine, server["url"])
    assert result["releases"] == ["v0.5.0"]
    assert "does not match its signature" in result["log"]
    assert "update.tmp" not in result["left"]  # not even unpacked


@pytest.mark.parametrize("missing", update.MUST_BRING)
def test_a_release_without_its_updater_or_its_key_is_not_installed(machine, server, keys, missing):
    make_release(server["dir"], "0.6.0", keys, leave_out=missing)  # it would never be replaced, on one system or the other
    result = run_update(machine, server["url"])
    assert result["releases"] == ["v0.5.0"]
    assert f"the release brings no {missing}" in result["log"]


def test_the_same_or_an_older_release_is_not_installed(machine, server, keys):
    make_release(server["dir"], "0.4.9", keys)
    result = run_update(machine, server["url"])
    assert result["version"] == "0.5.0"
    assert result["monitor"] == "# old monitor\n"
    assert result["log"] == ""
    assert result["left"] == []
    assert result["fetched"]


def test_manual_mode_never_fetches(machine, server, keys):
    make_release(server["dir"], "0.6.0", keys)
    (machine / "state" / "UPDATE_MODE").write_text("manual")
    result = run_update(machine, server["url"])
    assert result["version"] == "0.5.0"
    assert not result["fetched"]


def test_without_a_release_to_reach_it_says_nothing_and_the_next_run_tries_again(machine, server, keys):
    result = run_update(machine, server["url"])  # nothing is served yet
    assert result["log"] == ""
    assert not result["fetched"]
    make_release(server["dir"], "0.6.0", keys)
    assert run_update(machine, server["url"])["version"] == "0.6.0"


def outbox(machine: Path, child: str) -> list:
    """What the monitor's next sync takes to the server for that child."""
    file = machine / "state" / "data" / child / "events_unsent.json"
    return json.loads(file.read_text(encoding="utf-8")) if file.exists() else []


def test_a_failure_goes_into_every_childs_outbox_once(machine, server, keys):
    for child in ("anna", "ben"):
        (machine / "state" / "data" / child).mkdir()
    waiting = "time up, attempt 1 2026-09-14 08:00:00"
    (machine / "state" / "data" / "anna" / "events_unsent.json").write_text(json.dumps([waiting]))
    make_release(server["dir"], "0.6.0", keys, leave_out="update.py")
    run_update(machine, server["url"])
    run_update(machine, server["url"])  # the same day: it waits, and says nothing more
    [told] = outbox(machine, "ben")
    assert re.fullmatch(r"warning: update failed \d{4}-\d\d-\d\d \d\d:\d\d:\d\d: ValueError: the release brings no update\.py, .*", told)
    assert outbox(machine, "anna") == [waiting, told]  # behind what waited there


def test_a_release_that_cannot_be_reached_is_told_at_the_third_try_of_a_day(machine, server, keys):
    (machine / "state" / "data" / "anna").mkdir()
    run_update(machine, server["url"])  # nothing is served
    result = run_update(machine, server["url"])
    assert outbox(machine, "anna") == [] and result["log"] == ""
    result = run_update(machine, server["url"])
    [told] = outbox(machine, "anna")
    assert told.startswith("warning: update failed ") and told.endswith(", 3 tries today")
    assert f"no {server['url']}/enoughy.zip: " in told and "404" in told  # with the reason
    assert result["log"].count("3 tries today") == 1
    result = run_update(machine, server["url"])  # the fourth says nothing more
    assert len(outbox(machine, "anna")) == 1 and result["log"].count("tries today") == 1
    assert not result["fetched"]
    make_release(server["dir"], "0.6.0", keys)
    assert run_update(machine, server["url"])["version"] == "0.6.0"  # and a release that comes is still taken


def test_what_a_run_cut_off_left_unpacked_is_never_installed(machine, server, keys):
    make_release(server["dir"], "0.6.0", keys)
    left = machine / "program" / "update.tmp"  # the power went before the rename: no release yet, v0.5.0 runs on, whole
    left.mkdir()
    (left / "VERSION").write_text("0.9.0")
    (left / "extra.py").write_text("# never signed\n")
    result = run_update(machine, server["url"])
    assert result["releases"] == ["v0.5.0", "v0.6.0"]
    assert not (machine / "program" / "v0.6.0" / "extra.py").exists()


def test_a_release_with_a_file_that_leads_out_of_its_folder_is_refused(tmp_path):
    zip_path = tmp_path / "enoughy.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        z.writestr("../launcher.py", "# not ours\n")
    with pytest.raises(ValueError):
        update.unpack(zip_path, tmp_path / "update.tmp")
    assert not (tmp_path / "launcher.py").exists()


def test_the_key_the_machines_check_with_is_whole():
    """That it is the signing key's own half, release.ps1 checks."""
    modulus, exponent = update.public_key(REPO / "monitor" / "release_key.txt")
    assert modulus.bit_length() == 3072 and exponent == 65537


def test_a_signature_of_the_wrong_length_is_no_signature(keys):
    assert not update.signature_matches(b"data", b"\x00" * 10, update.public_key(keys["txt"]))


# --- the launcher ---

STUB_MONITOR = """
import sys, time
from pathlib import Path
state = Path(__file__).parent.parent.parent / "state"
with open(state / "starts.txt", "a") as f:
    f.write(Path(__file__).parent.name + "\\n")
if "{dies}":
    sys.exit(1)
while (state / "running").exists():  # the test ends it; a launcher killed leaves it behind
    time.sleep(0.05)
"""

# brings v0.6.0 at its first run, as the real one would: whole, under another name, then renamed
STUB_UPDATER = """
import shutil
from pathlib import Path
here = Path(__file__).parent
new = here.parent / "v0.6.0"
if here.name == "v0.5.0" and not new.exists() and (here.parent.parent / "state" / "release_waiting").exists():
    shutil.copytree(here, here.parent / "update.tmp")
    (here.parent / "update.tmp").rename(new)
"""


@pytest.fixture
def launcher(machine):
    """Starts launcher.py on the machine, with a short wait between its rounds."""
    state = machine / "state"
    (state / "running").write_text("")
    (machine / "program" / "v0.5.0" / "monitor.py").write_text(STUB_MONITOR.format(dies=""))
    (machine / "program" / "v0.5.0" / "update.py").write_text(STUB_UPDATER)
    processes = []

    def start():
        processes.append(subprocess.Popen(
            [sys.executable, str(machine / "program" / "launcher.py"), "--every", "0.3", "--look", "0.05"]))

    yield start
    for process in processes:
        process.kill()
        process.wait()
    (state / "running").unlink()  # ends the monitors left behind
    time.sleep(0.2)


def starts(machine: Path, at_least: int) -> list:
    """The release folders the monitor was started from, in order, once there are that many."""
    file = machine / "state" / "starts.txt"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        lines = file.read_text().split() if file.exists() else []
        if len(lines) >= at_least:
            return lines
        time.sleep(0.05)
    raise AssertionError(f"the monitor started {len(lines)} times, not {at_least}")


def test_the_launcher_restarts_the_monitor_from_the_release_the_updater_brought(machine, launcher):
    launcher()
    assert starts(machine, 1) == ["v0.5.0"]
    (machine / "state" / "release_waiting").write_text("")
    assert starts(machine, 2) == ["v0.5.0", "v0.6.0"]
    time.sleep(1)
    assert starts(machine, 2) == ["v0.5.0", "v0.6.0"]  # and leaves it running, round after round


def test_the_launcher_runs_the_highest_version_and_no_folder_still_being_unpacked(machine, launcher):
    program = machine / "program"
    shutil.copytree(program / "v0.5.0", program / "v0.10.0")  # by number, not by letter: above v0.5.0 and v0.9.0
    shutil.copytree(program / "v0.5.0", program / "v0.9.0")
    shutil.copytree(program / "v0.5.0", program / "update.tmp")
    launcher()
    assert starts(machine, 1) == ["v0.10.0"]


def test_the_launcher_restarts_a_monitor_that_died(machine, launcher):
    (machine / "program" / "v0.5.0" / "monitor.py").write_text(STUB_MONITOR.format(dies="yes"))
    launcher()
    assert starts(machine, 3)[:3] == ["v0.5.0"] * 3
