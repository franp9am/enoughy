"""A parent who forgot the administrator password of the child's computer asks
the monitor to make the child an administrator again, on a page of its own."""
import pytest

import db

REPORT = {"date": "2026-10-12", "time_spent_sec": 600, "carryover_sec": 0, "granted_sec": 0,
          "remaining_sec": 3000, "last_tick": None, "applied_grant_ids": []}
PAGE = "/forgot-admin-password"
BUTTON = "Make Tom an administrator"
WARNING = "Tom is an administrator of the computer and can switch the limits off"  # on the parent's page
TOM = 1  # the only child in the database
PASSWORD = "correct horse"  # anna's, asked again by the button


@pytest.fixture
def report(anna_logged_in):
    """Tom's monitor reports, saying whether Tom is an administrator; None is a
    monitor that does not say. Gives back whether the answer tells it to make him one."""
    anna_logged_in.post("/children", data={"name": "Tom"})
    token = db.connect().execute("SELECT token FROM children").fetchone()["token"]

    def post(child_is_admin):
        said = {} if child_is_admin is None else {"child_is_admin": child_is_admin}
        answer = anna_logged_in.post("/api/sync", json={**REPORT, **said}, headers={"Authorization": f"Bearer {token}"})
        assert answer.status_code == 200, answer.text
        return answer.json()["make_admin"]

    return post


def asked():
    return db.connect().execute("SELECT make_admin FROM children").fetchone()["make_admin"]


def test_a_monitor_that_does_not_say_gets_no_button_and_no_warning(report, anna_logged_in):
    assert report(None) is False
    page = anna_logged_in.get(PAGE).text
    assert BUTTON not in page and "Not possible on Tom's computer yet" in page
    assert WARNING not in anna_logged_in.get("/parent").text


def test_the_button_is_for_a_child_who_is_a_standard_user(report, anna_logged_in):
    report(False)
    assert BUTTON in anna_logged_in.get(PAGE).text
    assert WARNING not in anna_logged_in.get("/parent").text


def test_the_monitor_is_told_once_and_the_child_reported_an_administrator_ends_it(report, anna_logged_in):
    report(False)
    pressed = anna_logged_in.post("/children/make-admin", data={"child_id": TOM, "password": PASSWORD})
    assert pressed.url.path == PAGE and "Waiting for Tom's computer" in pressed.text
    assert report(False) is True
    assert report(True) is False
    assert asked() is None
    page = anna_logged_in.get(PAGE).text
    assert "Tom is an administrator of the computer." in page
    assert BUTTON not in page
    assert WARNING in anna_logged_in.get("/parent").text
    assert "administrator" not in anna_logged_in.get("/").text  # the dashboard does not speak of it


def test_a_child_still_a_standard_user_after_it_was_sent_is_a_failure_the_page_tells(report, anna_logged_in):
    report(False)
    anna_logged_in.post("/children/make-admin", data={"child_id": TOM, "password": PASSWORD})
    assert report(False) is True
    assert report(False) is False  # not sent again
    assert asked() == "failed"
    page = anna_logged_in.get(PAGE).text
    assert "Tom's computer could not do it" in page and BUTTON in page
    anna_logged_in.post("/children/make-admin", data={"child_id": TOM, "password": PASSWORD})  # the parent tries again
    assert report(False) is True


@pytest.mark.parametrize("typed", [{"password": "wrong horse"}, {}])
def test_a_wrong_password_asks_nothing_of_the_monitor_and_logs_out(report, anna_logged_in, typed):
    report(False)
    answer = anna_logged_in.post("/children/make-admin", data={"child_id": TOM, **typed})
    assert answer.url.path == "/login" and "That was not your password, so you are logged out" in answer.text
    assert asked() is None
    # the session is over, so the second guess is not even weighed
    again = anna_logged_in.post("/children/make-admin", data={"child_id": TOM, "password": PASSWORD})
    assert again.url.path == "/login" and asked() is None
    assert report(False) is False
    next_path = dict(answer.url.params)["next"]
    back = anna_logged_in.post("/login", data={"login": "anna", "password": PASSWORD, "next": next_path})
    assert back.url.path == PAGE and BUTTON in back.text  # the login leads back to the button


def test_another_familys_child_cannot_be_asked_for(report, client):
    report(False)
    client.get("/logout")
    client.post("/register", data={"login": "eve", "password": "battery staple", "password_again": "battery staple"})
    assert client.post("/children/make-admin", data={"child_id": TOM, "password": PASSWORD}).status_code == 404
    assert asked() is None


def test_only_the_manual_links_to_it_and_a_stranger_is_asked_to_log_in(report, anna_logged_in):
    report(False)
    for other in ("/", "/parent"):
        assert PAGE not in anna_logged_in.get(other).text
    assert PAGE in anna_logged_in.get("/manual").text
    anna_logged_in.get("/logout")
    assert anna_logged_in.get(PAGE).url.path == "/login"
