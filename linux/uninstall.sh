#!/usr/bin/env bash
# Takes enoughy off the machine: the service, the code, and every child's
# settings and usage history.
#
#     sudo /opt/enoughy/uninstall.sh
set -euo pipefail

[ "$(id -u)" = 0 ] || { echo "Run it as root: sudo $0" >&2; exit 1; }
read -rp "Remove enoughy with all its data? [y/N] " answer
[ "$answer" = y ] || [ "$answer" = Y ] || exit 0

systemctl disable --now --quiet enoughy.service 2> /dev/null || true
# a countdown the monitor left behind would still power the machine off
systemctl stop enoughy-shutdown.timer enoughy-shutdown.service 2> /dev/null || true
rm -f /etc/systemd/system/enoughy.service /usr/share/applications/enoughy-extra-time.desktop /usr/local/bin/enoughy-code \
    /etc/xdg/autostart/enoughy-widget.desktop
systemctl daemon-reload
rm -rf /opt/enoughy /var/lib/enoughy
echo "Enoughy is removed."
