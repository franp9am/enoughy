"""The Linux backend against a logind and a systemd that are only pretended:
what it asks of them, and what it makes of their answers."""
import json
import socket
import subprocess
import tempfile
import threading
from pathlib import Path

import pytest

pytest.importorskip("pwd", reason="os_linux is Linux only")  # it imports this one, which Windows has not

import os_linux


class FakeSystemd:
    """Answers `loginctl` from `sessions`, session id to properties, and
    notes every other command."""

    def __init__(self):
        self.sessions = {}
        self.vanished = set()  # listed, and gone by the time it is shown
        self.logind_down = False
        self.refused = set()  # the names on the system's bus where nobody answers
        self.commands = []

    def run(self, command):
        answer = lambda code, out="": subprocess.CompletedProcess(command, code, out, "")
        if command[:2] == ["loginctl", "list-sessions"]:
            if self.logind_down:
                return answer(1)
            return answer(0, "".join(f"{id_} 1000 x seat0\n" for id_ in self.sessions))
        if command[:2] == ["loginctl", "show-session"]:
            if command[2] in self.vanished:
                return answer(1)
            return answer(0, "".join(f"{k}={v}\n" for k, v in self.sessions[command[2]].items()))
        self.commands.append(command)
        if command[:3] == ["busctl", "--system", "call"] and command[3] in self.refused:
            return answer(1)
        return answer(0)


def session(name, **changed):
    return {"Name": name, "Class": "user", "Active": "yes", "LockedHint": "no", "Remote": "no", **changed}


@pytest.fixture
def systemd(monkeypatch):
    fake = FakeSystemd()
    monkeypatch.setattr(os_linux, "_run", fake.run)
    return fake


def test_the_child_in_the_foreground_is_logged_in(systemd):
    systemd.sessions = {"3": session("kid")}
    assert os_linux.user_logged_in("kid")
    assert not os_linux.user_logged_in("parent")


@pytest.mark.parametrize("changed", [
    {"Active": "no"},  # another user switched to
    {"Class": "manager"},  # the service manager every login has beside it
    {"Class": "greeter"},  # the login screen
])
def test_nobody_is_at_a_background_screen_or_in_a_session_of_the_system(systemd, changed):
    systemd.sessions = {"3": session("kid", **changed)}
    assert not os_linux.user_logged_in("kid")


LOGIN_SCREEN_OF_GDM = ["busctl", "--system", "call", "org.gnome.DisplayManager",
                       "/org/gnome/DisplayManager/LocalDisplayFactory",
                       "org.gnome.DisplayManager.LocalDisplayFactory", "CreateTransientDisplay"]


def test_a_screen_marked_locked_still_counts_and_is_sent_to_the_login_screen(systemd):
    # the child sets the mark by hand with one command: it stops no count, it costs them the screen
    systemd.sessions = {"3": session("kid", LockedHint="yes")}
    assert os_linux.user_logged_in("kid")
    assert systemd.commands == [LOGIN_SCREEN_OF_GDM]


def test_behind_the_login_screen_the_session_is_not_in_front_and_nothing_more_is_asked(systemd):
    systemd.sessions = {"3": session("kid", LockedHint="yes", Active="no"), "c1": session("gdm", Class="greeter")}
    assert not os_linux.user_logged_in("kid")
    assert systemd.commands == []


def test_an_unlocked_screen_and_another_s_locked_one_are_left_alone(systemd):
    systemd.sessions = {"3": session("kid"), "7": session("parent", LockedHint="yes", Active="no")}
    assert os_linux.user_logged_in("kid")
    assert systemd.commands == []


def test_where_gdm_does_not_answer_the_other_display_managers_are_asked(systemd):
    systemd.refused = {"org.gnome.DisplayManager"}
    systemd.sessions = {"3": session("kid", LockedHint="yes")}
    assert os_linux.user_logged_in("kid")
    assert [command[3] for command in systemd.commands] == ["org.gnome.DisplayManager", "org.freedesktop.DisplayManager"]
    assert systemd.commands[-1][-1] == "SwitchToGreeter"


def test_without_any_login_screen_a_locked_screen_goes_on_counting(systemd, monkeypatch):
    systemd.refused = {"org.gnome.DisplayManager", "org.freedesktop.DisplayManager"}
    systemd.sessions = {"3": session("kid", LockedHint="yes")}
    assert os_linux.user_logged_in("kid")
    def hang(command):
        if command[0] == "busctl":
            raise OSError("busctl gave no answer")
        return systemd.run(command)
    monkeypatch.setattr(os_linux, "_run", hang)
    assert os_linux.user_logged_in("kid")


class FakeHyprland:
    """Answers one question on a socket where Hyprland has its own."""

    def __init__(self, runtime, uid: int, answer: bytes):
        folder = runtime / str(uid) / "hypr" / "signature"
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


@pytest.fixture
def runtime(monkeypatch):
    """The folder of the users' runtime folders, the kid's being 1001. Short, as a socket's path must be."""
    with tempfile.TemporaryDirectory(prefix="eny") as folder:
        monkeypatch.setattr(os_linux, "RUNTIME_DIR", Path(folder))
        monkeypatch.setattr(os_linux.pwd, "getpwnam", lambda user: type("Entry", (), {"pw_uid": 1001})())
        yield Path(folder)


