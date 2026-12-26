"""Whether an account is an administrator, and making it one: asked of the real
Windows where the test changes nothing, and of GitHub's throwaway Windows where
it does."""
import os
import secrets
import subprocess
import sys

import pytest

import os_windows

on_windows = pytest.mark.skipif(sys.platform != "win32", reason="asks the real Windows")
on_githubs_windows = pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true",
    reason="creates an account, so only on GitHub's throwaway Windows",
)
NOBODY = "no-such-enoughy-kid"


@on_windows
def test_windows_tells_what_it_calls_its_administrators():
    assert os_windows._administrators()


@on_windows
def test_whoever_runs_the_tests_is_an_administrator_or_is_not():
    assert os_windows.is_administrator(os.environ["USERNAME"]) in (True, False)


@on_windows
def test_of_an_account_that_does_not_exist_windows_says_nothing():
    assert os_windows.is_administrator(NOBODY) is None


@on_windows
def test_an_account_that_does_not_exist_is_not_made_an_administrator():
    with pytest.raises(OSError):
        os_windows.make_administrator(NOBODY)


def test_whatever_goes_wrong_with_the_question_is_no_answer(monkeypatch):
    def fail():
        raise ValueError("not what Windows should say")
    monkeypatch.setattr(os_windows, "_administrators", fail)
    assert os_windows.is_administrator("kid") is None


@on_githubs_windows
def test_a_standard_user_is_made_an_administrator():
    kid = "enoughy-test-kid"
    password = secrets.token_hex(4) + "aA1!"  # under 15 characters, or `net user` stops to ask
    subprocess.run(["net", "user", kid, password, "/add"], check=True, capture_output=True, stdin=subprocess.DEVNULL)
    try:
        assert os_windows.is_administrator(kid) is False
        os_windows.make_administrator(kid)
        assert os_windows.is_administrator(kid) is True
    finally:
        subprocess.run(["net", "user", kid, "/delete"], capture_output=True, stdin=subprocess.DEVNULL)
