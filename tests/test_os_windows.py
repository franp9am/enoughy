"""The Windows backend against a shutdown.exe that is only pretended."""
import subprocess

import pytest

import os_windows


class FakeShutdownExe:
    """Like Windows, it holds one shutdown order at a time and refuses a
    second while that one is pending, whoever placed it."""

    def __init__(self):
        self.pending = None  # the delay of the order that is pending
        self.aborts = 0  # each one that cancels something tells the child so on screen

    def run(self, command, **kwargs):
        if "/a" in command:
            self.aborts += 1
            self.pending = None
        elif self.pending is None:
            self.pending = int(command[command.index("/t") + 1])
        else:
            return subprocess.CompletedProcess(command, 1190)  # "a system shutdown has already been scheduled"
        return subprocess.CompletedProcess(command, 0)


@pytest.fixture
def shutdown_exe(monkeypatch):
    fake = FakeShutdownExe()
    monkeypatch.setattr(os_windows.subprocess, "run", fake.run)
    return fake


def test_a_shutdown_the_child_ordered_for_next_year_does_not_block_the_monitors(shutdown_exe):
    shutdown_exe.pending = 365 * 24 * 60 * 60

    os_windows.order_shutdown(180)

    assert shutdown_exe.pending == 180


def test_a_shutdown_with_nothing_pending_is_ordered_without_an_abort(shutdown_exe):
    os_windows.order_shutdown(180)

    assert shutdown_exe.pending == 180
    assert shutdown_exe.aborts == 0
