"""A parent is whoever knows a parent's password, and stays one by the cookie."""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import add_parent
import auth
import db


def test_right_password_names_the_parent(client):
    connection = db.connect()
    add_parent.add_parent(connection, "anna", password="correct horse")
    parent = auth.parent_from_credentials(connection, "anna", "correct horse")
    assert parent is not None
    assert parent.login == "anna"


def test_a_login_is_the_same_in_any_case(client):
    connection = db.connect()
    add_parent.add_parent(connection, "anna", password="correct horse")
    assert auth.parent_from_credentials(connection, "Anna", "correct horse").login == "anna"
    with pytest.raises(sqlite3.IntegrityError):
        add_parent.add_parent(connection, "ANNA", password="battery staple")


def test_of_two_old_logins_that_differ_by_case_each_still_logs_in(client):
    connection = db.connect()
    add_parent.add_parent(connection, "anna", password="correct horse")
    add_parent.add_parent(connection, "petr", password="battery staple")
    connection.execute("UPDATE parents SET login = 'Anna' WHERE login = 'petr'")
    assert auth.parent_from_credentials(connection, "anna", "correct horse").login == "anna"
    assert auth.parent_from_credentials(connection, "Anna", "battery staple").login == "Anna"


def test_a_space_after_the_login_does_not_matter(client):
    add_parent.add_parent(db.connect(), "anna", password="correct horse")
    assert client.post("/login", data={"login": "Anna ", "password": "correct horse"}).status_code == 200


def test_wrong_password_names_nobody(client):
    connection = db.connect()
    add_parent.add_parent(connection, "anna", password="correct horse")
    assert auth.parent_from_credentials(connection, "anna", "wrong") is None


def test_right_password_under_another_login_names_nobody(client):
    connection = db.connect()
    add_parent.add_parent(connection, "anna", password="correct horse")
    assert auth.parent_from_credentials(connection, "petr", "correct horse") is None


def test_parent_with_no_password_yet_cannot_log_in(client):
    connection = db.connect()
    add_parent.family_id(connection, "novak")
    connection.execute("INSERT INTO parents (login, family_id, password_hash) VALUES ('anna', 1, '')")
    connection.commit()
    assert auth.parent_from_credentials(connection, "anna", "") is None
    assert auth.parent_from_credentials(connection, "anna", "anything") is None


def test_short_password_is_refused(client):
    connection = db.connect()
    with pytest.raises(ValueError):
        add_parent.add_parent(connection, "anna", password="short")


def test_a_new_parent_gets_a_family_named_after_them(client):
    connection = db.connect()
    add_parent.add_parent(connection, "anna", password="correct horse")
    family = connection.execute(
        "SELECT families.name FROM parents JOIN families ON families.id = family_id"
        " WHERE login = 'anna'"
    ).fetchone()
    assert family["name"] == "anna"


@pytest.fixture
def anna(client):
    """Anna, with a password and a child whose machine has synced, not yet logged in."""
    connection = db.connect()
    add_parent.add_parent(connection, "anna", password="correct horse")
    connection.executescript("""
        INSERT INTO children (id, family_id, name, token) VALUES (1, 1, 'Tom', 'tom-token');
        INSERT INTO status (child_id, date, time_spent_sec, remaining_sec, updated_at)
            VALUES (1, '2026-10-11', 600, 3000, '2026-10-11T10:00:00+00:00');
    """)
    connection.close()


def test_without_login_the_front_page_is_about_enoughy(client, anna):
    # Shown at / itself, not redirected, so / is the address a search engine indexes.
    answer = client.get("/", follow_redirects=False)
    assert answer.status_code == 200
    assert 'href="https://testserver/register"' in answer.text
    assert '<link rel="canonical" href="https://enoughy.com/">' in answer.text
    assert "Tom" not in answer.text
    answer = client.get("/intro")  # the same page, for a parent who is logged in
    assert answer.status_code == 200
    assert '<link rel="canonical" href="https://enoughy.com/">' in answer.text


def test_without_login_the_old_address_shows_the_form(client, anna):
    answer = client.get("https://marwin.pfranek.cz/", follow_redirects=False)
    assert answer.status_code == 303
    assert answer.headers["location"] == "/login"


def test_the_three_pages_behind_the_front_page_are_public(client, anna):
    for path, heading in (("/how", "How it works"), ("/why", "Why this one"), ("/manual", "Manual")):
        answer = client.get(path)
        assert answer.status_code == 200
        assert heading in answer.text
        assert '<a class="back" href="https://testserver/">' in answer.text  # back to the front address


def test_without_login_a_parent_page_sends_to_the_form(client, anna):
    answer = client.get("/parent", follow_redirects=False)
    assert answer.status_code == 303
    assert answer.headers["location"] == "/login?next=%2Fparent"


