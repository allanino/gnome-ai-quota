"""Parsing and persistence; standard library only."""
import json
import math
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

UTC = timezone.utc


@dataclass(frozen=True)
class Bucket:
    group: str
    group_description: str
    id: str
    name: str
    window: str
    fraction: float | None
    disabled: bool
    reset: datetime | None
    description: str
    source: str = 'antigravity'

    @property
    def key(self):
        return self.source, self.group, self.id


def parse_usage(raw: str) -> list[Bucket]:
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get('status') != 'SUCCESS':
        raise ValueError('CLI did not return a successful usage response')
    command = payload.get('command')
    if not isinstance(command, dict) or command.get('name') != 'usage':
        raise ValueError('Not a usage response; check that your agy CLI supports usage --json')
    data = command.get('data')
    if not isinstance(data, dict) or not isinstance(data.get('groups'), list):
        raise ValueError('Usage response has no quota groups')
    out = []
    seen = set()
    for group in data['groups']:
        name = group['name']
        if not isinstance(name, str) or not isinstance(group['buckets'], list):
            raise ValueError('Invalid quota group')
        for b in group['buckets']:
            fraction = b.get('remaining_fraction')
            if fraction is not None:
                if isinstance(fraction, bool) or not isinstance(fraction, (int, float)) or not math.isfinite(fraction) or not 0 <= fraction <= 1:
                    raise ValueError('Invalid remaining_fraction')
                fraction = float(fraction)
            reset = None
            if b.get('reset_time'):
                reset = datetime.fromisoformat(b['reset_time'].replace('Z', '+00:00'))
                if reset.tzinfo is None:
                    raise ValueError('Reset time is missing timezone')
                reset = reset.astimezone(UTC)
            disabled = b.get('disabled', False)
            if not isinstance(disabled, bool):
                raise ValueError('Invalid disabled flag')
            bucket = Bucket(name, str(group.get('description') or ''), str(b['id']), str(b.get('name') or b['id']), str(b.get('window') or ''), fraction, disabled, reset, str(b.get('description') or ''))
            if bucket.key in seen:
                raise ValueError('Duplicate quota bucket')
            seen.add(bucket.key)
            out.append(bucket)
    if not out:
        raise ValueError('No quota buckets returned')
    return out


def countdown(reset, now=None):
    if reset is None:
        return 'Reset time unavailable'
    now = now or datetime.now(UTC)
    seconds = math.ceil((reset - now).total_seconds())
    if seconds <= 0:
        return 'Reset due · awaiting confirmation'
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if days:
        return f'{days}d {hours}h {minutes}m'
    if hours:
        return f'{hours}h {minutes:02d}m {seconds:02d}s'
    return f'{minutes}m {seconds:02d}s'


def restored(old, new, now=None):
    """Notify only on a confirmed replenishment, not a predicted reset."""
    now = now or datetime.now(UTC)
    if new.disabled or new.fraction is None or new.fraction <= 0:
        return False
    if old.disabled:
        # Weekly restoration notification covers 5h re-enablement.
        return False
    if old.fraction == 0:
        return True
    return (old.fraction is not None and new.fraction > old.fraction
            and old.reset is not None and old.reset <= now
            and (new.reset is None or new.reset > old.reset))


def panel_summary(buckets, stale=False):
    """Text for a full-width panel label; weekly first, five-hour second."""
    groups = {}
    for b in buckets:
        groups.setdefault(b.group, {})[b.window] = b
    def compact(b):
        if b is None or b.disabled or b.fraction is None:
            return '—'
        return f'{100*b.fraction:.1f}'.rstrip('0').rstrip('.') + '%'
    parts = []
    for name, windows in groups.items():
        short = 'O' if name.startswith('OpenAI Codex') else 'G' if 'gemini' in name.lower() else 'C' if 'claude' in name.lower() else name[:3]
        parts.append(f"{short} {compact(windows.get('weekly'))}/{compact(windows.get('5h'))}")
    return ('! ' if stale else '') + ('  |  '.join(parts) if parts else 'AG …')


def data_dir():
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'gnome-ai-quota'


class History:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute('''CREATE TABLE IF NOT EXISTS samples (
            observed INTEGER NOT NULL, source TEXT NOT NULL DEFAULT 'antigravity',
            group_name TEXT NOT NULL, bucket_id TEXT NOT NULL,
            bucket_name TEXT NOT NULL, window TEXT NOT NULL, fraction REAL,
            disabled INTEGER NOT NULL, reset TEXT,
            PRIMARY KEY (observed, source, group_name, bucket_id))''')
        columns = {row[1] for row in self.db.execute('PRAGMA table_info(samples)').fetchall()}
        if 'source' not in columns:
            with self.db:
                self.db.execute('''CREATE TABLE samples_new (
                    observed INTEGER NOT NULL, source TEXT NOT NULL DEFAULT 'antigravity',
                    group_name TEXT NOT NULL, bucket_id TEXT NOT NULL,
                    bucket_name TEXT NOT NULL, window TEXT NOT NULL, fraction REAL,
                    disabled INTEGER NOT NULL, reset TEXT,
                    PRIMARY KEY (observed, source, group_name, bucket_id))''')
                self.db.execute('''INSERT OR REPLACE INTO samples_new
                    (observed, source, group_name, bucket_id, bucket_name, window, fraction, disabled, reset)
                    SELECT observed,
                           CASE WHEN group_name LIKE 'OpenAI Codex%' THEN 'codex' ELSE 'antigravity' END,
                           group_name, bucket_id, bucket_name, window, fraction, disabled, reset
                    FROM samples''')
                self.db.execute('DROP TABLE samples')
                self.db.execute('ALTER TABLE samples_new RENAME TO samples')
                self.db.execute('DROP INDEX IF EXISTS by_bucket')
        self.db.execute('CREATE INDEX IF NOT EXISTS by_bucket ON samples(source,group_name,bucket_id,observed)')
        self.db.commit()

    def record(self, buckets, observed):
        with self.db:
            self.db.executemany('INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?,?,?,?,?)', [
                (observed,b.source,b.group,b.id,b.name,b.window,b.fraction,int(b.disabled),b.reset.isoformat() if b.reset else None) for b in buckets])
            self.db.execute('DELETE FROM samples WHERE observed < ?', (observed - 90*86400,))

    def keys(self):
        return self.db.execute('SELECT DISTINCT source,group_name,bucket_id FROM samples ORDER BY source,group_name,bucket_id').fetchall()

    def series(self, key, since):
        return self.db.execute('SELECT observed,fraction,disabled FROM samples WHERE source=? AND group_name=? AND bucket_id=? AND observed>=? ORDER BY observed', (*key,since)).fetchall()

    def close(self):
        self.db.close()
