"""What one tick does on the child's machine, told as short
scenarios with a clock. The machine itself (who is logged in, the message
on screen, the shutdown) is recorded instead of done, and every file the
monitor touches lives in a temp dir. Offline unless a test goes online."""
import datetime
import hashlib
import hmac
import random

import pytest

import monitor
import os_tooling
import remote_sync
from config import (
    CHECK_INTERVAL_SECONDS,
    GRACE_CHECK_SECONDS,
    MAX_WRONG_CODES_PER_DAY,
    SHUTDOWN_DELAYS_SECONDS,
    SIGNATURE_CHARS,
)
from remote_sync import Grant, SettingsChange, SyncAnswer
from settings import settings_in_force, write_settings_file

HOUR = 60 * 60
SHUTDOWN_DELAY_SECONDS = SHUTDOWN_DELAYS_SECONDS[0]  # of a day's first shutdown, which most scenarios are
NIGHT_HOUR = 21  # the first hour outside the allowed window below
SETTINGS = {  # what the settings file holds in every scenario, whatever the defaults are
    "DAILY_LIMIT_SECONDS": HOUR,
    "MAX_CARRYOVER_SECONDS": 5 * HOUR,
    "ALLOWED_HOURS": ["6:00", f"{NIGHT_HOUR}:00"],
    "DAILY_LIMIT_OVERRIDES": {},
    "ALLOWED_HOURS_OVERRIDES": {},
}
KID = "kid"
SISTER = "sis"  # a second child of the machine, in the scenarios that have one
SECRET = b"\x01\x02\x03\x04"
TODAY = datetime.date(2026, 9, 14)  # Monday
TOMORROW = TODAY + datetime.timedelta(days=1)
A_CHECK_LATER = datetime.timedelta(seconds=GRACE_CHECK_SECONDS)  # the next tick while a shutdown counts down


def at(hour, minute=0, date=TODAY):
    return datetime.datetime(date.year, date.month, date.day, hour, minute, 0)


class Machine:
    """The child's PC as the monitor sees it and acts on it."""

    def __init__(self):
        self.logged_in = True
        self.other_at_screen = None  # who sits at the unlocked screen and is no child
        self.deadline = None  # when the ordered shutdown comes; a test sets None for a restart
        self.notifications = []  # what the child saw on screen
        self.announced = []  # the delay the child was told with every shutdown
        self.shutdowns = []  # the delay of every shutdown ordered, "called off" for an abort, "logged off"


@pytest.fixture
def machine(monkeypatch):
    m = Machine()
    monkeypatch.setattr(os_tooling, "user_logged_in", lambda user: m.logged_in)
    monkeypatch.setattr(os_tooling, "someone_else_at_screen", lambda users: m.other_at_screen)
    monkeypatch.setattr(os_tooling, "notify", lambda message, user: m.notifications.append(message))

    def notify_shutdown(message, delay, user):
        m.notifications.append(message)
        m.announced.append(delay)

    monkeypatch.setattr(os_tooling, "notify_shutdown", notify_shutdown)
    monkeypatch.setattr(os_tooling, "order_shutdown", lambda delay: m.shutdowns.append(delay))
    monkeypatch.setattr(os_tooling, "abort_shutdown", lambda: m.shutdowns.append("called off"))
    monkeypatch.setattr(os_tooling, "log_off", lambda user: m.shutdowns.append("logged off"))
    real_tick = monitor.tick

    def round_of_the_loop(now, child, secret):
        """What the main loop does for a child, the deadline kept as it keeps it."""
        m.deadline = monitor.call_off_stale_shutdown(m.deadline, now, [child])
        m.deadline = real_tick(now, child, secret, m.deadline)

    monkeypatch.setattr(monitor, "tick", round_of_the_loop)
    return m


