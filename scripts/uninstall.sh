#!/bin/sh
# Removes AoA. Stops first if a session's changes cannot be undone. Run it
# without sudo; it asks for root only if AoA was installed with it.
# --purge also removes settings, history and logs.
set -eu

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
case $here in
    */lib/aoa) prefix=${PREFIX:-${here%/lib/aoa}} ;;  # The installed copy.
    *) prefix=${PREFIX:-$HOME/.local} ;;
esac
if [ -n "${SUDO_USER:-}" ]; then
    echo "uninstall: run this without sudo, so that it can end your own session first" >&2
    exit 1
fi
aoa=$prefix/bin/aoa
if [ -x "$aoa" ]; then
    "$aoa" recover >/dev/null 2>&1 || "$aoa" end >/dev/null 2>&1 || {
        echo "uninstall: something is not undone yet, so nothing was removed. Run: aoa status" >&2
        exit 1
    }
    "$aoa" quit
    "$aoa" autostart off >/dev/null
fi
remove='rm -rf "$1/lib/aoa" && rm -f "$1/bin/aoa" "$1/share/applications/aoa.desktop"'
if ! sh -c "$remove" remove "${prefix:?}" 2>/dev/null; then
    echo "Removing the files needs root..."
    if command -v sudo >/dev/null; then sudo sh -c "$remove" remove "$prefix"; else pkexec sh -c "$remove" remove "$prefix"; fi
fi
if [ "${1:-}" = --purge ]; then
    rm -rf "${XDG_STATE_HOME:-$HOME/.local/state}/aoa" "${XDG_CONFIG_HOME:-$HOME/.config}/aoa"
fi
echo "AoA is removed"
