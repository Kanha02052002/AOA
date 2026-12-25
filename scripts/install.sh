#!/bin/sh
# Installs AoA with everything it needs, and opens it. The app itself goes into
# your home folder without root. Only missing system packages (Python, the
# window and the tray icon) and a home folder that cannot be written need sudo.
# Run it from a checkout, or on its own:
#   curl -fsSL https://raw.githubusercontent.com/Kanha02052002/AOA/main/scripts/install.sh | sh
# Options: --no-packages (install no system packages), --no-launch (do not open AoA)
set -eu

archive=https://github.com/Kanha02052002/AOA/archive/refs/heads/main.tar.gz
packages=yes launch=yes
for option; do
    case $option in
        --no-packages) packages=no ;;
        --no-launch) launch=no ;;
        *) echo "install: unknown option $option" >&2; exit 2 ;;
    esac
done
fail() { echo "install: $1" >&2; exit 1; }
[ "$(uname -s)" = Linux ] || fail "this script is for Linux; on Windows use install.cmd"

if [ "$(id -u)" = 0 ]; then
    prefix=${PREFIX:-/usr/local}  # As root, for every user of the computer.
else
    prefix=${PREFIX:-$HOME/.local}
fi

as_root() {
    if [ "$(id -u)" = 0 ]; then "$@"
    elif command -v sudo >/dev/null; then sudo "$@"
    elif command -v pkexec >/dev/null; then pkexec "$@"
    else return 1
    fi
}

has_python() { python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; }
has_window() { python3 -c 'import tkinter' 2>/dev/null; }
has_tray() {
    python3 - 2>/dev/null <<'EOF'
import gi
gi.require_version("Gtk", "3.0")
try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
except ValueError:
    gi.require_version("AppIndicator3", "0.1")
EOF
}
has_all() { has_python && has_window && has_tray; }

get_packages() {
    if command -v apt-get >/dev/null; then
        set -- apt-get install -y python3 python3-tk python3-gi gir1.2-ayatanaappindicator3-0.1
    elif command -v dnf >/dev/null; then
        set -- dnf install -y python3 python3-tkinter python3-gobject libayatana-appindicator-gtk3
    elif command -v pacman >/dev/null; then
        set -- pacman -S --needed --noconfirm python tk python-gobject libayatana-appindicator
    elif command -v zypper >/dev/null; then
        set -- zypper --non-interactive install python3 python3-tk python3-gobject typelib-1_0-AyatanaAppIndicator3-0_1
    else
        echo "Install Python 3, its Tk, PyGObject and Ayatana AppIndicator with your package manager."
        return
    fi
    echo "Some system packages are missing. Installing them as root: $*"
    as_root "$@" </dev/null && return
    # A new system may have no package lists yet.
    if [ "$1" = apt-get ] && as_root apt-get update </dev/null && as_root "$@" </dev/null; then return; fi
    echo "They could not be installed. You can do it later with: sudo $*"
}

if [ $packages = yes ] && ! has_all; then get_packages; fi
has_python || fail "Python 3.10 or later is needed"
python=$(command -v python3)

work=$(mktemp -d)
trap 'rm -rf "${work:?}"' EXIT
root=
case $0 in
    *install.sh) root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd) ;;
esac
if [ -z "$root" ] || [ ! -f "$root/src/aoa/__main__.py" ]; then
    echo "Downloading AoA..."
    if command -v curl >/dev/null; then
        curl -fsSL "$archive" -o "$work/aoa.tar.gz" || fail "the download failed"
    else
        wget -qO "$work/aoa.tar.gz" "$archive" || fail "the download failed"
    fi
    mkdir "$work/source"
    tar -xzf "$work/aoa.tar.gz" -C "$work/source" --strip-components=1
    root=$work/source
    [ -f "$root/src/aoa/__main__.py" ] || fail "the download does not contain AoA"
fi

for old in "$prefix/bin/aoa" /usr/local/bin/aoa; do
    [ -x "$old" ] || continue
    state=$("$old" status --json 2>/dev/null) || true
    case $state in
        *'"running": true'*) fail "an AoA session is running; end it, then run this again" ;;
        *'"app": true'*) "$old" quit >/dev/null || fail "the running AoA would not quit" ;;
    esac
done

# Build the whole tree first, so putting it in place is one copy.
build() {
    stage=$work/stage app=$prefix/lib/aoa
    rm -rf "${work:?}/stage"
    mkdir -p "$stage/lib/aoa" "$stage/bin" "$stage/share/applications"
    cp -R "$root/src/aoa" "$stage/lib/aoa/aoa"
    cp "$root/scripts/uninstall.sh" "$stage/lib/aoa/uninstall.sh"
    printf '#!/bin/sh\nexec "%s" "%s" "$@"\n' "$python" "$app/aoa" > "$stage/bin/aoa"
    cat > "$stage/share/applications/aoa.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=AoA
Comment=Keep this computer awake for a set time
Exec="$prefix/bin/aoa" panel
Icon=$app/aoa/assets/aoa-awake.svg
Categories=Utility;
Terminal=false
EOF
    find "$stage" -name __pycache__ -prune -exec rm -rf {} +
    chmod -R u=rwX,go=rX "$stage"
    chmod 755 "$stage/bin/aoa" "$stage/lib/aoa/uninstall.sh"
}
put='mkdir -p "$2" && rm -rf "$2/lib/aoa" && cp -R "$1/." "$2/"'
build
if ! sh -c "$put" put "$stage" "$prefix" 2>"$work/error"; then
    cat "$work/error" >&2
    [ "$(id -u)" != 0 ] || fail "$prefix cannot be written"
    prefix=/usr/local
    echo "Trying as root, to $prefix..."
    build
    as_root sh -c "$put" put "$stage" "$prefix" || fail "AoA could not be installed as root either"
fi

version=$("$prefix/bin/aoa" --version) || fail "AoA was copied to $prefix but does not run"
echo "Installed $version to $prefix"
echo "To remove it: $prefix/lib/aoa/uninstall.sh"
if ! has_window; then
    echo "Without Tk there is no window. Use the command: $prefix/bin/aoa start 2h"
else
    echo "Open AoA from your applications menu at any time."
    if [ $launch = yes ] && [ "$(id -u)" != 0 ] && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
        setsid "$prefix/bin/aoa" panel >/dev/null 2>&1 </dev/null &
    fi
fi
case ":$PATH:" in
    *":$prefix/bin:"*) ;;
    *) echo "To use the aoa command, add $prefix/bin to your PATH." ;;
esac