@pytest.fixture
def files(tmp_path, monkeypatch):
    """Every file the monitor touches, redirected into tmp_path, with SETTINGS
    in force. No server url is written, so the monitor is offline until a test
    calls write_server_files()."""
    monkeypatch.setattr(monitor, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(monitor, "SHARED_DIR", tmp_path / "shared")
    data_dir = tmp_path / "data" / KID  # as the installer leaves them
    shared = tmp_path / "shared" / KID
    data_dir.mkdir(parents=True)
    shared.mkdir(parents=True)
    paths = {
        "data_dir": data_dir,
        "today": data_dir / f"{TODAY.isoformat()}.json",
        "redeem": shared / "extra_time.txt",
        "remaining": shared / "remaining_time.txt",
        "settings": data_dir / "settings.json",
        "server_url": data_dir / "server_url.txt",
        "token": data_dir / "child_token.txt",
        "applied_grants": data_dir / "applied_grants.json",
        "outcome": data_dir / "settings_change_outcome.json",
    }
    write_settings_file(SETTINGS, paths["settings"])
    return paths


def write_server_files(files):
    files["server_url"].write_text("https://screentime.example.com\n", encoding="utf-8")
    files["token"].write_text("child-token-123\n", encoding="utf-8")


def write_day(files, date=TODAY, spent=0, granted=0, last_tick=None, attempts=0):
    data = monitor.load_data("never-there.json")  # the defaults
    data.update(time_spent_sec=spent, granted_sec=granted, last_tick=last_tick, shutdown_attempts=attempts)
    monitor.save_data(data, files["data_dir"] / f"{date.isoformat()}.json")


def day_data(files, date) -> dict:
    return monitor.load_data(files["data_dir"] / f"{date.isoformat()}.json")


def today_data(files) -> dict:
    return day_data(files, TODAY)


def journal(files) -> list:
    """The lines waiting for the server's journal."""
    return remote_sync.load_unsent_events(files["data_dir"] / "events_unsent.json")


def remaining_shown(files):
    """What the widget would display: seconds, or "night"."""
    text = files["remaining"].read_text(encoding="utf-8")
    return text if text == "night" else int(text)


def redeem_code(minutes, date="2026-09-14") -> str:
    """What the child types: the minutes, and the signature of the date and minutes."""
    sign = hmac.new(SECRET, f"{date}:{minutes}".encode(), hashlib.sha256).hexdigest()[:SIGNATURE_CHARS]
    return f"{minutes}:{sign}"


def wrong_code(minutes) -> str:
    """A guess: the minutes with a signature that is not theirs."""
    right = redeem_code(minutes)
    return right[:-1] + ("0" if right[-1] != "0" else "1")


def guess(files, codes, start=None):
    """One check for each code, as a script would write them into the file."""
    start = start or at(8, 0)
    for number, code in enumerate(codes):
        files["redeem"].write_text(code, encoding="utf-8")
        tick(start + datetime.timedelta(seconds=number * CHECK_INTERVAL_SECONDS))
    return start + datetime.timedelta(seconds=len(codes) * CHECK_INTERVAL_SECONDS)  # the next check


def no_night_code(date="2026-09-14", secret=SECRET) -> str:
    sign = hmac.new(secret, f"{date}:nn".encode(), hashlib.sha256).hexdigest()[:SIGNATURE_CHARS]
    return f"nn:{sign}"


def tick(now):
    monitor.tick(now, KID, SECRET)


def sister_takes_the_screen(files, monkeypatch, spent):
    """The second child switches to her own account, the first one's stays open behind it."""
    data_dir = files["data_dir"].parent / SISTER
    data_dir.mkdir()
    write_settings_file(SETTINGS, data_dir / "settings.json")
    data = monitor.load_data("never-there.json")  # the defaults
    data.update(time_spent_sec=spent)
    monitor.save_data(data, data_dir / f"{TODAY.isoformat()}.json")
    monkeypatch.setattr(os_tooling, "user_logged_in", lambda user: user == SISTER)


# --- ticks -----------------------------------------------------------------


def test_a_tick_charges_the_minute_since_the_last_one(machine, files):
    write_day(files, spent=600, last_tick="2026-09-14 07:59:00")

    tick(at(8, 0))

    data = today_data(files)
    assert data["time_spent_sec"] == 660
    assert data["last_tick"] == "2026-09-14 08:00:00"
    assert remaining_shown(files) == HOUR - 660
    assert machine.shutdowns == []
    assert machine.notifications == []


def test_the_first_tick_of_a_day_creates_the_file_and_charges_one_interval(machine, files):
    tick(at(8, 0))
    assert today_data(files)["time_spent_sec"] == CHECK_INTERVAL_SECONDS
    assert remaining_shown(files) == HOUR - CHECK_INTERVAL_SECONDS


def test_time_up_orders_the_shutdown(machine, files):
    write_day(files, spent=HOUR - CHECK_INTERVAL_SECONDS)

    tick(at(8, 0))  # this tick's own minute uses up the hour

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]  # in the same tick, not one later
    assert machine.deadline == at(8, 0) + datetime.timedelta(seconds=SHUTDOWN_DELAY_SECONDS)
    assert machine.notifications == ["0 min ⏳"]
    assert remaining_shown(files) == 0
    data = today_data(files)
    assert data["time_spent_sec"] == HOUR
    assert data["event_log"] == ["time up, attempt 1 2026-09-14 08:00:00"]


def test_night_time_orders_the_shutdown(machine, files):
    write_day(files, spent=600)

    tick(at(NIGHT_HOUR))

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    assert machine.notifications == ["Night time ⏾"]
    assert remaining_shown(files) == "night"
    assert today_data(files)["time_spent_sec"] == 600


def test_each_shutdown_of_a_day_gets_a_shorter_grace_period_down_to_the_last(machine, files):
    write_day(files, spent=HOUR)

    tick(at(8, 0))
    for minute in (5, 10, 15):
        machine.deadline = None  # the child switched the machine on again
        tick(at(8, minute))

    first, second, later = SHUTDOWN_DELAYS_SECONDS
    assert machine.shutdowns == [first, second, later, later]
    assert machine.announced == [first, second, later, later]
    assert today_data(files)["event_log"][-1] == "time up, attempt 4 2026-09-14 08:15:00"


