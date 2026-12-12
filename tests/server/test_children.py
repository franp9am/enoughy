"""A parent adds a child on the page and gets the setup code for the installer."""
import re
from datetime import datetime, timedelta, timezone

import db


def setup_code(page: str) -> str:
    return re.search(r"<code>(\d{6})</code>", page).group(1)


def test_adding_a_child_shows_its_setup_code_and_not_the_token(anna_logged_in):
    answer = anna_logged_in.post("/children", data={"name": "Tom"})
    assert answer.status_code == 200  # followed the redirect back to /parent
    assert "Tom" in answer.text and "good until" in answer.text
    tom = db.connect().execute("SELECT token, secret FROM children").fetchone()
    assert tom["token"] not in answer.text
    traded = anna_logged_in.post("/api/setup", json={"code": setup_code(answer.text)})
    assert traded.json() == {"token": tom["token"], "secret": tom["secret"]}


def test_a_code_that_has_served_gives_way_to_a_button_for_a_new_one(anna_logged_in):
    page = anna_logged_in.post("/children", data={"name": "Tom"}).text
    token = anna_logged_in.post("/api/setup", json={"code": setup_code(page)}).json()["token"]
    assert "<code>" in anna_logged_in.get("/parent").text  # still good, for another try
    report = {"date": "2026-10-12", "time_spent_sec": 600, "carryover_sec": 0, "granted_sec": 0,
              "remaining_sec": 3000, "last_tick": None, "applied_grant_ids": []}
    anna_logged_in.post("/api/sync", json=report, headers={"Authorization": f"Bearer {token}"})
    page = anna_logged_in.get("/parent").text
    assert "<code>" not in page and "Setup code</button>" in page
    page = anna_logged_in.post("/children/setup-code", data={"child_id": 1}).text
    assert "<code>" in page and "Setup code</button>" not in page


def test_a_code_for_another_family_s_child_is_refused(anna_logged_in, client):
    anna_logged_in.post("/children", data={"name": "Tom"})
    client.get("/logout")
    client.post("/register", data={"login": "bob", "password": "correct horse", "password_again": "correct horse"})
    assert client.post("/children/setup-code", data={"child_id": 1}).status_code == 404


