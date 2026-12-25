#!/bin/sh
# Removes AoA. Stops first if a session's changes cannot be undone.
# --purge also removes settings and logs.
set -eu

prefix=${PREFIX:-$HOME/.local}
aoa=$prefix/bin/aoa
if [ -x "$aoa" ]; then
    "$aoa" recover >/dev/null 2>&1 || "$aoa" end >/dev/null 2>&1 || {
        echo "uninstall: something is not undone yet, so nothing was removed. Run: aoa status" >&2
        exit 1
    }
    "$aoa" quit
    "$aoa" autostart off >/dev/null
fi
rm -rf "$prefix/lib/aoa"
rm -f "$aoa" "$prefix/share/applications/aoa.desktop"
if [ "${1:-}" = --purge ]; then
    rm -rf "${XDG_STATE_HOME:-$HOME/.local/state}/aoa" "${XDG_CONFIG_HOME:-$HOME/.config}/aoa"
fi
echo "AoA is removed"
