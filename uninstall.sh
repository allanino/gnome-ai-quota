#!/usr/bin/env bash
set -euo pipefail
base="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-ai-quota"
rm -f -- "$HOME/.local/bin/gnome-ai-quota" "${XDG_DATA_HOME:-$HOME/.local/share}/applications/gnome-ai-quota.desktop" "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/gnome-ai-quota.desktop"
if command -v gnome-extensions >/dev/null; then gnome-extensions disable gnome-ai-quota@local 2>/dev/null || true; fi
rm -rf -- "${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/gnome-ai-quota@local"
rm -f -- "$base/panel-state.json" "$base/panel-heartbeat"
rm -rf -- "$base/app"
echo "Removed application files. History preserved at $base/history.sqlite3. Quit the running monitor before uninstalling."
