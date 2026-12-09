#!/bin/sh
# NEXUS on this computer (macOS or Linux), in one line:
#   curl -fsSL https://github.com/Twheeler1442/nexus/raw/main/install.sh | sh
# or, from a downloaded copy of the repository:  sh install.sh
#
# Installs into ~/.nexus-app (a private Python environment, nothing system-wide), adds the `nexus` command and an
# application launcher that opens NEXUS in its own window, then starts it. Your data lives in ~/.nexus, apart from
# the program. Uninstall: rm -rf ~/.nexus-app ~/.local/bin/nexus (and ~/.nexus to delete your data).
set -eu
REPO="https://github.com/Twheeler1442/nexus"
APP="${NEXUS_APP_DIR:-$HOME/.nexus-app}"

PY=""
for c in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "NEXUS needs Python 3.10 or newer: https://www.python.org/downloads/" >&2; exit 1; }

echo "Installing NEXUS with $("$PY" --version 2>&1) into $APP"
"$PY" -m venv "$APP"
"$APP/bin/python" -m pip install --quiet --upgrade pip
if [ -f pyproject.toml ] && grep -q '^name = "nexus"' pyproject.toml; then
  "$APP/bin/python" -m pip install --quiet "$(pwd)[keychain,metrics]"
else
  "$APP/bin/python" -m pip install --quiet "nexus[keychain,metrics] @ $REPO/archive/refs/heads/main.zip"
fi

mkdir -p "$HOME/.local/bin"
ln -sf "$APP/bin/nexus" "$HOME/.local/bin/nexus"
ICON="$("$APP/bin/python" -c 'import nexus, pathlib; print(pathlib.Path(nexus.__file__).parent / "web" / "icons" / "icon-512.png")')"

case "$(uname -s)" in
  Darwin)
    A="$HOME/Applications/NEXUS.app"
    mkdir -p "$A/Contents/MacOS" "$A/Contents/Resources"
    printf '#!/bin/sh\nexec "%s/bin/nexus" app\n' "$APP" > "$A/Contents/MacOS/NEXUS"
    chmod +x "$A/Contents/MacOS/NEXUS"
    sips -s format icns "$ICON" --out "$A/Contents/Resources/nexus.icns" >/dev/null 2>&1 || true
    cat > "$A/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>NEXUS</string>
  <key>CFBundleIdentifier</key><string>io.github.twheeler1442.nexus</string>
  <key>CFBundleExecutable</key><string>NEXUS</string>
  <key>CFBundleIconFile</key><string>nexus</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSUIElement</key><false/>
</dict></plist>
PLIST
    echo "Added NEXUS to ~/Applications." ;;
  *)
    D="$HOME/.local/share/applications"
    mkdir -p "$D"
    cat > "$D/nexus.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=NEXUS
Comment=Personal intelligence environment
Exec=$APP/bin/nexus app
Icon=$ICON
Terminal=false
Categories=Utility;Office;
DESK
    echo "Added NEXUS to your applications menu." ;;
esac

echo "Done. Run \`nexus app\` (or open NEXUS from your applications). Starting it now..."
nohup "$APP/bin/nexus" app >/dev/null 2>&1 &