def test_an_ordinary_tick_starts_the_count_of_shutdowns_again(machine, files):
    """Night shutdowns before six, then the day: its first shutdown gets the
    first delay, not the one after the morning's attempts."""
    write_day(files, spent=HOUR - 2 * CHECK_INTERVAL_SECONDS)

    for minute in (0, 10, 20):
        machine.deadline = None  # the child switched the machine on, again and again
        tick(at(5, minute))
    machine.deadline = None
    tick(at(7, 0))  # the day, with one tick left
    assert today_data(files)["shutdown_attempts"] == 0
    tick(at(7, 0) + datetime.timedelta(seconds=CHECK_INTERVAL_SECONDS))  # it is used up

    first, second, later = SHUTDOWN_DELAYS_SECONDS
    assert machine.shutdowns == [first, second, later, first]
    assert [e for e in today_data(files)["event_log"] if "attempt" in e] == [
        "Night time, attempt 1 2026-09-14 05:00:00",
        "Night time, attempt 2 2026-09-14 05:10:00",
        "Night time, attempt 3 2026-09-14 05:20:00",
        "time up, attempt 1 2026-09-14 07:00:30",
    ]


def test_a_code_starts_the_count_of_shutdowns_again(machine, files):
    write_day(files, spent=HOUR + 600, attempts=2)
    files["redeem"].write_text(redeem_code(5), encoding="utf-8")  # too small for the debt

    tick(at(8, 0))

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    assert today_data(files)["shutdown_attempts"] == 1


def test_a_machine_still_up_after_the_countdown_gets_the_logoff_and_the_undelayed_shutdown(machine, files):
    """The child called the countdown off with `shutdown /a`, or closed the lid
    in it and opened it the same day, the time still up. The logoff comes
    first: it ends a script of the child's that would call this one off too."""
    write_day(files, spent=HOUR)
    end = at(8, 0) + datetime.timedelta(seconds=SHUTDOWN_DELAY_SECONDS)

    tick(at(8, 0))
    tick(end - A_CHECK_LATER)
    tick(end)  # the machine may be going down at this moment
    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    tick(end + A_CHECK_LATER)

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS, "logged off", 0]
    assert today_data(files)["shutdown_attempts"] == 1


def test_the_last_check_of_a_countdown_logs_the_shutdown(machine, files):
    write_day(files, spent=HOUR)

    for seconds in range(0, SHUTDOWN_DELAY_SECONDS, GRACE_CHECK_SECONDS):
        tick(at(8, 0) + datetime.timedelta(seconds=seconds))

    assert today_data(files)["event_log"] == [
        "time up, attempt 1 2026-09-14 08:00:00",
        "shutdown 2026-09-14 08:02:50",
    ]


def test_a_last_order_that_windows_will_not_start_is_not_a_crash(machine, files, monkeypatch):
    write_day(files, spent=HOUR)

    def order(delay):
        machine.shutdowns.append(delay)
        if delay == 0:
            raise OSError("windows is shutting down")

    monkeypatch.setattr(os_tooling, "order_shutdown", order)

    tick(at(8, 0))
    tick(at(8, 4))

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS, "logged off", 0]


def test_the_child_is_warned_five_minutes_before_night_once(machine, files):
    tick(at(20, 54))  # NIGHT_HOUR is 21
    assert machine.notifications == []

    tick(at(20, 55))
    tick(at(20, 56))

    assert machine.notifications == ["5 min ⏾"]
    assert today_data(files)["event_log"] == ["5 minutes to night 2026-09-14 20:55:00"]
    assert machine.shutdowns == []


def test_no_warning_when_night_never_comes(machine, files):
    write_settings_file({**SETTINGS, "ALLOWED_HOURS": ["0:00", "24:00"]}, files["settings"])
    tick(at(23, 55))
    assert machine.notifications == []


def test_the_warning_looks_across_midnight(machine, files):
    write_settings_file({**SETTINGS, "ALLOWED_HOURS": ["6:00", "24:00"]}, files["settings"])
    tick(at(23, 55))
    assert machine.notifications == ["5 min ⏾"]


def test_the_warning_looks_across_midnight_into_the_next_weekday(machine, files):
    # Monday runs to midnight, and Tuesday's own window does not start until 6
    write_settings_file({**SETTINGS, "ALLOWED_HOURS_OVERRIDES": {"mon": ["6:00", "24:00"]}}, files["settings"])
    tick(at(23, 55))
    assert machine.notifications == ["5 min ⏾"]


def test_a_logged_out_child_is_charged_nothing(machine, files):
    machine.logged_in = False
    write_day(files, spent=600)

    tick(at(8, 0))

    assert today_data(files)["time_spent_sec"] == 600
    assert remaining_shown(files) == HOUR - 600  # still published, so the widget does not go blank


def test_a_logged_out_child_is_not_shut_down_at_night(machine, files):
    machine.logged_in = False

    tick(at(NIGHT_HOUR))

    assert machine.shutdowns == []
    assert machine.notifications == []


def test_a_redeem_code_adds_its_time_once(machine, files):
    files["redeem"].write_text(redeem_code(10), encoding="utf-8")
    write_day(files, spent=600)

    tick(at(8, 0))
    assert files["redeem"].read_text(encoding="utf-8") == ""  # taken out once judged
    files["redeem"].write_text(redeem_code(10), encoding="utf-8")  # typed again
    tick(at(8, 1))

    data = today_data(files)
    assert data["granted_sec"] == 600
    assert machine.notifications == ["+10 min ⏳"]
    assert data["event_log"] == ["redeem code 600 2026-09-14 08:00:00"]
    assert data["redeemed_codes"] == [redeem_code(10)]


