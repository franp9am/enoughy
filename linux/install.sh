#!/usr/bin/env bash
# The setup for Linux. get.sh fetches the latest release and runs this; from a
# clone of the repo it is
#
#     sudo ./linux/install.sh
#
# It asks which account is the child's, for the setup code of dashboard mode or
# none for offline mode, and for the daily limit and the night. Run it again to
# change the answers, to add a second child, or to bring the machine newer code;
# it keeps the children and their data.
#
# The code goes to /opt/enoughy, which everyone reads and root alone writes,
# the data to /var/lib/enoughy. It needs systemd, and the desktop's
# notifications to tell the child anything. The two packages it needs it
# fetches on Fedora, on Arch and on Ubuntu or Debian, and names elsewhere.
set -euo pipefail

CODE_DIR=/opt/enoughy
STATE_DIR=/var/lib/enoughy
UNIT=/etc/systemd/system/enoughy.service
DESKTOP_ENTRY=/usr/share/applications/enoughy-extra-time.desktop
CODE_COMMAND=/usr/local/bin/enoughy-code
WIDGET_AUTOSTART=/etc/xdg/autostart/enoughy-widget.desktop
DEFAULT_SERVER=https://enoughy.com
PYTHON=/usr/bin/python3
export PYTHONDONTWRITEBYTECODE=1   # no __pycache__ made under the umask of the data

die() { echo "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "Run it as root: sudo $0"
[ -d /run/systemd/system ] || die "This setup needs a system that runs systemd."
[ -x "$PYTHON" ] || die "No $PYTHON here; install Python 3 first."
REPO=$(cd "$(dirname "$0")/.." && pwd)
VERSION=$(tr -d '[:space:]' < "$REPO/monitor/VERSION")
RELEASE_DIR=$CODE_DIR/v$VERSION

# --- the child ---

# wheel on Fedora and Arch, sudo on Ubuntu and Debian
admin_groups() { id -nG "$1" | tr ' ' '\n' | grep -xE 'wheel|sudo'; }
is_admin() { admin_groups "$1" > /dev/null; }

# The accounts of people, with the administrators marked. One that is no
# administrator, alone, is surely the child.
listed=() standard=()
while IFS=: read -r name _ uid _ _ _ shell; do
    [ "$uid" -ge 1000 ] && [ "$uid" -lt 60000 ] || continue
    case "$shell" in */nologin | */false) continue ;; esac
    if is_admin "$name"; then
        listed+=("$name (admin)")
    else
        listed+=("$name")
        standard+=("$name")
    fi
