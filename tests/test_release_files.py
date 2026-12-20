"""A release folder is made in three places, by the setup of Windows, by the
one of Linux and by release.ps1's zip, which the updater unpacks; all must put
the same files into it, since one zip serves both systems."""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_the_setup_and_the_zip_put_the_same_files_into_a_release_folder():
    setup = re.findall(r'^Source: "[^"]*\\([^"\\]+)"; +DestDir: "\{#ReleaseDir\}"', (REPO / "installer" / "installer.iss").read_text(), re.M)
    staging = re.search(r'^Copy-Item (.*\n.*) "\$stage\\files"$', (REPO / "release.ps1").read_text(), re.M).group(1)
    zipped = re.findall(r'\\([^"\\]+)"', staging) + ["VERSION"]  # $VersionFile, the one named by a variable
    assert sorted(setup) == sorted(zipped)
    linux = re.search(r'^install -m 644 \\\n((?: .*\\\n)+) +"\$RELEASE_DIR"$', (REPO / "linux" / "install.sh").read_text(), re.M).group(1)
    assert sorted(re.findall(r'/([^"/]+)"', linux)) == sorted(zipped)
    assert "update.py" in zipped and "os_linux.py" in zipped  # what a Linux machine cannot take a release without
    assert "monitor.py" in zipped and "enter_code.py" in zipped  # the patterns found something
    ours = {file.name: file for folder in ("monitor", "widget") for file in (REPO / folder).glob("*.py")}
    for name in set(zipped) & set(ours):
        imported = re.findall(r"^ *(?:from|import) (\w+)", ours[name].read_text(encoding="utf-8"), re.M)
        assert {f"{module}.py" for module in imported} & set(ours) <= set(zipped), f"{name} imports a file no release brings"