def test_after_the_days_wrong_codes_no_code_is_read_not_even_a_right_one(machine, files):
    """A script that tries a signature at every check: one in 16**SIGNATURE_CHARS
    is right, and the right one it reaches must win nothing."""
    next_check = guess(files, [wrong_code(600 + n) for n in range(MAX_WRONG_CODES_PER_DAY)])

    files["redeem"].write_text(redeem_code(600), encoding="utf-8")
    tick(next_check)
    files["redeem"].write_text(no_night_code(), encoding="utf-8")
    tick(next_check + datetime.timedelta(seconds=CHECK_INTERVAL_SECONDS))

    data = today_data(files)
    assert data["granted_sec"] == 0
    assert not data["no_night"]
    assert machine.notifications == ["Wrong codes ❌\nLocked today 🔒"]  # told once, at the last wrong one
    last_wrong = next_check - datetime.timedelta(seconds=CHECK_INTERVAL_SECONDS)
    assert data["event_log"] == [  # once, for the server's journal
        f"warning: {MAX_WRONG_CODES_PER_DAY} wrong codes, no code is read until tomorrow {last_wrong}"
    ]


def test_one_wrong_code_fewer_and_a_right_one_still_counts(machine, files):
    next_check = guess(files, [wrong_code(600 + n) for n in range(MAX_WRONG_CODES_PER_DAY - 1)])

    files["redeem"].write_text(redeem_code(10), encoding="utf-8")
    tick(next_check)

    assert today_data(files)["granted_sec"] == 600
    assert machine.notifications == ["+10 min ⏳"]


def test_only_a_wrong_signature_counts_as_a_wrong_code(machine, files):
    """What cannot win is no guess: a code in no format, and a right one typed again."""
    next_check = guess(files, [redeem_code(10)] * MAX_WRONG_CODES_PER_DAY + ["let me in", "60", "x:y:z", ":"] * 3)

    files["redeem"].write_text(redeem_code(20), encoding="utf-8")
    tick(next_check)

    assert today_data(files)["wrong_codes"] == 0
    assert today_data(files)["granted_sec"] == 600 + 1200


def test_the_next_day_reads_codes_again(machine, files):
    guess(files, [wrong_code(600 + n) for n in range(MAX_WRONG_CODES_PER_DAY)])

    files["redeem"].write_text(redeem_code(10, date=TOMORROW.isoformat()), encoding="utf-8")
    tick(at(8, 0, date=TOMORROW))

    assert day_data(files, TOMORROW)["granted_sec"] == 600


def test_a_code_from_another_day_is_refused_and_taken_out_of_the_file(machine, files):
    files["redeem"].write_text(redeem_code(10, date="2026-09-13"), encoding="utf-8")

    tick(at(8, 0))

    assert today_data(files)["granted_sec"] == 0
    assert files["redeem"].read_text(encoding="utf-8") == ""


def test_a_redeem_code_saves_a_machine_whose_time_is_up(machine, files):
    files["redeem"].write_text(redeem_code(10), encoding="utf-8")
    write_day(files, spent=HOUR)

    tick(at(8, 0))

    assert machine.shutdowns == []
    assert today_data(files)["time_spent_sec"] == HOUR + CHECK_INTERVAL_SECONDS


def test_a_redeem_code_in_the_grace_period_calls_the_shutdown_off(machine, files):
    write_day(files, spent=HOUR - CHECK_INTERVAL_SECONDS)

    tick(at(8, 0))
    files["redeem"].write_text(redeem_code(10), encoding="utf-8")
    tick(at(8, 0) + A_CHECK_LATER)

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS, "called off"]
    assert machine.deadline is None
    assert machine.notifications == ["0 min ⏳", "+10 min ⏳"]
    assert remaining_shown(files) == 600  # the countdown was free, and so is the tick that called it off
    assert today_data(files)["event_log"] == [
        "time up, attempt 1 2026-09-14 08:00:00",
        "redeem code 600 2026-09-14 08:00:10",
        "shutdown called off 2026-09-14 08:00:10",
    ]
    tick(at(8, 0) + A_CHECK_LATER + datetime.timedelta(seconds=CHECK_INTERVAL_SECONDS))
    assert remaining_shown(files) == 600 - CHECK_INTERVAL_SECONDS  # the time since the call-off, exactly


def test_somebody_who_is_no_child_at_the_screen_calls_the_shutdown_off(machine, files):
    """The child logged off and a parent logged in: the machine is theirs now."""
    write_day(files, spent=HOUR - CHECK_INTERVAL_SECONDS)

    tick(at(8, 0))
    machine.logged_in = False
    machine.other_at_screen = "mum"
    tick(at(8, 0) + A_CHECK_LATER)

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS, "called off"]
    assert machine.deadline is None
    assert machine.notifications == ["0 min ⏳"]
    assert today_data(files)["shutdown_attempts"] == 1  # counted when ordered
    assert journal(files)[-1] == "shutdown called off, mum at screen 2026-09-14 08:00:10"