def test_a_second_child_of_the_same_name_is_refused(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    answer = anna_logged_in.post("/children", data={"name": "Tom"})
    assert answer.status_code == 400


def test_a_nameless_child_is_refused(anna_logged_in):
    answer = anna_logged_in.post("/children", data={"name": "  "})
    assert answer.status_code == 400


def test_adding_a_child_needs_a_login(client):
    answer = client.post("/children", data={"name": "Tom"}, follow_redirects=False)
    assert answer.headers["location"] == "/login"


def test_until_the_first_sync_the_dashboard_says_what_to_do_next(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Ann"})
    anna_logged_in.post("/children", data={"name": "Tom"})
    tom = db.connect().execute("SELECT id, token FROM children WHERE name = 'Tom'").fetchone()
    dashboard = f"/?child_id={tom['id']}"
    assert "Waiting for Tom's computer" in anna_logged_in.get(dashboard).text
    assert "Grant extra time" not in anna_logged_in.get(dashboard).text

    report = {"date": "2026-10-12", "time_spent_sec": 600, "carryover_sec": 0, "granted_sec": 0,
              "remaining_sec": 3000, "last_tick": None, "applied_grant_ids": []}
    anna_logged_in.post("/api/sync", json=report, headers={"Authorization": f"Bearer {tom['token']}"})
    page = anna_logged_in.get(dashboard).text
    assert "Waiting for Tom's computer" not in page and "Grant extra time" in page
    assert "Waiting for Ann's computer" in anna_logged_in.get("/").text  # she has not synced


def test_the_setup_code_s_end_is_in_utc_for_the_browser_to_turn_local(anna_logged_in):
    page = anna_logged_in.post("/children", data={"name": "Tom"}).text
    end = re.search(r'<time datetime="([^"]+)">(\d\d:\d\d) UTC</time>', page)
    created = db.connect().execute("SELECT created_at FROM setup_codes").fetchone()["created_at"]
    assert datetime.fromisoformat(end[1]) - datetime.fromisoformat(created) == timedelta(hours=24)
    assert end[1].endswith("+00:00") and end[1][11:16] == end[2]


def test_the_notes_for_somebody_new_are_for_a_childs_first_week(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    token = db.connect().execute("SELECT token FROM children").fetchone()["token"]
    report = {"date": "2026-10-12", "time_spent_sec": 600, "carryover_sec": 0, "granted_sec": 0,
              "remaining_sec": 3000, "last_tick": None, "applied_grant_ids": [], "settings": {"DAILY_LIMIT_SECONDS": 3600}}
    monitor = {"Authorization": f"Bearer {token}"}
    anna_logged_in.post("/api/sync", json=report, headers=monitor)
    anna_logged_in.post("/grants", data={"child_id": 1, "minutes": 10})
    page = anna_logged_in.get("/").text
    assert 'data-tip="connected"' in page and 'data-tip="pending"' in page
    assert 'data-tip="settings"' in anna_logged_in.get("/settings?child_id=1").text

    # the same family a month on: a day that began eight days ago, and today's
    eight_days_ago = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat(timespec="seconds")
    with db.connect() as connection:
        connection.execute("UPDATE status SET updated_at = ?", (eight_days_ago,))
    anna_logged_in.post("/api/sync", json=report | {"date": "2026-10-13"}, headers=monitor)
    page = anna_logged_in.get("/").text
    assert 'data-tip="' not in page and "Waiting for the next sync" in page
    assert 'data-tip="' not in anna_logged_in.get("/settings?child_id=1").text


def test_a_dashboard_without_children_leads_to_the_parent_page(anna_logged_in):
    assert "No children yet" in anna_logged_in.get("/").text


def test_a_removed_child_is_gone_with_their_history_and_their_monitor_is_refused(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    token = db.connect().execute("SELECT token FROM children").fetchone()["token"]
    report = {"date": "2026-10-12", "time_spent_sec": 600, "carryover_sec": 0, "granted_sec": 0,
              "remaining_sec": 3000, "last_tick": None, "applied_grant_ids": []}
    monitor = {"Authorization": f"Bearer {token}"}
    assert anna_logged_in.post("/api/sync", json=report, headers=monitor).status_code == 200
    anna_logged_in.post("/grants", data={"child_id": 1, "minutes": 10})
    anna_logged_in.post("/children/api-token", data={"child_id": 1})
    page = anna_logged_in.post("/children/delete", data={"child_id": 1}).text
    assert "Tom" not in page
    connection = db.connect()
    for table in ("children", "status", "grants", "setup_codes", "api_tokens"):
        assert connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table
    assert anna_logged_in.post("/api/sync", json=report, headers=monitor).status_code == 401
    assert anna_logged_in.post("/children", data={"name": "Tom"}).status_code == 200  # the name is free again


def test_removing_another_family_s_child_is_refused(anna_logged_in, client):
    anna_logged_in.post("/children", data={"name": "Tom"})
    client.get("/logout")
    client.post("/register", data={"login": "bob", "password": "correct horse", "password_again": "correct horse"})
    assert client.post("/children/delete", data={"child_id": 1}).status_code == 404
    assert db.connect().execute("SELECT count(*) FROM children").fetchone()[0] == 1


def test_a_family_has_sixteen_children_at_most(anna_logged_in):
    for number in range(16):
        assert anna_logged_in.post("/children", data={"name": f"Tom {number}"}).status_code == 200
    answer = anna_logged_in.post("/children", data={"name": "Tom 16"})
    assert answer.status_code == 400
    assert "family can have 16 children max" in answer.text
    assert db.connect().execute("SELECT COUNT(*) FROM children").fetchone()[0] == 16


def test_a_childs_name_has_32_characters_at_most(anna_logged_in):
    answer = anna_logged_in.post("/children", data={"name": "T" * 33})
    assert answer.status_code == 400
    assert "name too long, at most 32 characters" in answer.text
    assert anna_logged_in.post("/children", data={"name": "T" * 32}).status_code == 200
