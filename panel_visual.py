"""Pure data preparation for the GNOME panel. No GUI dependencies."""
import json
import os
from pathlib import Path

MODES = ('meters', 'sparklines', 'hybrid', 'text')
HOURS = (1, 3, 6, 24)
DEFAULT_REFRESH_SECONDS = 60


def read_refresh_seconds(folder):
    try:
        value = json.loads((folder / 'panel-settings.json').read_text()).get('refresh_seconds')
        return value if type(value) is int and 15 <= value <= 3600 else DEFAULT_REFRESH_SECONDS
    except (OSError, ValueError, AttributeError):
        return DEFAULT_REFRESH_SECONDS


PROVIDERS = ('antigravity', 'codex')


def read_provider_settings(folder):
    try:
        saved = json.loads((folder / 'panel-settings.json').read_text()).get('providers', {})
    except (OSError, ValueError, AttributeError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    return {source: {'enabled': (saved.get(source) if isinstance(saved.get(source), dict) else {}).get('enabled', True) is not False,
                     'show_in_panel': (saved.get(source) if isinstance(saved.get(source), dict) else {}).get('show_in_panel', True) is not False}
            for source in PROVIDERS}


def read_settings(folder):
    try:
        data = json.loads((folder / 'panel-settings.json').read_text())
        mode, hours = data.get('mode'), data.get('hours')
        return (mode if mode in MODES else 'meters', hours if hours in HOURS else 6)
    except (OSError, ValueError, AttributeError):
        return 'meters', 6


def atomic_json(path, data):
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    os.replace(temp, path)


def short_name(name):
    return 'O' if name.startswith('OpenAI Codex') else 'G' if 'gemini' in name.lower() else 'C' if 'claude' in name.lower() else name[:3]


def source_label(source):
    return {'antigravity': 'Antigravity', 'codex': 'Codex', 'claude-code': 'Claude Code'}.get(source, source)


def history_bins(points, now, hours=6, count=32):
    """Time-aligned bins, latest observation per bin; never interpolate gaps."""
    start = now - hours * 3600
    bins = [None] * count
    for ts, fraction, disabled in points:
        if start <= ts <= now:
            index = min(count-1, int((ts-start)*count/(now-start)))
            bins[index] = None if disabled or fraction is None else fraction
    return bins


def panel_groups(buckets, history, now, hours):
    groups = {}
    for b in buckets:
        if b.window not in ('weekly', '5h'):
            continue
        groups.setdefault((b.source, b.group), {})[b.window] = b
    result = []
    for (source, name), windows in groups.items():
        cells = []
        for window in ('weekly', '5h'):
            b = windows.get(window)
            if b is None:
                cells.append({'window': window, 'fraction': None, 'disabled': False, 'history': []})
                continue
            cells.append({'window': window, 'fraction': b.fraction, 'disabled': b.disabled,
                          'history': history_bins(history.series(b.key, int(now-hours*3600)), now, hours),
                          'reset': b.reset.isoformat() if b.reset else None})
        result.append({'name': name, 'short': short_name(name), 'source': source,
                       'source_label': source_label(source), 'cells': cells})
    return result


def graphical_active(folder, now):
    try:
        stamp = (folder/'panel-heartbeat').stat().st_mtime
        return 0 <= now-stamp < 12
    except OSError:
        return False