def test_a_locked_screen_calls_nothing_off(machine, files):
    """A locked screen or the login screen is nobody, and the shutdown goes on:
    locking and unlocking must not be a way to a fresh countdown."""
    write_day(files, spent=HOUR - CHECK_INTERVAL_SECONDS)

    tick(at(8, 0))
    machine.logged_in = False
    tick(at(8, 0) + A_CHECK_LATER)
    machine.logged_in = True
    tick(at(8, 0) + 2 * A_CHECK_LATER)

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    assert machine.notifications == ["0 min ⏳"]
    assert today_data(files)["shutdown_attempts"] == 1


def test_a_sister_whose_time_is_up_too_does_not_call_the_shutdown_off(machine, files, monkeypatch):
    """Two children without time who switch accounts to and fro: the countdown
    is the machine's, and the second child gets no new one."""
    write_day(files, spent=HOUR - CHECK_INTERVAL_SECONDS)

    tick(at(8, 0))
    sister_takes_the_screen(files, monkeypatch, spent=HOUR)
    for child in (KID, SISTER):
        monitor.tick(at(8, 0) + A_CHECK_LATER, child, SECRET)

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    assert machine.deadline == at(8, 0) + datetime.timedelta(seconds=SHUTDOWN_DELAY_SECONDS)
    assert machine.notifications == ["0 min ⏳"]


def test_a_sister_with_time_calls_the_shutdown_off(machine, files, monkeypatch):
    write_day(files, spent=HOUR - CHECK_INTERVAL_SECONDS)

    tick(at(8, 0))
    sister_takes_the_screen(files, monkeypatch, spent=0)
    for child in (KID, SISTER):
        monitor.tick(at(8, 0) + A_CHECK_LATER, child, SECRET)

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS, "called off"]
    assert machine.deadline is None


def test_a_machine_asleep_overnight_wakes_into_a_new_day_with_its_full_time(machine, files):
    """Asleep with time left and no shutdown pending: the first tick after the
    wake is an ordinary tick of the new day, with yesterday's leftover."""
    write_day(files, spent=HOUR // 2, last_tick="2026-09-14 20:00:00")

    tick(at(7, 0, TOMORROW))

    assert machine.shutdowns == []
    tomorrow = day_data(files, TOMORROW)
    assert tomorrow["carryover_sec"] == HOUR // 2
    assert tomorrow["time_spent_sec"] == CHECK_INTERVAL_SECONDS
    assert tomorrow["event_log"] == ["carryover 1800 sec from previous day 2026-09-15 07:00:00"]
    assert remaining_shown(files) == HOUR + HOUR // 2 - CHECK_INTERVAL_SECONDS


def test_a_machine_asleep_through_the_grace_period_wakes_into_a_new_day_and_is_not_shut_down(machine, files):
    """The child closes the lid, or shuts down with fast startup on, while the
    shutdown counts down; the morning power-on resumes the frozen countdown."""
    write_day(files, spent=HOUR)

    tick(at(20, 0))
    tick(at(7, 0, TOMORROW))  # the next tick is the morning's, and gives the new day its time

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS, "called off"]
    assert machine.deadline is None
    assert today_data(files)["event_log"] == ["time up, attempt 1 2026-09-14 20:00:00"]
    assert "shutdown called off, new day 2026-09-15 07:00:00" in journal(files)
    assert remaining_shown(files) == HOUR - CHECK_INTERVAL_SECONDS


def test_a_machine_asleep_through_the_grace_period_wakes_into_the_next_night_with_a_first_countdown(machine, files):
    """Woken before six the next day: yesterday's countdown is over with its
    day, and the new day's night gets its own, a first one, not the undelayed
    shutdown of a machine that outlived its countdown."""
    write_day(files, spent=600)

    tick(at(NIGHT_HOUR, 30))
    tick(at(5, 0, TOMORROW))

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS, "called off", SHUTDOWN_DELAY_SECONDS]
    assert day_data(files, TOMORROW)["shutdown_attempts"] == 1


def test_a_machine_asleep_through_the_grace_period_wakes_after_the_night_and_is_not_shut_down(machine, files):
    """Switched on before six, put to sleep in the countdown, woken at eight:
    the night is over, the day is the same."""
    write_day(files, spent=600)

    tick(at(5, 30))
    tick(at(8, 0))

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS, "called off"]
    assert today_data(files)["event_log"] == [
        "Night time, attempt 1 2026-09-14 05:30:00",
        "shutdown called off 2026-09-14 08:00:00",
    ]
    assert remaining_shown(files) == HOUR - 600


def test_a_redeem_code_too_small_for_the_debt_does_not_call_the_shutdown_off(machine, files):
    write_day(files, spent=HOUR + 600)

    tick(at(8, 0))
    files["redeem"].write_text(redeem_code(5), encoding="utf-8")
    tick(at(8, 0) + A_CHECK_LATER)

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    assert today_data(files)["granted_sec"] == 300
    # the tick that ordered the shutdown is charged, the countdown is not
    assert today_data(files)["time_spent_sec"] == HOUR + 600 + CHECK_INTERVAL_SECONDS


