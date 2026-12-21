"""The Linux backend against a logind and a systemd that are only pretended:
what it asks of them, and what it makes of their answers."""
import subprocess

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


def test_a_locked_screen_counts_since_the_child_can_set_the_mark_by_hand(systemd):
    systemd.sessions = {"3": session("kid", LockedHint="yes")}
    assert os_linux.user_logged_in("kid")


@pytest.fixture
def locked_screen_is_free(systemd, monkeypatch, tmp_path):
    """The parent chose that a locked screen does not count; the desktop's answer is the test's."""
    (tmp_path / "kid").mkdir()
    (tmp_path / "kid" / os_linux.LOCKED_SCREEN_FILE).write_text("free\n")
    monkeypatch.setattr(os_linux, "DATA_DIR", tmp_path)
    monkeypatch.setattr(os_linux.pwd, "getpwnam", lambda user: type("Entry", (), {"pw_uid": 1001})())
    desktop = {"locked": True, "asked": []}
    monkeypatch.setattr(os_linux.linux_lock, "screen_locked",
                        lambda session, uid: desktop["asked"].append((session, uid)) or desktop["locked"])
    return desktop


def test_where_the_parent_chose_so_a_screen_the_desktop_calls_locked_does_not_count(systemd, locked_screen_is_free):
    systemd.sessions = {"3": session("kid", Id="3")}
    assert not os_linux.user_logged_in("kid")
    assert locked_screen_is_free["asked"] == [("3", 1001)]
    locked_screen_is_free["locked"] = False
    assert os_linux.user_logged_in("kid")


def test_logind_s_mark_alone_stops_no_count_there_either(systemd, locked_screen_is_free):
    locked_screen_is_free["locked"] = False
    systemd.sessions = {"3": session("kid", Id="3", LockedHint="yes")}
    assert os_linux.user_logged_in("kid")


@pytest.mark.parametrize("content", ["counts\n", "", "anything else", None])
def test_without_the_parent_s_word_the_desktop_is_not_even_asked(systemd, locked_screen_is_free, tmp_path, content):
    file = tmp_path / "kid" / os_linux.LOCKED_SCREEN_FILE
    file.unlink() if content is None else file.write_text(content)
    systemd.sessions = {"3": session("kid", Id="3")}
    assert os_linux.user_logged_in("kid")
    assert locked_screen_is_free["asked"] == []


def test_a_child_whose_account_cannot_be_looked_up_counts_as_here(systemd, locked_screen_is_free, monkeypatch):
    def unknown(user):
        raise KeyError(user)
    monkeypatch.setattr(os_linux.pwd, "getpwnam", unknown)
    systemd.sessions = {"3": session("kid", Id="3")}
    assert os_linux.user_logged_in("kid")


def test_switching_to_a_parents_locked_screen_is_nobody_else_at_the_screen(systemd):
    systemd.sessions = {"3": session("kid", Active="no"), "7": session("parent", LockedHint="yes")}
    assert os_linux.another_user_at_screen("kid") is None


def test_a_session_that_ends_between_the_list_and_the_look_is_skipped(systemd):
    systemd.sessions = {"3": session("kid"), "7": session("parent")}
    systemd.vanished = {"3"}
    assert not os_linux.user_logged_in("kid")
    assert os_linux.user_logged_in("parent")


def test_without_an_answer_from_logind_the_child_counts_as_here_and_nobody_else_does(systemd):
    systemd.logind_down = True
    assert os_linux.user_logged_in("kid")
    assert os_linux.another_user_at_screen("kid") is None


def test_another_user_at_the_screen_is_named_and_one_over_ssh_is_not(systemd):
    systemd.sessions = {"3": session("kid", Active="no"), "7": session("parent")}
    assert os_linux.another_user_at_screen("kid") == "parent"
    systemd.sessions["7"]["Remote"] = "yes"
    assert os_linux.another_user_at_screen("kid") is None
    systemd.sessions = {"3": session("kid")}
    assert os_linux.another_user_at_screen("kid") is None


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
