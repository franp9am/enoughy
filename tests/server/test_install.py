"""enoughy.com/install is what a parent types on the child's computer."""
import app


def test_install_offers_the_newest_release_and_the_steps(client):
    answer = client.get("/install", headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    assert f'href="{app.INSTALLER_URL}"' in answer.text
    assert app.INSTALLER_URL.endswith("/releases/latest/download/enoughy-setup.exe")
    assert "Run anyway" in answer.text and "log in as the child" in answer.text
    assert "does not look like a Windows computer" not in answer.text


def test_install_shows_where_to_click_in_the_blue_box(client):
    assert 'src="/static/more-info.png"' in client.get("/install").text
    assert client.get("/static/more-info.png").headers["content-type"] == "image/png"


def test_install_on_a_phone_says_to_open_it_on_the_childs_pc(client):
    answer = client.get("/install", headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14)"})
    assert "does not look like a Windows computer" in answer.text
