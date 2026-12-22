"""The question to a desktop whether its screen is locked, against a /proc and
a Hyprland that are only pretended: whom it believes, and whom it does not."""
import json
import os
import shutil
import socket
import tempfile
import threading
from pathlib import Path

import pytest

pytest.importorskip("pwd", reason="linux_lock is Linux only")

import linux_lock

ME = os.getuid() if hasattr(os, "getuid") else 0
SESSION = "6"


class Machine:
    """A /proc with the processes a test puts there, and a runtime folder."""

    def __init__(self, folder: Path):
        self.proc = folder / "proc"
        self.runtime = folder / "run"
        self.programs = folder / "bin"
        for made in (self.proc, self.runtime, self.programs):
            made.mkdir()

    def program(self, name: str) -> str:
        (self.programs / name).write_text(name)
        return str(self.programs / name)

    def process(self, pid: int, program: str, cgroup=f"0::/user.slice/user-1000.slice/session-{SESSION}.scope",
                opened=("/dev/null",)):
        """Running that program in that cgroup; /dev/null stands for a keyboard."""
        entry = self.proc / str(pid)
        (entry / "fd").mkdir(parents=True)
        (entry / "exe").symlink_to(program)
        (entry / "cgroup").write_text(cgroup + "\n")
        for number, target in enumerate(opened):
            (entry / "fd" / str(number)).symlink_to(target)


@pytest.fixture
def machine(monkeypatch):
    # not pytest's tmp_path: a socket's path has to fit in 108 bytes
    folder = Path(tempfile.mkdtemp(prefix="lock"))
    made = Machine(folder)
    monkeypatch.setattr(linux_lock, "PROC", made.proc)
    monkeypatch.setattr(linux_lock, "RUNTIME_DIR", made.runtime)
    monkeypatch.setattr(linux_lock, "INPUT_DEVICE_MAJOR", os.major(os.stat("/dev/null").st_rdev))
    yield made
    shutil.rmtree(folder)


@pytest.fixture
def desktop(machine, monkeypatch):
    """A desktop that owns the screen of the session, with the answer a test gives it."""
    said = {"locked": True}
    program = machine.program("desktop")
    monkeypatch.setattr(linux_lock, "COMPOSITORS", {program: lambda pid, uid: said["locked"]})
    machine.process(500, program)
    said["program"] = program
    return said


def test_the_desktop_that_owns_the_screen_is_believed(machine, desktop):
    assert linux_lock.screen_locked(SESSION, ME)
    desktop["locked"] = False
    assert not linux_lock.screen_locked(SESSION, ME)


def test_a_desktop_nobody_knows_how_to_ask_has_no_locked_screen(machine, desktop):
    shutil.rmtree(machine.proc / "500")
    machine.process(500, machine.program("another-desktop"))
    assert not linux_lock.screen_locked(SESSION, ME)


def test_a_file_of_the_same_name_that_is_not_the_same_file_is_nobody(machine, desktop, monkeypatch):
    # what a child sees to in a mount namespace of their own: the name of the real one
    shutil.rmtree(machine.proc / "500")
    machine.process(500, machine.program("forged"))
    monkeypatch.setattr(linux_lock.os, "readlink", lambda path: desktop["program"])
    assert not linux_lock.screen_locked(SESSION, ME)


def test_one_without_a_keyboard_runs_in_a_window_and_is_nobody(machine, desktop):
    shutil.rmtree(machine.proc / "500")
    machine.process(500, desktop["program"], opened=(desktop["program"],))
    assert not linux_lock.screen_locked(SESSION, ME)


def test_the_desktop_of_another_session_or_another_user_is_not_asked(machine, desktop):
    assert not linux_lock.screen_locked("7", ME)
    assert not linux_lock.screen_locked(SESSION, ME + 1)


