"""enoughy.com/linux is where the command of the README is copied from."""
import html
from pathlib import Path

import app


def test_linux_shows_the_command_of_the_readme(client):
    answer = client.get("/linux")
    assert answer.status_code == 200
    assert app.LINUX_COMMAND in html.unescape(answer.text)
    assert "sudo /opt/enoughy/uninstall.sh" in answer.text
    readme = Path(__file__).parents[2] / "README.md"
    assert f"    {app.LINUX_COMMAND}\n" in readme.read_text(encoding="utf-8")
