"""A parent whose setup is stuck finds where to write, on the pages of the setup."""
import app


def test_the_pages_of_the_setup_say_where_to_write(anna_logged_in, monkeypatch):
    monkeypatch.setitem(app.templates.env.globals, "contact_link", "mailto:me@example.com")
    anna_logged_in.post("/children", data={"name": "Tom"})
    for page in ("/manual", "/install", "/login", "/register",
                 "/settings?child_id=1", "/codes"):
        answer = anna_logged_in.get(page)
        assert answer.status_code == 200
        assert "mailto:me@example.com" in answer.text, page
    # for strangers, and the two pages of every day; the manual behind them has it
    for page in ("/intro", "/cs", "/how", "/why", "/", "/parent"):
        assert "mailto:" not in anna_logged_in.get(page).text, page
