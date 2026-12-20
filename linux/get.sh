#!/usr/bin/env bash
# The setup for Linux without a clone: fetches the latest release's source from
# GitHub into a temporary folder and runs the install.sh in it.
#
#     sudo bash -c "$(curl -fsSL https://raw.githubusercontent.com/franp9am/enoughy/main/linux/get.sh)"
#
# A branch or a tag instead of the latest release: `- <name>` after the last quote.
# Not `curl ... | sudo bash`: sudo-rs 0.2.13, the sudo of Ubuntu 26.04, froze at
# the questions when its input was a pipe.
set -euo pipefail

REPO_URL=https://github.com/franp9am/enoughy

die() { echo "$*" >&2; exit 1; }

# In a function, called on the last line: a download cut off halfway runs nothing.
main() {
    [ "$(id -u)" = 0 ] || die 'Run it as root: sudo bash -c "$(curl ...)"'
    # The answers have to come from the terminal, even when the script itself comes in on stdin.
    { : < /dev/tty; } 2> /dev/null || die "The setup asks questions, so it needs a terminal; over ssh, use ssh -t."

    local ref=${1:-} latest
    if [ -z "$ref" ]; then
        # it redirects to .../releases/tag/v<version>
        latest=$(curl -fsSLI -o /dev/null -w '%{url_effective}' "$REPO_URL/releases/latest") || die "Could not reach $REPO_URL."
        ref=${latest##*/}
    fi

    folder=$(mktemp -d)
    trap 'rm -rf "$folder"' EXIT
    echo "Fetching enoughy $ref"
    curl -fsSL "$REPO_URL/archive/$ref.tar.gz" | tar -xz --no-same-owner --strip-components=1 -C "$folder" \
        || die "Could not fetch $ref from $REPO_URL."
    [ -f "$folder/linux/install.sh" ] || die "Enoughy $ref has no setup for Linux."
    bash "$folder/linux/install.sh" < /dev/tty
}

main "$@"
