#!/usr/bin/env bash
set -euo pipefail
src="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
app_dir="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-ai-quota/app"
bin_dir="$HOME/.local/bin"
desktop_dir="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
autostart_dir="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
if [[ $# -gt 1 || ( $# -eq 1 && "$1" != --autostart ) ]]; then
    echo 'Usage: ./install.sh [--autostart]' >&2; exit 2
fi
if ! /usr/bin/python3 -c 'import PyQt6.QtWidgets, PyQt6.QtNetwork' 2>/dev/null; then
    echo 'Installing Ubuntu package python3-pyqt6 (sudo required only for this step).'
    sudo apt-get update
    sudo apt-get install python3-pyqt6
fi
if ! /usr/bin/python3 -c 'import gi; gi.require_version("Gtk", "3.0"); gi.require_version("AyatanaAppIndicator3", "0.1"); from gi.repository import Gtk, AyatanaAppIndicator3' 2>/dev/null; then
    echo 'Installing optional native panel text support…'
    if ! sudo apt-get install -y python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 libnotify-bin; then
        echo 'Warning: native text indicator dependencies unavailable; using the Qt tray icon instead.'
    fi
fi
mkdir -p "$app_dir" "$bin_dir" "$desktop_dir"
for name in quota_core.py quota_monitor.py panel_indicator.py panel_visual.py codex_quota.py icon.svg; do
    if [[ "$src/$name" != "$app_dir/$name" ]]; then install -m 644 "$src/$name" "$app_dir/$name"; fi
done
mkdir -p "$app_dir/icons"
install -m 644 "$src/gnome-extension/icons/"*.svg "$app_dir/icons/"
# Generate a shell launcher and desktop entries with safely quoted paths.
/usr/bin/python3 - "$app_dir" "$bin_dir" "$desktop_dir" "$autostart_dir" "${1:-}" <<'PY'
import sys, shlex
from pathlib import Path
app, bindir, desktop, auto, opt = sys.argv[1:]
launcher = Path(bindir) / 'gnome-ai-quota'
launcher.write_text('#!/bin/sh\nexec /usr/bin/python3 '+shlex.quote(str(Path(app)/'quota_monitor.py'))+' "$@"\n')
launcher.chmod(0o755)
def desktop_arg(s):
    # Desktop Exec quoting, including freedesktop field code escaping.
    s=s.replace('\\','\\\\\\\\').replace('"','\\\\"').replace('`','\\\\`').replace('$','\\\\$').replace('%','%%')
    return '"'+s+'"'
entry = '[Desktop Entry]\nType=Application\nName=GNOME AI Quota\nComment=Monitor official Antigravity CLI quota\nExec='+desktop_arg(str(launcher))+'\nIcon='+str(Path(app)/'icon.svg')+'\nTerminal=false\nCategories=Utility;Development;\nStartupNotify=false\n'
(Path(desktop)/'gnome-ai-quota.desktop').write_text(entry)
if opt=='--autostart':
    Path(auto).mkdir(parents=True, exist_ok=True)
    (Path(auto)/'gnome-ai-quota.desktop').write_text(entry.replace('\nExec='+desktop_arg(str(launcher))+'\n','\nExec='+desktop_arg(str(launcher))+' --tray\n')+'X-GNOME-Autostart-enabled=true\nX-GNOME-Autostart-Delay=10\n')
PY
printf '\nInstalled. Open GNOME AI Quota in your applications menu, or run:\n  %s/gnome-ai-quota\n' "$bin_dir"
if ! command -v agy >/dev/null && [[ ! -x "$HOME/.local/bin/agy" ]]; then
    echo 'Warning: agy was not found. Install/sign in to the official Antigravity CLI first.'
fi
if [[ "${1:-}" == --autostart ]]; then echo 'Autostart enabled for your user.'; fi

# Install a user-local GNOME Shell companion (no root required).
if command -v gnome-shell >/dev/null && command -v gnome-extensions >/dev/null; then
    shell_major="$(gnome-shell --version 2>/dev/null | grep -oE '[0-9]+' | head -n1 || true)"
    case "$shell_major" in
      45|46|47|48|49|50)
        ext_dir="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/gnome-ai-quota@local"
        mkdir -p "$ext_dir"
        install -m 644 "$src/gnome-extension/metadata.json" "$src/gnome-extension/extension.js" "$ext_dir/"
        mkdir -p "$ext_dir/icons"
        install -m 644 "$src/gnome-extension/icons/"*.svg "$ext_dir/icons/"
        install -m 644 "$src/gnome-extension/THIRD_PARTY_NOTICES.txt" "$ext_dir/"
        if gnome-extensions enable gnome-ai-quota@local 2>/dev/null; then
            echo 'GNOME graphical quota panel enabled. A logout/login may be needed for updated code.'
        else
            # GNOME Shell on Wayland often does not discover a new extension until
            # the next session. Queue its UUID so it loads after login.
            /usr/bin/python3 - <<'PY'
import ast
import subprocess
schema = 'org.gnome.shell'
current = ast.literal_eval(subprocess.check_output(
    ['gsettings', 'get', schema, 'enabled-extensions'], text=True).strip())
if 'gnome-ai-quota@local' not in current:
    current.append('gnome-ai-quota@local')
    subprocess.run(['gsettings', 'set', schema, 'enabled-extensions', str(current)], check=True)
PY
            echo 'GNOME graphical panel queued. Log out and back in to load it.'
        fi ;;
      *) echo 'GNOME version outside the supported 45–50 range; retaining AppIndicator text mode.' ;;
    esac
fi

if command -v codex >/dev/null; then
    echo 'Codex quota integration enabled. Sign in to Codex with ChatGPT if needed.'
else
    echo 'Codex CLI not found on PATH. The monitor will show its status; set CODEX_BIN to the executable path if needed.'
fi
if command -v gsettings >/dev/null && [[ "$(gsettings get org.gnome.shell disable-user-extensions 2>/dev/null || true)" == true ]]; then
    echo 'Warning: GNOME user extensions are globally disabled. To enable them, run:'
    echo '  gsettings set org.gnome.shell disable-user-extensions false'
fi

echo 'For updated GNOME extension code, log out and back in after upgrading.'
