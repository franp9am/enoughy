"""The server talks to every monitor still installed, not just the one in this
repository. Each file in released_monitors/ is the request a released monitor
sends, captured by running that release's own remote_sync.py; a release that
changes the request adds a file. The oldest file is the oldest monitor still
installed anywhere: see DEVELOPING.md for when it goes.

Every test here runs once per file."""
import json
from pathlib import Path

import pytest

import db
from test_settings import form_answers  # the parent's settings form, as the page sends it

REQUEST_FILES = sorted(Path(__file__).with_name("released_monitors").glob("*.json"))
TOM = 1  # the only child in the database


@pytest.fixture(params=REQUEST_FILES, ids=lambda file: file.stem)
def saved_request(request) -> dict:
    """What one released monitor sends on a sync."""
    return json.loads(request.param.read_text(encoding="utf-8"))


@pytest.fixture
def sync(anna_logged_in, saved_request):
    """Tom's monitor syncs: the saved request, with what the test changes in it.
    Gives back the pending grants and the settings change, as the monitor reads them."""
    anna_logged_in.post("/children", data={"name": "Tom"})
    token = db.connect().execute("SELECT token FROM children").fetchone()["token"]

    def post(**changed):
        answer = anna_logged_in.post(
            "/api/sync", json={**saved_request, **changed}, headers={"Authorization": f"Bearer {token}"}
        )
        assert answer.status_code == 200, answer.text
        return read_like_the_monitor(answer.json())

    return post


def read_like_the_monitor(answer: dict):
    """The same lines as in send_status of 1.4.0 and 1.4.1, so a field the server
    renames or drops fails here as it would on the child's PC. A release that
    reads the answer another way needs its own copy."""
    grants = {int(grant["id"]): int(grant["seconds"]) for grant in answer["pending_grants"]}
    change = answer.get("settings_change")
    if isinstance(change, dict):
        return grants, (int(change["id"]), dict(change["settings"]))
    return grants, None


def test_the_report_is_stored_as_sent(sync, saved_request):
    sync()
    stored = db.connect().execute("SELECT * FROM status").fetchone()
    for name in ("date", "time_spent_sec", "carryover_sec", "granted_sec", "remaining_sec",
                 "last_tick", "monitor_version"):
        assert stored[name] == saved_request[name]
    assert json.loads(stored["reported_settings"]) == saved_request["settings"]


def test_a_grant_is_sent_until_the_monitor_has_applied_it(sync, anna_logged_in):
    anna_logged_in.post("/grants", data={"child_id": TOM, "minutes": 10})
    grants, _ = sync()
    assert grants == {1: 600}

    grants, _ = sync(applied_grant_ids=[1])
    assert grants == {}
    assert db.connect().execute("SELECT acked_at FROM grants").fetchone()["acked_at"] is not None


def test_a_settings_change_is_sent_until_the_monitor_has_taken_it(sync, anna_logged_in):
    sync()  # the settings form is built from the monitor's report
    anna_logged_in.post("/settings", data=form_answers(TOM, minutes="90"))
    _, change = sync()
    change_id, settings = change
    assert settings["DAILY_LIMIT_SECONDS"] == 90 * 60

    _, change = sync(settings_change_outcome={"id": change_id, "taken": True})
    assert change is None
    assert db.connect().execute("SELECT outcome FROM settings_changes").fetchone()["outcome"] == "taken"


@pytest.mark.parametrize("page", ["/", "/settings"])
def test_the_parents_pages_open_on_its_report(sync, anna_logged_in, page):
    sync()
    opened = anna_logged_in.get(page, params={"child_id": TOM})
    assert opened.status_code == 200 and "Tom" in opened.text
