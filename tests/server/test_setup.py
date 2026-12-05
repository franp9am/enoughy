"""The installer trades a setup code for the child's token and secret."""
from datetime import datetime, timedelta, timezone

import app
import db

REPORT = {"date": "2026-10-12", "time_spent_sec": 600, "carryover_sec": 0, "granted_sec": 0,
          "remaining_sec": 3000, "last_tick": None, "applied_grant_ids": []}


def code_made(code: str, age: timedelta = timedelta(0)) -> None:
    """The one code Tom has, in place of the one the page made with him."""
    created_at = (datetime.now(timezone.utc) - age).isoformat(timespec="seconds")
    with db.connect() as connection:
        connection.execute(
            "UPDATE setup_codes SET code = ?, created_at = ? WHERE child_id = 1",
            (code, created_at),
        )


def test_a_code_is_traded_for_the_token_and_the_secret_until_the_first_sync(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    code_made("123456")
    answer = anna_logged_in.post("/api/setup", json={"code": " 123456 "})
    assert answer.status_code == 200
    tom = db.connect().execute("SELECT token, secret FROM children").fetchone()
    assert answer.json() == {"token": tom["token"], "secret": tom["secret"]}
    # the parent went back in the installer, or cancelled it and started again
    assert anna_logged_in.post("/api/setup", json={"code": "123456"}).json() == answer.json()

    monitor = {"Authorization": f"Bearer {tom['token']}"}
    assert anna_logged_in.post("/api/sync", json=REPORT, headers=monitor).status_code == 200
    assert anna_logged_in.post("/api/setup", json={"code": "123456"}).status_code == 401


def test_a_code_for_a_reinstall_outlives_the_syncs_of_the_old_install(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    token = db.connect().execute("SELECT token FROM children").fetchone()["token"]
    monitor = {"Authorization": f"Bearer {token}"}
    anna_logged_in.post("/api/sync", json=REPORT, headers=monitor)
    anna_logged_in.post("/children/setup-code", data={"child_id": 1})
    code_made("123456")
    anna_logged_in.post("/api/sync", json=REPORT, headers=monitor)
    assert anna_logged_in.post("/api/setup", json={"code": "123456"}).status_code == 200


def test_a_child_without_a_secret_gets_one_with_the_trade(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    with db.connect() as connection:
        connection.execute("UPDATE children SET secret = NULL")
    code_made("123456")
    answer = anna_logged_in.post("/api/setup", json={"code": "123456"})
    secret = db.connect().execute("SELECT secret FROM children").fetchone()["secret"]
    assert len(secret) == 32 and answer.json()["secret"] == secret


def test_a_code_older_than_its_lifetime_is_unknown(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    code_made("123456", age=app.SETUP_CODE_LIFETIME + timedelta(seconds=1))
    assert anna_logged_in.post("/api/setup", json={"code": "123456"}).status_code == 401


def test_a_code_from_this_morning_works_in_the_evening(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    code_made("123456", age=timedelta(hours=23))
    assert anna_logged_in.post("/api/setup", json={"code": "123456"}).status_code == 200


def test_past_the_days_wrong_codes_setup_pauses_for_the_right_one_too(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    code_made("123456")
    for guess in range(app.SETUP_FAILURES_PER_DAY):
        assert anna_logged_in.post("/api/setup", json={"code": f"{guess:06}"}).status_code == 401
    assert anna_logged_in.post("/api/setup", json={"code": "123456"}).status_code == 503


def test_wrong_codes_a_day_old_no_longer_count(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    code_made("123456")
    yesterday = datetime.now(timezone.utc) - timedelta(days=1, seconds=1)
    app.failed_setups_at.extend([yesterday] * app.SETUP_FAILURES_PER_DAY)
    assert anna_logged_in.post("/api/setup", json={"code": "123456"}).status_code == 200