def test_a_desktop_run_as_a_service_of_the_user_belongs_to_the_display_session(machine, desktop, monkeypatch):
    shutil.rmtree(machine.proc / "500")
    machine.process(500, desktop["program"],
                    cgroup=f"0::/user.slice/user-{ME}.slice/user@{ME}.service/session.slice/wayland-wm@x.service")
    monkeypatch.setattr(linux_lock, "_display_session", lambda uid: SESSION)
    assert linux_lock.screen_locked(SESSION, ME)
    monkeypatch.setattr(linux_lock, "_display_session", lambda uid: None)
    assert not linux_lock.screen_locked(SESSION, ME)


def test_two_that_answer_differently_are_not_locked(machine, desktop, monkeypatch):
    unlocked = machine.program("second")
    monkeypatch.setattr(linux_lock, "COMPOSITORS", {**linux_lock.COMPOSITORS, unlocked: lambda pid, uid: False})
    machine.process(501, unlocked)
    assert not linux_lock.screen_locked(SESSION, ME)


def test_a_process_that_ends_during_the_look_is_skipped(machine, desktop):
    (machine.proc / "777").mkdir()  # no exe, no cgroup: gone already
    (machine.proc / "self").mkdir()
    assert linux_lock.screen_locked(SESSION, ME)


class FakeHyprland:
    """Answers one question on a socket where Hyprland has its own."""

    def __init__(self, machine: Machine, answer: bytes):
        folder = machine.runtime / str(ME) / "hypr" / "signature"
        folder.mkdir(parents=True)
        self.asked = []
        self.listening = socket.socket(socket.AF_UNIX)
        self.listening.bind(str(folder / ".socket.sock"))
        self.listening.listen()
        threading.Thread(target=self.serve, args=(answer,), daemon=True).start()

    def serve(self, answer: bytes):
        while True:
            try:
                asking, _ = self.listening.accept()
            except OSError:
                return
            with asking:
                question = asking.recv(64)
                if not question:
                    continue  # connected and left without asking, which is no question
                self.asked.append(question)
                asking.sendall(answer)


@pytest.mark.parametrize("answer, locked", [
    (json.dumps({"locked": True}).encode(), True),
    (json.dumps({"locked": False}).encode(), False),
    (b"unknown request", False),  # a Hyprland from before the question existed
    (b'{"locked": "yes"}', False),
    (b"[]", False),
])
def test_hyprland_is_asked_on_its_socket_and_only_a_plain_yes_is_one(machine, answer, locked):
    hyprland = FakeHyprland(machine, answer)
    assert linux_lock._hyprland_locked(os.getpid(), ME) is locked
    assert hyprland.asked == [b"j/locked"]
    hyprland.listening.close()


def test_a_socket_with_another_process_behind_it_is_not_asked(machine):
    hyprland = FakeHyprland(machine, json.dumps({"locked": True}).encode())
    assert not linux_lock._hyprland_locked(os.getpid() + 1, ME)
    assert hyprland.asked == []
    hyprland.listening.close()


def test_without_a_socket_or_with_a_dead_one_hyprland_is_not_locked(machine):
    assert not linux_lock._hyprland_locked(os.getpid(), ME)
    folder = machine.runtime / str(ME) / "hypr" / "signature"
    folder.mkdir(parents=True)
    (folder / ".socket.sock").write_text("no socket")
    assert not linux_lock._hyprland_locked(os.getpid(), ME)


class FakeBus:
    """A message bus with GNOME's shell on it as connection :1.30, process 500."""

    def __init__(self):
        self.owners = {"org.gnome.ScreenSaver": 's ":1.30"'}  # as before GNOME 49
        self.processes = {":1.30": 500, ":1.99": 999}
        self.active = {":1.30": "b true", ":1.99": "b true"}
        self.asked = []

    def ask(self, uid, destination, path, interface, method, *arguments):
        self.asked.append((destination, method))
        if method == "GetNameOwner":
            return self.owners.get(arguments[1])
        if method == "GetConnectionUnixProcessID":
            return f"u {self.processes[arguments[1]]}" if arguments[1] in self.processes else None
        return self.active.get(destination)


@pytest.fixture
def bus(monkeypatch):
    fake = FakeBus()
    monkeypatch.setattr(linux_lock, "_ask_on_the_bus", fake.ask)
    return fake


