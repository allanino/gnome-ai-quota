# GNOME AI Quota

A local GNOME quota monitor for Antigravity CLI and ChatGPT signed-in Codex. It shows current allowance in a dashboard and, on GNOME Shell 45–50, a graphical panel. A tray indicator is used when the extension is unavailable. History is stored locally in SQLite for 90 days.

## Screenshots

The **GNOME panel** extension gives you an always-visible summary in the top bar with source labels, provider logos, and quota meters:

![GNOME panel showing source labels, provider logos, and quota meters](screenshots/gnome-panel.png)

The **desktop application** opens a full dashboard with detailed quota bars, reset countdowns, settings, and historical usage charts:

![Dashboard overview with provider logos and quota bars](screenshots/dashboard-overview.png)

![Dashboard history chart](screenshots/dashboard-history.png)

## Install

On Ubuntu, install the two quota sources you want to monitor: `agy` (Antigravity CLI) and/or `codex` (Codex CLI). Sign in to each with the relevant account. Then run from this repository:

```bash
chmod +x install.sh uninstall.sh
./install.sh --autostart
~/.local/bin/gnome-ai-quota
```

The installer installs missing Ubuntu PyQt6 packages with `sudo apt-get` and attempts to install optional AppIndicator support. `--autostart` adds a user autostart entry. Without it, launch the app from your applications menu or run `~/.local/bin/gnome-ai-quota`. A newly installed GNOME extension may require a logout and login before Shell discovers it. The installer queues it to be enabled on the next login. After logging back in, check it with:

```bash
gnome-extensions info gnome-ai-quota@local
```

If user extensions are globally disabled, run `gsettings set org.gnome.shell disable-user-extensions false`. A GNOME Shell restart may also be necessary after installation.

## Use

The dashboard groups quotas by source (Antigravity and Codex), with provider logos, meters, history strips, hybrid and text modes. The GNOME panel labels each source once before its model logos and meters. Set **Refresh every** to 15–3600 seconds; the default is 60 seconds. Use **Enabled** to stop querying a source, or **Show in panel** to hide its meters while keeping its dashboard data and history. These choices, the interval, and display mode are saved in `~/.local/share/gnome-ai-quota/panel-settings.json`. Use **Refresh now** for an immediate update. Desktop notifications are sent via `notify-send` (falling back to the tray icon) when a quota replenishment is confirmed. The monitor queries each source locally using its own CLI and stores history in `~/.local/share/gnome-ai-quota/history.sqlite3`.

Codex quota comes from the local `codex app-server` account rate limits. It requires ChatGPT sign-in to the Codex CLI; an API key alone does not expose ChatGPT allowance. The displayed windows are those returned by Codex, which may differ from ChatGPT's own Usage screen. Set `CODEX_BIN` to the absolute Codex executable path if the desktop session cannot find it.

## Logos and troubleshooting

The graphical GNOME extension bundles Gemini, Claude and OpenAI SVGs under `gnome-extension/icons/`. The text AppIndicator uses letters. The extension selects an icon using each provider group name and falls back to letters when no matching icon exists or an asset is missing. If logos are absent, verify the installed SVGs and inspect Shell logs:

```bash
ls ~/.local/share/gnome-shell/extensions/gnome-ai-quota@local/icons/
gnome-extensions info gnome-ai-quota@local
journalctl --user -b | grep 'GNOME AI Quota logo'
tail -n 40 ~/.local/share/gnome-ai-quota/monitor.log
```

The old `antigravity-quota-panel@local` extension may still be installed from an earlier version. Disable it to avoid duplicate indicators: `gnome-extensions disable antigravity-quota-panel@local`. Restart the GNOME session after updating extension code. The SVG sources and license are recorded in `gnome-extension/THIRD_PARTY_NOTICES.txt`.

## Uninstall and development

Quit with `gnome-ai-quota --quit`, then run `./uninstall.sh`. This removes installed application and extension files while preserving history. Run tests with `python3 -m unittest -v`.
