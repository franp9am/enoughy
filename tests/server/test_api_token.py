"""A program of the parent's adds extra time with a child's API token."""
import add_parent
import db

REPORT = {"date": "2026-10-12", "time_spent_sec": 600, "carryover_sec": 0, "granted_sec": 0,
          "remaining_sec": 3000, "last_tick": None, "applied_grant_ids": []}


def new_api_token(parent, login: str = "anna") -> dict:
    """The logged-in parent makes their token for the only child; the header a program sends with it."""
    parent.post("/children/api-token", data={"child_id": 1})
    token = db.connect().execute(
        "SELECT token FROM api_tokens JOIN parents ON parents.id = parent_id WHERE login = ?", (login,)
    ).fetchone()["token"]
    return {"Authorization": f"Bearer {token}"}


def monitor_of_the_only_child() -> dict:
    token = db.connect().execute("SELECT token FROM children").fetchone()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_extra_time_added_with_the_token_reaches_the_monitor_at_its_next_sync(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    program = new_api_token(anna_logged_in)
    answer = anna_logged_in.post("/api/extra-time", json={"minutes": 30}, headers=program)
    assert answer.status_code == 200
    sync = anna_logged_in.post("/api/sync", json=REPORT, headers=monitor_of_the_only_child())
    assert sync.json()["pending_grants"] == [{"id": 1, "seconds": 1800}]


def test_a_new_token_ends_the_parents_old_one_and_not_the_other_parents(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    assert db.connect().execute("SELECT count(*) FROM api_tokens").fetchone()[0] == 0  # none until made
    annas = new_api_token(anna_logged_in)
    add_parent.add_parent(db.connect(), "petr", "battery staple", family_name="anna")
    petr = anna_logged_in  # the same browser
    petr.get("/logout")
    petr.post("/login", data={"login": "petr", "password": "battery staple"})
    petrs_old = new_api_token(petr, "petr")
    petrs = new_api_token(petr, "petr")
    assert petr.post("/api/extra-time", json={"minutes": 5}, headers=petrs_old).status_code == 401
    assert petr.post("/api/extra-time", json={"minutes": 10}, headers=annas).status_code == 200
    assert petr.post("/api/extra-time", json={"minutes": 20}, headers=petrs).status_code == 200
    grants = db.connect().execute(
        "SELECT login, seconds FROM grants JOIN parents ON parents.id = granted_by ORDER BY grants.id"
    ).fetchall()
    assert [tuple(grant) for grant in grants] == [("anna", 600), ("petr", 1200)]


def test_the_page_shows_a_token_once_when_it_is_made_and_never_again(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    page = anna_logged_in.get("/parent").text
    assert ">API token</button>" in page and "New token" not in page
    page = anna_logged_in.post("/children/api-token", data={"child_id": 1}).text
    token = db.connect().execute("SELECT token FROM api_tokens").fetchone()["token"]
    assert f"<code>{token}</code>" in page and ">New token</button>" in page
    page = anna_logged_in.get("/parent").text
    assert token not in page and "you have an API token" in page and ">New token</button>" in page
    add_parent.add_parent(db.connect(), "petr", "battery staple", family_name="anna")
    petr = anna_logged_in  # the same browser
    petr.get("/logout")
    petr.post("/login", data={"login": "petr", "password": "battery staple"})
    assert ">API token</button>" in petr.get("/parent").text  # Anna's token is not his


def test_the_monitors_token_adds_no_time_and_the_api_token_does_not_sync(anna_logged_in):
    """The monitor's token is on the child's computer."""
    anna_logged_in.post("/children", data={"name": "Tom"})
    program = new_api_token(anna_logged_in)
    monitor = monitor_of_the_only_child()
    assert anna_logged_in.post("/api/extra-time", json={"minutes": 30}, headers=monitor).status_code == 401
    assert anna_logged_in.post("/api/sync", json=REPORT, headers=program).status_code == 401
    assert db.connect().execute("SELECT count(*) FROM grants").fetchone()[0] == 0


def test_no_token_and_no_minutes_are_refused(anna_logged_in):
    anna_logged_in.post("/children", data={"name": "Tom"})
    program = new_api_token(anna_logged_in)
    assert anna_logged_in.post("/api/extra-time", json={"minutes": 30}).status_code == 401
    assert anna_logged_in.post("/api/extra-time", json={}, headers=program).status_code == 422
    assert anna_logged_in.post("/api/extra-time", json={"minutes": 10**8}, headers=program).status_code == 422


def test_a_token_for_another_family_s_child_is_not_made(anna_logged_in, client):
    anna_logged_in.post("/children", data={"name": "Tom"})
    client.get("/logout")
    client.post("/register", data={"login": "bob", "password": "correct horse", "password_again": "correct horse"})
    assert client.post("/children/api-token", data={"child_id": 1}).status_code == 404
    assert db.connect().execute("SELECT count(*) FROM api_tokens").fetchone()[0] == 0