def test_a_no_night_code_keeps_the_machine_up_at_night(machine, files):
    files["redeem"].write_text(no_night_code(), encoding="utf-8")
    write_day(files, spent=600)

    tick(at(NIGHT_HOUR))
    # the file is empty by now; the day remembers
    tick(at(NIGHT_HOUR) + datetime.timedelta(seconds=CHECK_INTERVAL_SECONDS))

    assert machine.shutdowns == []
    assert machine.notifications == ["No night ⏾ ❌"]
    data = today_data(files)
    assert data["no_night"] is True
    assert data["event_log"] == ["no night code 2026-09-14 21:00:00"]
    assert data["time_spent_sec"] == 600 + 2 * CHECK_INTERVAL_SECONDS


def test_the_day_remembers_its_no_night_code_when_the_file_holds_another(machine, files):
    files["redeem"].write_text(no_night_code(), encoding="utf-8")
    tick(at(20, 0))
    files["redeem"].write_text(redeem_code(10), encoding="utf-8")

    tick(at(NIGHT_HOUR))

    assert machine.shutdowns == []
    assert today_data(files)["granted_sec"] == 600


def test_a_no_night_code_leaves_the_daily_limit_alone(machine, files):
    files["redeem"].write_text(no_night_code(), encoding="utf-8")
    write_day(files, spent=HOUR - CHECK_INTERVAL_SECONDS)

    tick(at(NIGHT_HOUR))

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    assert machine.notifications == ["No night ⏾ ❌", "0 min ⏳"]


def test_a_no_night_code_is_good_on_its_date_only(machine, files):
    files["redeem"].write_text(no_night_code(date="2026-09-13"), encoding="utf-8")
    tick(at(NIGHT_HOUR))
    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    assert machine.notifications == ["Night time ⏾"]


def test_after_a_day_with_no_night_the_night_is_back_at_midnight(machine, files):
    files["redeem"].write_text(no_night_code(), encoding="utf-8")

    tick(at(23, 55))
    tick(at(0, date=TOMORROW))

    assert machine.notifications == ["No night ⏾ ❌", "5 min ⏾", "Night time ⏾"]
    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]


def test_a_no_night_code_signed_with_another_secret_is_ignored(machine, files):
    files["redeem"].write_text(no_night_code(secret=b"\x05\x06\x07\x08"), encoding="utf-8")
    tick(at(NIGHT_HOUR))
    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]


def test_without_a_secret_no_no_night_code_is_accepted(machine, files):
    files["redeem"].write_text(no_night_code(secret=b""), encoding="utf-8")
    monitor.tick(at(NIGHT_HOUR), KID, b"")
    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]


def test_a_no_night_code_in_the_grace_period_calls_the_night_shutdown_off(machine, files):
    write_day(files, spent=600)

    tick(at(NIGHT_HOUR))
    files["redeem"].write_text(no_night_code(), encoding="utf-8")
    tick(at(NIGHT_HOUR) + A_CHECK_LATER)

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS, "called off"]
    assert machine.notifications == ["Night time ⏾", "No night ⏾ ❌"]
    assert remaining_shown(files) == HOUR - 600
    assert today_data(files)["event_log"] == [
        "Night time, attempt 1 2026-09-14 21:00:00",
        "no night code 2026-09-14 21:00:10",
        "shutdown called off 2026-09-14 21:00:10",
    ]


def test_an_extra_time_code_at_night_is_consumed_and_does_not_help(machine, files):
    # the price of one redeem step for both codes; carryover keeps the time for tomorrow
    files["redeem"].write_text(redeem_code(10), encoding="utf-8")

    tick(at(NIGHT_HOUR))

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    assert machine.notifications == ["+10 min ⏳", "Night time ⏾"]
    assert today_data(files)["granted_sec"] == 600


def test_fractions_of_a_second_are_carried_to_the_next_tick_not_lost(machine, files):
    # Every stamp is whole seconds, but each tick stores the truncated wall
    # clock and charges the difference to the previous stamp, so the charges
    # telescope: the day's total is the truncated real span, not ticks x the
    # interval. 50 ticks stay inside the hour; the gaps are one interval plus
    # random milliseconds
    gaps = random.Random(1).choices(range(0, 1000), k=50)
    now = at(8, 0)
    tick(now)
    for gap in gaps:
        now += datetime.timedelta(seconds=CHECK_INTERVAL_SECONDS, milliseconds=gap)
        tick(now)

    real_span = int((now - at(8, 0)).total_seconds())
    assert real_span > 50 * CHECK_INTERVAL_SECONDS  # the fractions add up to something
    assert today_data(files)["time_spent_sec"] == CHECK_INTERVAL_SECONDS + real_span


# --- a new day -------------------------------------------------------------


