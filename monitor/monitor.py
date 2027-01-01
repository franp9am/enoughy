import datetime
import hashlib
import hmac
import json
import os
import time
import traceback
from pathlib import Path
from typing import Optional

import os_tooling
import remote_sync
from config import (
    CHECK_INTERVAL_SECONDS,
    CRASH_LOG_FILE,
    DATA_DIR,
    GRACE_CHECK_SECONDS,
    MAX_CRASH_LOG_BYTES,
    MAX_REDEEM_FILE_BYTES,
    MAX_WRONG_CODES_PER_DAY,
    NIGHT_WARNING_SECONDS,
    SHARED_DIR,
    SHUTDOWN_DELAYS_SECONDS,
    SIGNATURE_CHARS,
    UNSENT_EVENTS_KEPT,
)
from settings import WEEKDAY_NAMES, minutes, save_settings, settings_in_force


def load_secret(secret_file: Path) -> bytes:
    """The key redeem codes are signed with; empty when missing or malformed,
    and with an empty key no code is accepted."""
    try:
        return bytes.fromhex(secret_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return b""


TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"  # shared by every stamp written and read


def get_datafile(now, data_dir: Path) -> Path:
    return data_dir / (now.date().isoformat() + ".json")


def find_previous_datafile(today: datetime.date, data_dir: Path) -> Optional[Path]:
    """Find the most recent data file for a date before today, if any."""
    prev_dates = []
    for p in data_dir.glob("*.json"):
        try:
            d = datetime.date.fromisoformat(p.stem)
        except ValueError:
            continue
        if d < today:
            prev_dates.append(d)
    if not prev_dates:
        return None
    return data_dir / (max(prev_dates).isoformat() + ".json")


def compute_carryover_sec(today: datetime.date, settings, data_dir: Path) -> int:
    """Leftover time from the last day with data, plus its own full limit for
    every calendar day in between that has no data file (machine was off),
    capped at MAX_CARRYOVER_SECONDS unless that is None; a cap of 0 is no
    carryover at all."""
    prev_file = find_previous_datafile(today, data_dir)
    if prev_file is None:
        return 0
    prev_date = datetime.date.fromisoformat(prev_file.stem)
    prev_data = load_data(prev_file)
    leftover = max(0, remaining_seconds(prev_data, settings, prev_date))
    missing_days = (today - prev_date).days - 1  # fully skipped days, no file
    carryover = leftover + sum(
        daily_limit_seconds(prev_date + datetime.timedelta(days=offset), settings)
        for offset in range(1, missing_days + 1)
    )
    cap = settings["MAX_CARRYOVER_SECONDS"]
    return carryover if cap is None else min(carryover, cap)


def allowed_hours(date: datetime.date, settings):
    """The day's own `[day starts, night starts]` when its weekday has one, else
    the general one; None is no night."""
    weekday = WEEKDAY_NAMES[date.weekday()]
    return settings["ALLOWED_HOURS_OVERRIDES"].get(weekday, settings["ALLOWED_HOURS"])


def is_night_time(now, settings, no_night_date=None):
    """`no_night_date` is the day a "no night" code was pasted for, if one was."""
    window = allowed_hours(now.date(), settings)
    if window is None or now.date() == no_night_date:
        return False
    day_starts, night_starts = window
    # ["6:00", "20:30"]: 20:29 is still day, 20:30 is night
    return not minutes(day_starts) <= now.hour * 60 + now.minute < minutes(night_starts)


def load_data(datafile):
    # A file that parses but is missing keys (or isn't a dict at all) must not
    # crash the loop, so defaults fill in whatever is absent.
    data = {
        "time_spent_sec": 0,
        "last_tick": None,
        "carryover_sec": 0,
        "granted_sec": 0,
        "no_night": False,
        "redeemed_codes": [],
        "wrong_codes": 0,  # codes with a wrong signature today; here and not in memory, which a restart empties
        "shutdown_attempts": 0,  # shutdowns ordered since the last ordinary tick, grant, code or settings change
        "event_log": [],
    }
    try:
        with open(datafile, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            data.update(loaded)
    except Exception:
        pass
    return data


def save_data(data, datafile):
    os_tooling.write_atomically(datafile, json.dumps(data, indent=2))


def log_event(data, text, datafile):
    """Into the day's log, and into the outbox beside it, which the next
    answered sync empties: the server's journal gets every entry, whenever
    the server is reached."""
    data["event_log"].append(text)
    send_with_next_sync(text, datafile.parent)


def send_with_next_sync(text, data_dir):
    unsent_events_file = data_dir / "events_unsent.json"
    unsent = remote_sync.load_unsent_events(unsent_events_file) + [text]
    remote_sync.save_unsent_events(unsent[-UNSENT_EVENTS_KEPT:], unsent_events_file)


def redeem_code(data, datafile, now, child: str, secret: bytes):
    """Applies the code waiting in the child's redeem file, if there is one:
    a no-night code lifts today's night, an extra-time code adds its seconds.
    A code is judged once: it leaves the file whatever the verdict, since one
    left behind would be tried again under every later date, each a 1 in
    16**SIGNATURE_CHARS lottery; and the day's list of redeemed codes makes
    a valid one work once, saved with what the code did, in one write.
    After MAX_WRONG_CODES_PER_DAY codes with a wrong signature none is read
    until the next day, a right one neither: reading it would be one more guess."""
    if data["wrong_codes"] >= MAX_WRONG_CODES_PER_DAY:
        return
    redeem_file = SHARED_DIR / child / "extra_time.txt"
    redeem = read_redeem_file(redeem_file, secret, now.date())
    if redeem["redeem_code"] is not None:  # there was a code, and it was judged
        try:
            redeem_file.write_text("", encoding="utf-8")
        except OSError:
            pass
    now_str = now.strftime(TIMESTAMP_FORMAT)
    if redeem["status"] == "invalid signature":
        data["wrong_codes"] += 1
        if data["wrong_codes"] == MAX_WRONG_CODES_PER_DAY:  # for the server's journal: somebody is guessing
            log_event(data, f"warning: {MAX_WRONG_CODES_PER_DAY} wrong codes, no code is read until tomorrow {now_str}", datafile)
            os_tooling.notify("Wrong codes ❌\nLocked today 🔒", child)
        save_data(data, datafile)
    if redeem["status"] != "valid" or redeem["redeem_code"] in data["redeemed_codes"]:
        return
    data["redeemed_codes"].append(redeem["redeem_code"])
    data["shutdown_attempts"] = 0
    if redeem["nonight"]:
        data["no_night"] = True
        log_event(data, f"no night code {now_str}", datafile)
        os_tooling.notify("No night ⏾ ❌", child)
    else:
        extra_time = redeem["extra_time_sec"]
        data["granted_sec"] += extra_time
        log_event(data, f"redeem code {extra_time} {now_str}", datafile)
        os_tooling.notify(extra_time_message(extra_time), child)
    save_data(data, datafile)


def extra_time_message(seconds: int) -> str:
    """The popup for a grant, in the minutes the parent chose: "+60 min ⏳".
    The hourglass, like the moon, needs no language; a grant can be negative."""
    return f"{round(seconds / 60):+d} min ⏳"


def daily_limit_seconds(date: datetime.date, settings) -> int:
    """The day's own limit when its weekday has one, else the general one."""
    weekday = WEEKDAY_NAMES[date.weekday()]
    return settings["DAILY_LIMIT_OVERRIDES"].get(weekday, settings["DAILY_LIMIT_SECONDS"])


def remaining_seconds(data, settings, date: datetime.date):
    """`date` is the day `data` belongs to; the limit may differ per weekday."""
    return (
        daily_limit_seconds(date, settings)
        + data["carryover_sec"]
        + data["granted_sec"]
        - data["time_spent_sec"]
    )


def write_remaining_time_file(remaining, target: Path):
    """Publish remaining seconds, or the word "night", to a child-readable
    file for the widget to display."""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        text = remaining if isinstance(remaining, str) else str(max(0, remaining))
        os_tooling.write_atomically(target, text)
    except Exception:
        pass  # not critical


def log_unexpected_error(child=None):
    """Append the current traceback to the crash log, and to the child's
    outbox so the server's journal has it too; never raise itself."""
    try:
        now_str = datetime.datetime.now().strftime(TIMESTAMP_FORMAT)
        # a tick that fails every time must not fill the disk: one full log is kept
        if CRASH_LOG_FILE.exists() and CRASH_LOG_FILE.stat().st_size > MAX_CRASH_LOG_BYTES:
            CRASH_LOG_FILE.replace(CRASH_LOG_FILE.with_name("crash.log.old"))
        with open(CRASH_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"--- {now_str} ---\n{traceback.format_exc()}\n")
        if child:
            send_with_next_sync(f"error: crash {now_str}\n{traceback.format_exc()}", DATA_DIR / child)
    except Exception:
        pass


def load_children(data_dir: Path) -> list:
    """The children's accounts: every directory the setup made under data;
    there is no default."""
    children = sorted(p.name for p in data_dir.iterdir() if p.is_dir()) if data_dir.is_dir() else []
    if not children:
        raise ValueError(f"No child directory in {data_dir}; run the setup to make one")
    return children


def verify(msg: bytes, sig_hex: str, secret: bytes) -> bool:
    expected = hmac.new(secret, msg, hashlib.sha256).hexdigest()[:SIGNATURE_CHARS]
    return expected == sig_hex


def read_redeem_file(redeem_file: Path, secret: bytes, today: datetime.date):
    """Checks the code in the redeem file: `<minutes>:<signature>` is extra
    time and `nn:<signature>` no night, both for today. The signature is of
    `<date>:<minutes>` or `<date>:nn` with today's date, which the child
    never types, so a code is good on its day only. The result carries the
    code whenever the file held one, judged either way."""
    if not len(secret):  # if secret is not loaded, program should not break
        return {
            "status": "cannot load secret",
            "redeem_code": None,
            "extra_time_sec": 0,
            "nonight": False,
        }

    if not redeem_file.is_file():
        try:
            redeem_file.parent.mkdir(parents=True, exist_ok=True)
            redeem_file.touch()
        except Exception:
            pass
        return {
            "status": "no_file",
            "redeem_code": None,
            "extra_time_sec": 0,
            "nonight": False,
        }
    try:
        # prevent an attack with loading large files; in the try since the
        # child can delete the file at any moment, and that must not skip the tick
        if os.path.getsize(redeem_file) > MAX_REDEEM_FILE_BYTES:
            return {
                "status": "file too large",
                "redeem_code": None,
                "extra_time_sec": 0,
                "nonight": False,
            }
        with open(redeem_file) as f:
            redeem_content = f.read().strip()
    except Exception:
        return {
            "status": "cannot read file",
            "redeem_code": None,
            "extra_time_sec": 0,
            "nonight": False,
        }

    if not redeem_content:
        return {
            "status": "empty file",
            "redeem_code": None,
            "extra_time_sec": 0,
            "nonight": False,
        }
    if not isinstance(redeem_content, str):
        return {
            "status": "cannot read file",
            "redeem_code": None,
            "extra_time_sec": 0,
            "nonight": False,
        }

    parts = redeem_content.split(":")
    if len(parts) != 2:
        return {
            "status": "invalid format",
            "redeem_code": redeem_content,
            "extra_time_sec": 0,
            "nonight": False,
        }

    what, req_sig = parts
    nonight = what == "nn"
    req_minutes = 0
    if not nonight:
        try:
            req_minutes = int(what)
        except Exception:
            return {
                "status": "invalid format",
                "redeem_code": redeem_content,
                "extra_time_sec": 0,
                "nonight": False,
            }

    # Normalized, so variants like "060", "+60" or " 60" (all accepted by
    # int()) sign as, and count in the day's list as, the same code.
    what = "nn" if nonight else str(req_minutes)
    if not verify(f"{today.isoformat()}:{what}".encode(), req_sig, secret):
        return {
            "status": "invalid signature",
            "redeem_code": redeem_content,
            "extra_time_sec": 0,
            "nonight": False,
        }

    return {
        "status": "valid",
        "redeem_code": f"{what}:{req_sig}",
        "extra_time_sec": req_minutes * 60,
        "nonight": nonight,
    }


def sync_with_server(data, datafile, now, settings, child: str) -> tuple:
    """Report today's totals to the parent's server, apply the grants it sends
    back and adopt any settings it sends with them. A server that is down, slow
    or unreachable simply leaves the local numbers and settings untouched.

    Returns the settings to carry on with, which are the ones passed in unless
    the server changed them, and whether the server answered: never in offline
    mode, where there is none."""
    data_dir = DATA_DIR / child
    server_url = remote_sync.load_server_url(data_dir / "server_url.txt")
    token = remote_sync.load_child_token(data_dir / "child_token.txt")
    if not server_url or not token:
        return settings, False
    applied_grants_file = data_dir / "applied_grants.json"
    outcome_file = data_dir / "settings_change_outcome.json"  # of the last change delivered
    unsent_events_file = data_dir / "events_unsent.json"

    now_str = now.strftime(TIMESTAMP_FORMAT)
    status = remote_sync.DailyStatus(
        date=now.date().isoformat(),
        time_spent_sec=data["time_spent_sec"],
        carryover_sec=data["carryover_sec"],
        granted_sec=data["granted_sec"],
        remaining_sec=remaining_seconds(data, settings, now.date()),
        last_tick=data["last_tick"],
        utc_offset_minutes=now.astimezone().utcoffset() // datetime.timedelta(minutes=1),
        settings=settings,
        settings_change_outcome=remote_sync.load_settings_change_outcome(outcome_file),
        event_log=remote_sync.load_unsent_events(unsent_events_file),
        child_is_admin=os_tooling.is_administrator(child),
    )
    applied_grant_ids = remote_sync.load_applied_grant_ids(applied_grants_file)
    try:
        answer = remote_sync.send_status(status, applied_grant_ids, server_url, token)
    except Exception:
        return settings, False  # offline is the normal case, not a crash
    # The server has them. What the updater put into the outbox meanwhile stays
    # for the next sync, as does what the answer below logs.
    if status.event_log:
        unsent = remote_sync.load_unsent_events(unsent_events_file)
        remote_sync.save_unsent_events(unsent[len(status.event_log):], unsent_events_file)

    # The server keeps sending a grant until it hears the id back, so applying
    # first and recording afterwards can repeat a grant, never lose one.
    for grant in answer.pending_grants:
        data["granted_sec"] += grant.seconds
        data["shutdown_attempts"] = 0
        log_event(data, f"server grant {grant.seconds} sec id {grant.id} {now_str}", datafile)
        os_tooling.notify(extra_time_message(grant.seconds), child)
    change = answer.settings_change
    if change is not None:
        in_force = save_settings(change.settings, data_dir / "settings.json")
        taken = all(in_force.get(name) == value for name, value in change.settings.items())
        # flagged in the server's journal: the page let through what the monitor does not take
        verdict = "taken" if taken else "refused"
        flag = "" if taken else "warning: "
        if taken:
            data["shutdown_attempts"] = 0
        log_event(data, f"{flag}server settings {verdict} {change.settings} {now_str}", datafile)
        remote_sync.save_settings_change_outcome(change.id, taken, outcome_file)
        settings = in_force
    if answer.make_admin:
        # a parent forgot the administrator password; flagged in the server's journal when it fails
        try:
            os_tooling.make_administrator(child)
            log_event(data, f"made an administrator {now_str}", datafile)
            # the new rights come with the next sign-in, and nothing else on the computer says so
            os_tooling.notify(f"{child} is an administrator. Sign out and sign in again.", child)
        except Exception as error:  # whatever it is, the tick goes on
            log_event(data, f"warning: not made an administrator: {error} {now_str}", datafile)
    if answer.pending_grants or change is not None or answer.make_admin:
        save_data(data, datafile)
    if answer.pending_grants or applied_grant_ids:
        remote_sync.save_applied_grant_ids(
            [grant.id for grant in answer.pending_grants], applied_grants_file
        )
    return settings, True


def ensure_datafile(datafile, now, settings):
    """Create today's datafile if it doesn't exist yet, with whatever carries
    over; otherwise just load what's already there."""
    if datafile.is_file():
        return load_data(datafile)
    data = load_data(datafile)  # defaults, since the file doesn't exist
    carryover = compute_carryover_sec(now.date(), settings, datafile.parent)
    if carryover > 0:
        data["carryover_sec"] = carryover
        now_str = now.strftime(TIMESTAMP_FORMAT)
        log_event(data, f"carryover {carryover} sec from previous day {now_str}", datafile)
    save_data(data, datafile)
    return data


def seconds_to_charge(data, now):
    """Real seconds since the last tick when that gap looks like an ordinary
    tick, otherwise the nominal interval. A tick is one sleep plus its own
    overhead, so anything longer means the machine slept, rebooted or skipped
    ticks -- and anything shorter means the clock moved backwards (DST); none
    of that is time the child spent at the screen."""
    try:
        previous = datetime.datetime.strptime(data["last_tick"], TIMESTAMP_FORMAT)
    except (KeyError, TypeError, ValueError):
        return CHECK_INTERVAL_SECONDS  # no previous tick today
    elapsed = int((now - previous).total_seconds())
    if CHECK_INTERVAL_SECONDS <= elapsed <= 2 * CHECK_INTERVAL_SECONDS:
        return elapsed
    return CHECK_INTERVAL_SECONDS


def enforce_shutdown(reason, data, datafile, now, child: str, deadline, server_answered: bool):
    """Called on every tick that finds the child at the screen with the time
    up or in the night. The first call starts the countdown, the later ones
    let it run. Returns `deadline`, the time the countdown ends.

    From the third attempt on, the countdown is only for a server slow to
    reach, as after a boot: once it has answered, a few seconds are left."""
    night = reason == "Night time"
    now_str = now.strftime(TIMESTAMP_FORMAT)
    grace = datetime.timedelta(seconds=GRACE_CHECK_SECONDS)
    last = len(SHUTDOWN_DELAYS_SECONDS) - 1  # the third attempt's place in the list
    # the widget tells the child which code would help: extra time, or no night
    write_remaining_time_file("night" if night else 0, SHARED_DIR / child / "remaining_time.txt")

    if deadline is None:  # the first call
        attempt_id = min(data["shutdown_attempts"], last)  # every later attempt gets the last delay
        hurry = server_answered and attempt_id == last
        delay = GRACE_CHECK_SECONDS if hurry else SHUTDOWN_DELAYS_SECONDS[attempt_id]
        os_tooling.notify_shutdown("Night time ⏾" if night else "0 min ⏳", delay, child)
        # counted when ordered, not when done: a child who restarts the machine
        # in the countdown, to get another one, is counted too
        data["shutdown_attempts"] += 1
        log_event(data, f"{reason}, attempt {data['shutdown_attempts']} {now_str}", datafile)
        save_data(data, datafile)
        os_tooling.order_shutdown(delay)
        deadline = now + datetime.timedelta(seconds=delay)
    elif server_answered and data["shutdown_attempts"] > last and deadline > now + grace:
        # a third attempt whose server is reached at last: a few seconds replace the rest
        os_tooling.order_shutdown(GRACE_CHECK_SECONDS)
        deadline = now + grace
    elif now >= deadline + grace:
        # still up one check after the countdown's end: the child called it off
        # with `shutdown /a`, or the machine slept through it. The child is
        # logged off first, so nothing of theirs calls this one off too.
        os_tooling.log_off(child)
        try:
            os_tooling.order_shutdown(0)
        except OSError:
            pass  # windows, already shutting down, would not start the command

    if deadline - grace <= now < deadline:  # the last check before the countdown ends
        log_event(data, f"shutdown {now_str}", datafile)
        save_data(data, datafile)
    return deadline


def tick(now, child: str, secret: bytes, deadline):
    """One check of one child: charge the time since the last check, and
    enforce the shutdown if the time is up or it is night. `deadline` is when
    the pending shutdown comes, None without one; returns the new one."""
    # this function never calls datetime.now(), so `now` is the same for the whole
    # tick: a machine that sleeps in the middle of it finishes it in the past
    now_str = now.strftime(TIMESTAMP_FORMAT)
    data_dir, shared_dir = DATA_DIR / child, SHARED_DIR / child
    remaining_time_file = shared_dir / "remaining_time.txt"  # read by the widget
    datafile = get_datafile(now, data_dir)
    settings = settings_in_force(data_dir / "settings.json")
    data = ensure_datafile(datafile, now, settings)

    if not os_tooling.user_logged_in(child):
        # Nothing is being spent, but keep publishing: the widget treats a
        # file that stops being refreshed as "the monitor is gone".
        write_remaining_time_file(remaining_seconds(data, settings, now.date()), remaining_time_file)
        return deadline  # a locked screen calls nothing off, or locking it would buy time

    settings, server_answered = sync_with_server(data, datafile, now, settings, child)
    redeem_code(data, datafile, now, child, secret)
    no_night_date = now.date() if data["no_night"] else None  # tomorrow has its night again

    # After the sync: hours the parent extended on the server while the machine
    # was off must count now, not after one more shutdown and boot.
    if is_night_time(now, settings, no_night_date):
        return enforce_shutdown("Night time", data, datafile, now, child, deadline, server_answered)

    soon = now + datetime.timedelta(seconds=NIGHT_WARNING_SECONDS)
    warning = f"{NIGHT_WARNING_SECONDS // 60} minutes to night"
    warned = any(e.startswith(warning) for e in data["event_log"])
    if is_night_time(soon, settings, no_night_date) and not warned:
        # The child sees a moon, not a word, so the message needs no language
        os_tooling.notify(f"{NIGHT_WARNING_SECONDS // 60} min ⏾", child)
        log_event(data, f"{warning} {now_str}", datafile)  # once a day: the log remembers

    if deadline is None:  # nothing is charged while a shutdown is ordered: its countdown is free
        data["time_spent_sec"] += seconds_to_charge(data, now)
        data["last_tick"] = now_str
    remaining = remaining_seconds(data, settings, now.date())
    if remaining <= 0:
        save_data(data, datafile)
        return enforce_shutdown("time up", data, datafile, now, child, deadline, server_answered)

    # an ordinary tick: the next shutdown is a first one again, so a morning's
    # night shutdowns do not shorten the day's own
    data["shutdown_attempts"] = 0
    if deadline:
        os_tooling.abort_shutdown()
        log_event(data, f"shutdown called off {now_str}", datafile)
        data["last_tick"] = now_str  # the next tick charges the time since now, not the countdown
    save_data(data, datafile)
    write_remaining_time_file(remaining, remaining_time_file)
    return None


def call_off_stale_shutdown(deadline, now, children: list):
    """What no child's tick calls off: a shutdown ordered on a day that is
    over, which the machine slept through and the new day must not start
    with, and one for a machine where somebody who is no child sits now.
    Returns the deadline, None once called off."""
    if not deadline:
        return None
    if deadline.date() < now.date():
        why = "new day"
    else:
        other = os_tooling.someone_else_at_screen(children)
        if not other:
            return deadline
        why = f"{other} at screen"
    os_tooling.abort_shutdown()  # windows resumes its countdown too
    for child in children:  # the countdown was the machine's, so every child's journal hears of it
        send_with_next_sync(f"shutdown called off, {why} {now.strftime(TIMESTAMP_FORMAT)}", DATA_DIR / child)
    return None


def main():
    """One loop for the machine, each child in turn. The installer sets up one
    child today, but nothing here assumes there is only one."""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)  # here and not at import: the path is the machine's own
        children = load_children(DATA_DIR)
    except Exception:
        log_unexpected_error()  # a failure this early leaves no other trace
        raise
    secrets = {child: load_secret(DATA_DIR / child / "secret.txt") for child in children}

    deadline = None  # when the shutdown ordered for the machine comes; None while none is ordered
    while True:
        # A transient failure (locked file, redeem file vanishing mid-check,
        # odd data on disk) must not kill the monitor: log it, skip this tick
        # and try again, instead of leaving the machine unrestricted.
        try:
            deadline = call_off_stale_shutdown(deadline, datetime.datetime.now(), children)
        except Exception:
            log_unexpected_error()
        for child in children:
            try:
                deadline = tick(datetime.datetime.now(), child, secrets[child], deadline)
            except Exception:
                log_unexpected_error(child)
        # while a shutdown counts down, a code or a grant must not wait for an ordinary tick
        time.sleep(GRACE_CHECK_SECONDS if deadline else CHECK_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