@pytest.mark.parametrize("answer, locked", [
    (json.dumps({"locked": True}).encode(), True),
    (json.dumps({"locked": False}).encode(), False),
    (b"unknown request", False),  # a Hyprland from before the question existed
    (b'{"locked": "yes"}', False),
    (b"[]", False),
])
def test_hyprland_is_asked_on_its_socket_and_only_a_plain_yes_sends_to_the_login_screen(systemd, runtime, answer, locked):
    hyprland = FakeHyprland(runtime, 1001, answer)
    systemd.sessions = {"3": session("kid")}
    assert os_linux.user_logged_in("kid")
    assert hyprland.asked == [b"j/locked"]
    assert systemd.commands == ([LOGIN_SCREEN_OF_GDM] if locked else [])
    hyprland.listening.close()


def test_hyprland_is_not_asked_for_a_child_who_is_not_in_front(systemd, runtime):
    hyprland = FakeHyprland(runtime, 1001, json.dumps({"locked": True}).encode())
    systemd.sessions = {"3": session("kid", Active="no")}
    assert not os_linux.user_logged_in("kid")
    assert hyprland.asked == [] and systemd.commands == []
    hyprland.listening.close()


def test_without_a_socket_with_a_dead_one_or_without_the_account_hyprland_is_not_locked(systemd, runtime, monkeypatch):
    systemd.sessions = {"3": session("kid")}
    assert os_linux.user_logged_in("kid")
    folder = runtime / "1001" / "hypr" / "signature"
    folder.mkdir(parents=True)
    (folder / ".socket.sock").write_text("no socket")
    assert os_linux.user_logged_in("kid")
    def unknown(user):
        raise KeyError(user)
    monkeypatch.setattr(os_linux.pwd, "getpwnam", unknown)
    assert os_linux.user_logged_in("kid")
    assert systemd.commands == []


def test_switching_to_a_parents_locked_screen_is_nobody_else_at_the_screen(systemd):
    systemd.sessions = {"3": session("kid", Active="no"), "7": session("parent", LockedHint="yes")}
    assert os_linux.someone_else_at_screen(["kid"]) is None


def test_a_session_that_ends_between_the_list_and_the_look_is_skipped(systemd):
    systemd.sessions = {"3": session("kid"), "7": session("parent")}
    systemd.vanished = {"3"}
    assert not os_linux.user_logged_in("kid")
    assert os_linux.user_logged_in("parent")


def test_without_an_answer_from_logind_the_child_counts_as_here_and_nobody_else_does(systemd):
    systemd.logind_down = True
    assert os_linux.user_logged_in("kid")
    assert os_linux.someone_else_at_screen(["kid"]) is None


def test_another_user_at_the_screen_is_named_and_one_over_ssh_is_not(systemd):
    systemd.sessions = {"3": session("kid", Active="no"), "7": session("parent")}
    assert os_linux.someone_else_at_screen(["kid"]) == "parent"
    systemd.sessions["7"]["Remote"] = "yes"
    assert os_linux.someone_else_at_screen(["kid"]) is None
    systemd.sessions = {"3": session("kid")}
    assert os_linux.someone_else_at_screen(["kid"]) is None


def test_a_shutdown_is_a_timer_of_the_system_after_any_earlier_one_is_cleared(systemd):
    os_linux.order_shutdown(180)
    assert systemd.commands[0][:2] == ["systemctl", "stop"]
    ordered = systemd.commands[-1]
    assert ordered[0] == "systemd-run" and "--on-active=180s" in ordered
    assert ordered[-3:] == ["systemctl", "poweroff", "--check-inhibitors=no"]


def test_a_shutdown_without_delay_powers_off_at_once(systemd):
    os_linux.order_shutdown(0)
    assert systemd.commands[-1] == ["systemctl", "poweroff", "--check-inhibitors=no"]


def test_calling_a_shutdown_off_stops_the_timer(systemd):
    os_linux.abort_shutdown()
    assert ["systemctl", "stop", "enoughy-shutdown.timer", "enoughy-shutdown.service"] in systemd.commands


def test_a_tool_that_hangs_is_an_oserror(monkeypatch):
    def hang(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 10)
    monkeypatch.setattr(subprocess, "run", hang)
    with pytest.raises(OSError):
        os_linux._run(["loginctl"])


def test_a_message_goes_out_as_the_user_on_their_own_bus_and_its_failure_is_swallowed(systemd, monkeypatch):
    monkeypatch.setattr(os_linux.pwd, "getpwnam", lambda user: type("Entry", (), {"pw_uid": 1001})())
    os_linux.notify("0 min ⏳", "kid")
    sent = systemd.commands[-1]
    assert sent[:3] == ["runuser", "-u", "kid"]
    assert "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1001/bus" in sent and sent[-1] == "0 min ⏳"
    os_linux.notify("0 min ⏳", "no-such-account-here")  # must not raise


@pytest.mark.parametrize("delay, left", [(180, "3 min"), (60, "1 min"), (30, "30 s")])
def test_the_message_before_a_shutdown_says_how_long_is_left(monkeypatch, delay, left):
    sent = []
    monkeypatch.setattr(os_linux, "notify", lambda message, user: sent.append((message, user)))
    os_linux.notify_shutdown("0 min ⏳", delay, "kid")
    assert sent == [(f"0 min ⏳ → ⏻ {left}", "kid")]