def test_a_machine_left_on_overnight_opens_the_new_day_at_midnight(machine, files):
    machine.logged_in = False
    write_day(files, spent=HOUR // 2, last_tick="2026-09-14 20:59:00")

    tick(at(0, date=TOMORROW))

    tomorrow = day_data(files, TOMORROW)
    assert tomorrow["carryover_sec"] == HOUR // 2
    assert tomorrow["time_spent_sec"] == 0
    assert tomorrow["last_tick"] is None  # yesterday's ticks do not spill over
    assert remaining_shown(files) == HOUR + HOUR // 2
    assert machine.shutdowns == []


def test_a_logged_in_child_starts_the_new_day_at_midnight(machine, files):
    write_settings_file({**SETTINGS, "ALLOWED_HOURS": ["0:00", "24:00"]}, files["settings"])
    write_day(files, spent=HOUR // 2, last_tick="2026-09-14 23:58:00")

    tick(at(23, 59))
    tick(at(0, date=TOMORROW))

    assert machine.shutdowns == []
    assert today_data(files)["time_spent_sec"] == HOUR // 2 + 60  # the 23:59 tick, charged to yesterday
    tomorrow = day_data(files, TOMORROW)
    assert tomorrow["carryover_sec"] == HOUR // 2 - 60
    assert tomorrow["time_spent_sec"] == CHECK_INTERVAL_SECONDS  # the first tick of a day is flat
    assert remaining_shown(files) == HOUR + tomorrow["carryover_sec"] - CHECK_INTERVAL_SECONDS


# --- with the server -------------------------------------------------------


def test_the_first_tick_reports_a_grant_applied_before_the_reboot(machine, files, sync):
    write_server_files(files)
    write_day(files, granted=600)  # the grant was applied ...
    remote_sync.save_applied_grant_ids([4], files["applied_grants"])  # ... but the server never heard

    tick(at(8, 0))  # the server answers with nothing pending

    assert sync.applied_grant_ids == [4]
    assert today_data(files)["granted_sec"] == 600
    assert remote_sync.load_applied_grant_ids(files["applied_grants"]) == []


def test_a_grant_saves_a_machine_whose_time_is_up(machine, files, sync):
    """Also the first tick after a boot, for a grant made while the machine was off."""
    write_server_files(files)
    write_day(files, spent=HOUR)
    sync.answer = SyncAnswer(pending_grants=[Grant(id=4, seconds=600)], settings_change=None)

    tick(at(8, 0))

    assert machine.shutdowns == []
    assert machine.notifications == ["+10 min ⏳"]
    data = today_data(files)
    assert data["granted_sec"] == 600
    assert data["time_spent_sec"] == HOUR + CHECK_INTERVAL_SECONDS


def test_a_grant_in_the_grace_period_calls_the_shutdown_off(machine, files, sync):
    write_server_files(files)
    write_day(files, spent=HOUR - CHECK_INTERVAL_SECONDS)

    tick(at(8, 0))
    sync.answer = SyncAnswer(pending_grants=[Grant(id=4, seconds=600)], settings_change=None)
    tick(at(8, 0) + A_CHECK_LATER)

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS, "called off"]
    assert machine.notifications == ["0 min ⏳", "+10 min ⏳"]
    assert remaining_shown(files) == 600


def test_a_negative_grant_from_the_server_orders_the_shutdown(machine, files, sync):
    write_server_files(files)
    write_day(files, spent=HOUR - 300)  # five minutes left
    sync.answer = SyncAnswer(pending_grants=[Grant(id=4, seconds=-600)], settings_change=None)

    tick(at(8, 0))

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    assert machine.notifications == ["-10 min ⏳", "0 min ⏳"]
    assert today_data(files)["granted_sec"] == -600
    assert remaining_shown(files) == 0


def test_a_lower_limit_from_the_server_orders_the_shutdown(machine, files, sync):
    write_server_files(files)
    write_day(files, spent=HOUR // 2)
    sync.answer = SyncAnswer(
        pending_grants=[],
        settings_change=SettingsChange(id=7, settings={"DAILY_LIMIT_SECONDS": HOUR // 4}),
    )

    tick(at(8, 0))

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    assert settings_in_force(files["settings"])["DAILY_LIMIT_SECONDS"] == HOUR // 4
    assert remaining_shown(files) == 0


def test_a_later_night_from_the_server_counts_in_the_same_tick(machine, files, sync):
    """Shut down for the night, the hours extended on the server while the
    machine was off: the first tick with the child at the screen must not
    shut it down once more."""
    write_server_files(files)
    write_day(files, spent=HOUR // 2)
    sync.answer = SyncAnswer(
        pending_grants=[],
        settings_change=SettingsChange(id=8, settings={"ALLOWED_HOURS": ["6:00", "23:00"]}),
    )

    tick(at(NIGHT_HOUR, 30))

    assert machine.shutdowns == []
    assert machine.notifications == []
    assert settings_in_force(files["settings"])["ALLOWED_HOURS"] == ["6:00", "23:00"]


def test_an_earlier_night_from_the_server_counts_in_the_same_tick(machine, files, sync):
    write_server_files(files)
    write_day(files, spent=HOUR // 2)
    sync.answer = SyncAnswer(
        pending_grants=[],
        settings_change=SettingsChange(id=8, settings={"ALLOWED_HOURS": ["6:00", "18:00"]}),
    )

    tick(at(18, 30))

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    assert machine.notifications == ["Night time ⏾"]
    assert settings_in_force(files["settings"])["ALLOWED_HOURS"] == ["6:00", "18:00"]


def test_a_later_night_from_the_server_in_the_grace_period_calls_the_shutdown_off(machine, files, sync):
    write_server_files(files)
    write_day(files, spent=HOUR // 2)

    tick(at(NIGHT_HOUR, 30))
    sync.answer = SyncAnswer(
        pending_grants=[],
        settings_change=SettingsChange(id=8, settings={"ALLOWED_HOURS": ["6:00", "23:00"]}),
    )
    tick(at(NIGHT_HOUR, 30) + A_CHECK_LATER)

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS, "called off"]
    assert machine.notifications == ["Night time ⏾"]
    assert remaining_shown(files) == HOUR // 2


def test_the_server_hears_of_a_shutdown_while_it_counts_down(machine, files, sync):
    """From the next tick's sync: the tick that orders the shutdown has synced
    already, before it knew."""
    write_server_files(files)
    write_day(files, spent=HOUR - CHECK_INTERVAL_SECONDS)

    tick(at(8, 0))
    tick(at(8, 0) + A_CHECK_LATER)

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    assert sync.status.remaining_sec == 0
    assert sync.status.event_log == ["time up, attempt 1 2026-09-14 08:00:00"]


def test_the_server_hears_back_a_negative_grant_that_caused_the_shutdown(machine, files, sync):
    write_server_files(files)
    write_day(files, spent=HOUR - 300)  # five minutes left
    sync.answer = SyncAnswer(pending_grants=[Grant(id=4, seconds=-600)], settings_change=None)

    tick(at(8, 0))
    tick(at(8, 0) + A_CHECK_LATER)

    assert machine.shutdowns == [SHUTDOWN_DELAY_SECONDS]
    assert sync.applied_grant_ids == [4]


# --- from the third attempt on, the countdown is only for the server -------
# Offline it runs in full, as the shrinking grace periods far above show.

LAST_DELAY_SECONDS = SHUTDOWN_DELAYS_SECONDS[-1]


def test_a_third_attempt_gets_ten_seconds_once_the_server_has_answered(machine, files, sync):
    write_server_files(files)
    write_day(files, spent=HOUR, attempts=2)  # shut down twice, and switched on again

    tick(at(8, 0))

    assert machine.shutdowns == [GRACE_CHECK_SECONDS]
    assert machine.announced == [GRACE_CHECK_SECONDS]
    assert machine.notifications == ["0 min ⏳"]
    assert today_data(files)["event_log"] == [
        "time up, attempt 3 2026-09-14 08:00:00",
        "shutdown 2026-09-14 08:00:00",
    ]


def test_a_third_attempt_in_the_night_gets_ten_seconds_once_the_server_has_answered(machine, files, sync):
    write_server_files(files)
    write_day(files, attempts=2)

    tick(at(NIGHT_HOUR, 30))

    assert machine.shutdowns == [GRACE_CHECK_SECONDS]
    assert machine.notifications == ["Night time ⏾"]


def test_a_second_attempt_keeps_its_minute_whatever_the_server_says(machine, files, sync):
    write_server_files(files)
    write_day(files, spent=HOUR, attempts=1)

    tick(at(8, 0))
    tick(at(8, 0) + A_CHECK_LATER)

    assert machine.shutdowns == [SHUTDOWN_DELAYS_SECONDS[1]]


def test_a_third_attempt_waits_for_a_server_it_cannot_reach(machine, files, sync):
    """As after a boot, with the network not up yet."""
    write_server_files(files)
    write_day(files, spent=HOUR, attempts=2)
    sync.error = OSError("no network")

    tick(at(8, 0))
    tick(at(8, 0) + A_CHECK_LATER)

    assert machine.shutdowns == [LAST_DELAY_SECONDS]
    assert machine.announced == [LAST_DELAY_SECONDS]


def test_a_third_attempt_is_cut_short_when_the_server_is_reached_and_brings_nothing(machine, files, sync):
    write_server_files(files)
    write_day(files, spent=HOUR, attempts=2)
    sync.error = OSError("no network")

    tick(at(8, 0))
    sync.error = None  # it comes up meanwhile
    tick(at(8, 0) + A_CHECK_LATER)
    tick(at(8, 0) + 2 * A_CHECK_LATER)  # and the ten seconds are not started again

    assert machine.shutdowns == [LAST_DELAY_SECONDS, GRACE_CHECK_SECONDS]  # the long countdown is replaced
    assert machine.deadline == at(8, 0) + 2 * A_CHECK_LATER


def test_a_grant_that_reaches_a_third_attempt_late_calls_the_shutdown_off(machine, files, sync):
    write_server_files(files)
    write_day(files, spent=HOUR, attempts=2)
    sync.error = OSError("no network")

    tick(at(8, 0))
    sync.error = None
    sync.answer = SyncAnswer(pending_grants=[Grant(id=4, seconds=600)], settings_change=None)
    tick(at(8, 0) + A_CHECK_LATER)

    assert machine.shutdowns == [LAST_DELAY_SECONDS, "called off"]
    assert machine.notifications == ["0 min ⏳", "+10 min ⏳"]
    assert remaining_shown(files) == 600 - CHECK_INTERVAL_SECONDS  # the first tick charged its own interval