def test_gnome_s_shell_is_asked_by_its_own_connection_and_believed(bus):
    assert linux_lock._gnome_locked(500, ME)
    assert bus.asked[-1] == (":1.30", "GetActive")  # not by the name, which could change hands in between
    bus.active[":1.30"] = "b false"
    assert not linux_lock._gnome_locked(500, ME)


def test_another_process_under_the_shell_s_name_is_not_asked(bus):
    bus.owners = {"org.gnome.ScreenSaver": 's ":1.99"'}
    assert not linux_lock._gnome_locked(500, ME)
    assert ("org.gnome.ScreenSaver", "GetActive") not in bus.asked and (":1.99", "GetActive") not in bus.asked


def test_a_newer_shell_is_found_under_its_own_name_past_the_helper_with_the_old_one(bus):
    bus.owners = {"org.gnome.Shell.ScreenShield": 's ":1.30"', "org.gnome.ScreenSaver": 's ":1.99"'}
    bus.active[":1.99"] = "b false"
    assert linux_lock._gnome_locked(500, ME)
    bus.owners = {"org.gnome.Shell.ScreenShield": 's ":1.99"', "org.gnome.ScreenSaver": 's ":1.30"'}
    bus.active = {":1.30": "b false", ":1.99": "b true"}
    assert not linux_lock._gnome_locked(500, ME)


@pytest.mark.parametrize("owner", [None, "", 's "org.gnome.ScreenSaver"', 's ":1.30', "u 500"])
def test_a_bus_without_the_name_or_with_a_strange_answer_is_not_locked(bus, owner):
    bus.owners = {name: owner for name in linux_lock.GNOME_LOCK_SCREEN_NAMES}
    assert not linux_lock._gnome_locked(500, ME)
    assert {method for _, method in bus.asked} == {"GetNameOwner"}


def test_a_bus_that_does_not_answer_is_not_locked(bus):
    bus.active = {}
    assert not linux_lock._gnome_locked(500, ME)
    del bus.processes[":1.30"]
    assert not linux_lock._gnome_locked(500, ME)


def test_the_question_goes_out_as_the_user_on_their_own_bus(machine, monkeypatch):
    ran = []
    def run(command, **how):
        ran.append(command)
        return linux_lock.subprocess.CompletedProcess(command, 0, "b true\n", "")
    monkeypatch.setattr(linux_lock.subprocess, "run", run)
    monkeypatch.setattr(linux_lock.pwd, "getpwuid", lambda uid: type("Entry", (), {"pw_name": "kid"})())
    assert linux_lock._ask_on_the_bus(1001, "a.b", "/a", "a.b", "Get", "s", "x") == "b true"
    assert ran[0][:4] == ["runuser", "-u", "kid", "--"]
    assert ran[0][4:] == ["busctl", f"--address=unix:path={machine.runtime}/1001/bus", "call", "a.b", "/a", "a.b", "Get", "s", "x"]


def test_a_tool_that_fails_or_hangs_or_an_account_that_is_gone_is_no_answer(monkeypatch):
    failed = lambda command, **how: linux_lock.subprocess.CompletedProcess(command, 1, "b true\n", "refused")
    monkeypatch.setattr(linux_lock.subprocess, "run", failed)
    monkeypatch.setattr(linux_lock.pwd, "getpwuid", lambda uid: type("Entry", (), {"pw_name": "kid"})())
    assert linux_lock._ask_on_the_bus(1001, "a.b", "/a", "a.b", "Get") is None
    def hang(command, **how):
        raise linux_lock.subprocess.TimeoutExpired(command, 2)
    monkeypatch.setattr(linux_lock.subprocess, "run", hang)
    assert linux_lock._ask_on_the_bus(1001, "a.b", "/a", "a.b", "Get") is None
    def gone(uid):
        raise KeyError(uid)
    monkeypatch.setattr(linux_lock.pwd, "getpwuid", gone)
    assert linux_lock._ask_on_the_bus(1001, "a.b", "/a", "a.b", "Get") is None