def test_login_returns_to_the_page_asked_for(client, anna):
    sent_away = client.get("/parent", follow_redirects=False)
    assert sent_away.headers["location"] == "/login?next=%2Fparent"
    answer = client.post(
        "/login", data={"login": "anna", "password": "correct horse", "next": "/parent"},
        follow_redirects=False,
    )
    assert answer.headers["location"] == "/parent"


def test_login_never_sends_to_another_site(client, anna):
    answer = client.post(
        "/login", data={"login": "anna", "password": "correct horse", "next": "https://evil.example/"},
        follow_redirects=False,
    )
    assert answer.headers["location"] == "/"


def test_wrong_password_shows_the_form_again(client, anna):
    answer = client.post("/login", data={"login": "anna", "password": "wrong"})
    assert answer.status_code == 401
    assert "Wrong login or password" in answer.text
    assert "session" not in client.cookies


def test_login_shows_the_children(client, anna):
    answer = client.post("/login", data={"login": "anna", "password": "correct horse"})
    assert answer.status_code == 200  # the client followed the redirect to /
    assert "Tom" in answer.text
    assert "session" in client.cookies


def test_the_cookie_opens_the_page_on_later_visits(client, anna):
    client.post("/login", data={"login": "anna", "password": "correct horse"})
    answer = client.get("/")  # the client sends the cookie it was given
    assert answer.status_code == 200
    assert "Tom" in answer.text


def test_logout_ends_the_session(client, anna):
    client.post("/login", data={"login": "anna", "password": "correct horse"})
    assert client.get("/logout", follow_redirects=False).headers["location"] == "/"
    answer = client.get("/parent", follow_redirects=False)
    assert answer.headers["location"] == "/login?next=%2Fparent"


def test_made_up_cookie_is_no_login(client, anna):
    client.cookies.set("session", "a-value-the-server-never-issued")
    answer = client.get("/parent", follow_redirects=False)
    assert answer.headers["location"] == "/login?next=%2Fparent"


def test_a_parent_can_still_read_the_front_page_without_the_register_button(client, anna):
    client.post("/login", data={"login": "anna", "password": "correct horse"})
    answer = client.get("/intro")
    assert answer.status_code == 200
    assert 'href="https://testserver/register"' not in answer.text
    assert 'href="https://testserver/parent"' in answer.text  # the session pill


def test_a_login_is_a_line_in_the_journal_and_a_wrong_one_a_warning(client, anna, caplog):
    """Only the rare events are logged, never a sync; the journal stays readable by eye."""
    with caplog.at_level("INFO"):
        client.post("/login", data={"login": "anna", "password": "correct horse"})
        client.post("/login", data={"login": "anna", "password": "wrong"})
        synced = client.post("/api/sync", headers={"Authorization": "Bearer tom-token"}, json={
            "date": "2026-10-11", "time_spent_sec": 600, "carryover_sec": 0, "granted_sec": 0,
            "remaining_sec": 3000, "last_tick": "2026-10-11 10:00:00", "applied_grant_ids": [],
            "settings": None, "monitor_version": "1.2.1",
        })
    assert synced.status_code == 200
    lines = [(record.levelname, record.getMessage()) for record in caplog.records if record.name == "app"]
    assert lines == [("INFO", "parent 1 logged in"), ("WARNING", "failed login of parent 1")]


def test_the_login_as_typed_is_not_logged(client, anna, caplog):
    """Some people type the password into the login box."""
    client.post("/login", data={"login": "correct horse", "password": ""})
    assert "failed login, no such login" in caplog.text
    assert "correct horse" not in caplog.text


def test_a_session_ends_after_its_days_and_its_row_goes_with_the_next_login(client, anna):
    def made_days_ago(days):
        made = datetime.now(timezone.utc) - timedelta(days=days)
        with db.connect() as connection:
            connection.execute("UPDATE sessions SET created_at = ?", (made.isoformat(timespec="seconds"),))

    client.post("/login", data={"login": "anna", "password": "correct horse"})
    made_days_ago(auth.SESSION_DAYS - 1)
    assert client.get("/parent", follow_redirects=False).status_code == 200
    made_days_ago(auth.SESSION_DAYS + 1)
    assert client.get("/parent", follow_redirects=False).headers["location"].startswith("/login")
    client.post("/login", data={"login": "anna", "password": "correct horse"})
    assert db.connect().execute("SELECT count(*) FROM sessions").fetchone()[0] == 1


def test_a_password_longer_than_bcrypt_hashes_is_a_wrong_one(client):
    add_parent.add_parent(db.connect(), "anna", password="correct horse")
    answer = client.post("/login", data={"login": "anna", "password": "x" * 100})
    assert answer.status_code == 401
    assert "Wrong login or password" in answer.text
