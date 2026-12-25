#!/bin/sh
# Installs AoA for the current user. No root, no pip, no downloads.
set -eu

here=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
prefix=${PREFIX:-$HOME/.local}
app=$prefix/lib/aoa
python=$(command -v python3) || { echo "install: python3 3.10 or later is needed" >&2; exit 1; }
"$python" -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "install: python3 3.10 or later is needed" >&2; exit 1; }
[ "$(uname -s)" = Linux ] || { echo "install: this script is for Linux; use install.ps1 on Windows" >&2; exit 1; }

if [ -x "$prefix/bin/aoa" ] && "$prefix/bin/aoa" status >/dev/null 2>&1; then
    "$prefix/bin/aoa" quit
fi

mkdir -p "$app" "$prefix/bin" "$prefix/share/applications"
rm -rf "$app/aoa.new"
cp -R "$here/src/aoa" "$app/aoa.new"
rm -rf "$app/aoa"
mv "$app/aoa.new" "$app/aoa"

cat > "$prefix/bin/aoa" <<EOF
#!/bin/sh
exec "$python" "$app/aoa" "\$@"
EOF
chmod 755 "$prefix/bin/aoa"

cat > "$prefix/share/applications/aoa.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=AoA
Comment=Timed keep-awake sessions
Exec="$prefix/bin/aoa" panel
Icon=$app/aoa/assets/aoa-awake.svg
Categories=Utility;
Terminal=false
EOF

echo "Installed $("$prefix/bin/aoa" --version) to $app"
case ":$PATH:" in
    *":$prefix/bin:"*) echo "Next: aoa doctor" ;;
    *) echo "Next: add $prefix/bin to your PATH, then run aoa doctor" ;;
esac