done < <(getent passwd)
options=$(IFS=,; echo "${listed[*]}")
[ -z "$options" ] || echo "The accounts here: ${options//,/, }"
if [ ${#standard[@]} = 1 ]; then
    read -rp "The child's account on this computer [${standard[0]}]: " CHILD
    CHILD=${CHILD:-${standard[0]}}
else
    read -rp "The child's account on this computer: " CHILD
fi
id "$CHILD" > /dev/null 2>&1 || die "There is no account named $CHILD. Make it first: sudo useradd -m $CHILD && sudo passwd $CHILD"
[ "$(id -u "$CHILD")" != 0 ] || die "root cannot be the child."
if is_admin "$CHILD"; then
    echo
    echo "WARNING: $CHILD is an administrator. The time is counted and the computer shuts down"
    echo "when it is up, but an administrator switches all of that off with one command, so"
    echo "this is no limit for a child. To make the account a standard one instead:"
    for group in $(admin_groups "$CHILD"); do echo "    sudo gpasswd -d $CHILD $group"; done
    read -rp "Go on with $CHILD as it is? [y/N] " answer
    [ "$answer" = y ] || [ "$answer" = Y ] || exit 1
fi
CHILD_DATA=$STATE_DIR/data/$CHILD
CHILD_SHARED=$STATE_DIR/shared/$CHILD

# --- what the monitor and the dialog need ---

# Two packages, by the names each package manager has for them.
if command -v dnf > /dev/null; then
    notify_package=libnotify; tk_package=python3-tkinter; install_packages=(dnf install -y)
elif command -v pacman > /dev/null; then
    notify_package=libnotify; tk_package=tk; install_packages=(pacman -S --needed --noconfirm)
elif command -v apt-get > /dev/null; then
    notify_package=libnotify-bin; tk_package=python3-tk; install_packages=(apt-get install -y)
else
    notify_package=libnotify; tk_package="Tk for Python"; install_packages=()
fi
missing=()
command -v notify-send > /dev/null || missing+=("$notify_package")
"$PYTHON" -c "import tkinter" 2> /dev/null || missing+=("$tk_package")
if [ ${#missing[@]} -gt 0 ]; then
    # a fresh Ubuntu has no package lists yet
    [ "${install_packages[0]:-}" != apt-get ] || apt-get update || true
    if [ ${#install_packages[@]} = 0 ] || ! "${install_packages[@]}" "${missing[@]}"; then
        echo "Please install yourself: ${missing[*]}. Without them the child gets no messages, or no" >&2
        echo "time left in the corner and no \"Extra time\" dialog; the limit itself works." >&2
    fi
fi

# --- the code ---

install -d -m 755 "$CODE_DIR" "$RELEASE_DIR"
# A release folder is all the files of these two, as in a release's zip: those of
# Windows too, which nothing here runs. The launcher, the starter and the
# uninstaller stay beside it, and no release replaces them.
find "$REPO/monitor" "$REPO/widget" -maxdepth 1 -type f -exec install -m 644 -t "$RELEASE_DIR" {} +
install -m 644 "$REPO/launcher/launcher.py" "$REPO/launcher/run_latest.py" "$CODE_DIR"
install -m 755 "$REPO/linux/uninstall.sh" "$CODE_DIR"
newest=$(ls -d "$CODE_DIR"/v* | sort -V | tail -n 1)
[ "$newest" = "$RELEASE_DIR" ] || echo "Note: an update has brought $(basename "$newest") already, and that is what runs, not this $VERSION." >&2

# --- the child's folders ---

# The data is root's alone: the child reading secret.txt could forge codes.
install -d -m 755 "$STATE_DIR" "$STATE_DIR/shared" "$CHILD_SHARED"
install -d -m 700 "$STATE_DIR/data" "$CHILD_DATA"
# The one thing the child writes. The folder around it stays root's, so the
# child can fill the file and cannot put a link in its place.
touch "$CHILD_SHARED/extra_time.txt"
chown "$CHILD" "$CHILD_SHARED/extra_time.txt"
chmod 600 "$CHILD_SHARED/extra_time.txt"

# --- dashboard mode or offline mode ---

umask 077   # from here on only files of the data folder are made
SERVER=$(cat "$CHILD_DATA/server_url.txt" 2> /dev/null || echo "$DEFAULT_SERVER")
# one question, which says what an empty answer keeps
if [ -f "$CHILD_DATA/child_token.txt" ]; then
    question="A new setup code from the parent's page (empty to keep reporting to $SERVER): "
elif [ -f "$CHILD_DATA/secret.txt" ]; then
    question="Setup code from the parent's page (empty to stay in offline mode): "
else
    question="Setup code from the parent's page (empty for offline mode): "
fi
read -rp "$question" SETUP_CODE
if [ -n "$SETUP_CODE" ]; then
    read -rp "The parent's server [$SERVER]: " answer
    SERVER=${answer:-$SERVER}
    # The token and the secret, a line each; never on a command line, which other users can read.
    credentials=$("$PYTHON" - "$SERVER" "$SETUP_CODE" << 'EOF'
import json
import sys
import urllib.error
import urllib.request

server, code = sys.argv[1].rstrip("/"), sys.argv[2]
request = urllib.request.Request(server + "/api/setup", data=json.dumps({"code": code}).encode(),
                                 headers={"Content-Type": "application/json"})
try:
    answer = json.load(urllib.request.urlopen(request, timeout=15))
    print(answer["token"])
    print(answer["secret"])
except urllib.error.HTTPError as error:
    if error.code == 401:
        sys.exit("The server does not know this code; it may be too old. Make a new one on the page.")
    sys.exit(f"{server} answered {error.code}.")
except Exception as error:
    sys.exit(f"Could not get the token and the secret from {server}: {error}")
EOF
    ) || die "Nothing was changed for $CHILD; run the setup again."
    sed -n 1p <<< "$credentials" > "$CHILD_DATA/child_token.txt"
    sed -n 2p <<< "$credentials" > "$CHILD_DATA/secret.txt"
elif [ ! -f "$CHILD_DATA/secret.txt" ]; then
    "$PYTHON" -c "import secrets; print(secrets.token_hex(16))" > "$CHILD_DATA/secret.txt"
fi
echo "$SERVER" > "$CHILD_DATA/server_url.txt"
# `auto` fetches releases once a day, `manual` stays as installed; the default is
# auto in dashboard mode and manual in offline mode. Edit the file to change it; a reinstall keeps it.
if [ ! -f "$STATE_DIR/UPDATE_MODE" ]; then
    if [ -f "$CHILD_DATA/child_token.txt" ]; then echo auto; else echo manual; fi > "$STATE_DIR/UPDATE_MODE"
fi

# --- the limit and the night ---

cd "$RELEASE_DIR"
shown=$(mktemp)
"$PYTHON" -c "import settings; settings.ensure_settings_file(settings.Path('$CHILD_DATA/settings.json'))"
"$PYTHON" settings.py show "$CHILD_DATA/settings.json" "$shown"
{ read -r minutes; read -r day_starts; read -r night_starts; } < "$shown"
read -rp "Minutes a day [$minutes]: " answer
minutes=${answer:-$minutes}
echo "The allowed hours, as in 6:00 and 21:00. A dash for both means no night."
read -rp "The day starts at [${day_starts:--}]: " answer
day_starts=${answer:-$day_starts}
read -rp "The night starts at [${night_starts:--}]: " answer
night_starts=${answer:-$night_starts}
[ "$day_starts" != - ] || day_starts=
[ "$night_starts" != - ] || night_starts=
"$PYTHON" settings.py set "$CHILD_DATA/settings.json" "$minutes" "$day_starts" "$night_starts" 2> /dev/null \
    || die "These are no minutes: $minutes"
# a value out of range is not taken, so say what is in force and not what was typed
"$PYTHON" settings.py show "$CHILD_DATA/settings.json" "$shown"
{ read -r minutes; read -r day_starts; read -r night_starts; } < "$shown"
rm -f "$shown"
hours="no night"
[ -z "$day_starts" ] || hours="from $day_starts until $night_starts"
echo "In force for $CHILD: $minutes minutes a day, $hours."

umask 022

# --- the service, the time left in the corner, and the way to type a code ---

cat > "$UNIT" << EOF
[Unit]
Description=Enoughy, the screen time limit
After=systemd-logind.service

[Service]
ExecStart=$PYTHON $CODE_DIR/launcher.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

cat > "$DESKTOP_ENTRY" << EOF
[Desktop Entry]
Type=Application
Name=Extra time
Comment=Type the code from your parent
Exec=$PYTHON $CODE_DIR/run_latest.py enter_code.py
Icon=preferences-system-time
Categories=Utility;
EOF

# The widget starts at everybody's login and stays only for a child: the
# folder is what tells, as it does for the dialog.
cat > "$CODE_DIR/widget.sh" << EOF
#!/bin/sh
file=$STATE_DIR/shared/\$(id -un)/remaining_time.txt
[ -d "\$(dirname "\$file")" ] || exit 0
exec $PYTHON $CODE_DIR/run_latest.py remaining_time_widget.py "\$file"
EOF
chmod 755 "$CODE_DIR/widget.sh"

cat > "$WIDGET_AUTOSTART" << EOF
[Desktop Entry]
Type=Application
Name=Enoughy time left
Exec=$CODE_DIR/widget.sh
NoDisplay=true
EOF

cat > "$CODE_COMMAND" << EOF
#!/bin/sh
# enoughy-code 60:ab12 -- hands the code to the monitor; without one, opens the dialog
exec $PYTHON $CODE_DIR/run_latest.py enter_code.py "\$@"
EOF
chmod 755 "$CODE_COMMAND"

systemctl daemon-reload
systemctl enable --quiet enoughy.service
systemctl restart enoughy.service

# --- Hyprland: one password after a locked screen, not two ---

# The login screen's password brings the child back to a session where Hyprland's
# own locker still stands and asks again. The login screen says "unlock" through
# logind, and hypridle passes that on once it has a command for it. The file is
# the child's, so it is read and changed as the child: root would follow a link
# planted there.
as_child() { runuser -u "$CHILD" -- "$@"; }
hypridle_conf=$(getent passwd "$CHILD" | cut -d: -f6)/.config/hypr/hypridle.conf
unlock_line="unlock_cmd = pkill -USR1 hyprlock"
if as_child test -f "$hypridle_conf" && ! as_child grep -qE '^\s*unlock_cmd\s*=' "$hypridle_conf"; then
    echo
    echo "$CHILD uses Hyprland. After a locked screen it would ask for the password twice, at the"
    echo "login screen and at Hyprland's own lock. One line in $hypridle_conf"
    echo "lets the first password open both:"
    echo "    $unlock_line"
    read -rp "Add it? [Y/n] " answer
    if [ "$answer" != n ] && [ "$answer" != N ] && as_child grep -qE '^\s*general\s*\{' "$hypridle_conf" \
        && as_child sed -i -E "0,/^\s*general\s*\{.*/s//&\n    $unlock_line/" "$hypridle_conf"; then
        echo "Added; it holds from the next login of $CHILD."
    else
        echo "Not added. It belongs between the braces of \"general\" in that file."
    fi
fi

echo
echo "Enoughy $VERSION counts the time of $CHILD from now on; no reboot is needed. The time left"
echo "shows in the corner of the screen from the next login of $CHILD."
if [ ! -f "$CHILD_DATA/child_token.txt" ]; then
    label=$CHILD
    [[ "$label" =~ ^[A-Za-z0-9_.-]+$ ]] || label=child
    echo "The page that makes the extra-time codes, to open and bookmark on the parent's phone:"
    echo "    $SERVER/extra-time-codes#$label=$(cat "$CHILD_DATA/secret.txt")"
fi
echo "A locked screen does not count as time: once $CHILD locks it, the login screen comes up within"
echo "a minute, and there the time stands still. That needs a login screen (GDM, SDDM or LightDM)"
echo "and a desktop that says when it is locked; elsewhere a locked screen counts, and $CHILD logs"
echo "out or puts the computer to sleep to pause the time."
echo "Time on any other account is not counted, so every other account needs a password"
echo "the child does not know."
echo "To remove enoughy: sudo $CODE_DIR/uninstall.sh"
