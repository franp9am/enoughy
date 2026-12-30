"""A parent whose setup is stuck finds where to write: the pages of the setup lead to /contact, which has the address."""
import app


def test_the_pages_of_the_setup_lead_to_where_to_write(anna_logged_in, monkeypatch):
    monkeypatch.setitem(app.templates.env.globals, "contact_link", "mailto:me@example.com")
    anna_logged_in.post("/children", data={"name": "Tom"})
    for page in ("/manual", "/install", "/login", "/register",
                 "/settings?child_id=1", "/codes"):
        answer = anna_logged_in.get(page)
        assert answer.status_code == 200
        assert '/contact"' in answer.text, page
    assert "mailto:me@example.com" in anna_logged_in.get("/contact").text
    # the address itself is on that one page only
    for page in ("/manual", "/install", "/intro", "/cs", "/how", "/why", "/", "/parent"):
        assert "mailto:" not in anna_logged_in.get(page).text, page
