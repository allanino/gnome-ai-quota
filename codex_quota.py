#!/usr/bin/env python3
"""Read ChatGPT-backed Codex limits through the local Codex app-server."""
import json
import os
import selectors
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from quota_core import Bucket

PREFIX = 'OpenAI Codex'


def codex_binary():
    configured = os.environ.get('CODEX_BIN')
    if configured:
        return configured
    found = shutil.which('codex')
    if found:
        return found
    for p in (Path.home()/'.local/bin/codex', Path.home()/'.npm-global/bin/codex'):
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    raise RuntimeError('Codex CLI not found. Install it or set CODEX_BIN.')


def read_limits(binary):
    # The CLI owns authentication. Never open or copy its credential files.
    proc = subprocess.Popen([binary, 'app-server', '--listen', 'stdio://',
                             '-c', 'model_provider="openai"'],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, bufsize=0, start_new_session=True)
    deadline = time.monotonic() + 25
    selector = selectors.DefaultSelector()
    selector.register(proc.stdout, selectors.EVENT_READ)
    buffer = b''

    def send(message):
        proc.stdin.write((json.dumps(message)+'\n').encode())
        proc.stdin.flush()

    def request(number, method, params=None):
        nonlocal buffer
        message = {'id': number, 'method': method}
        if params is not None:
            message['params'] = params
        send(message)
        while time.monotonic() < deadline:
            if b'\n' not in buffer:
                if not selector.select(max(0, deadline-time.monotonic())):
                    break
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    raise RuntimeError('Codex app-server exited before responding.')
                buffer += chunk
                if len(buffer) > 4*1024*1024:
                    raise RuntimeError('Codex response too large.')
                continue
            line, buffer = buffer.split(b'\n', 1)
            if not line.strip():
                continue
            obj = json.loads(line)
            if obj.get('id') != number or 'method' in obj:
                continue
            if 'error' in obj:
                raise RuntimeError('Codex rejected the '+method+' request. Check CLI version and login.')
            return obj.get('result')
        raise RuntimeError('Codex app-server timed out.')
    try:
        request(1, 'initialize', {'clientInfo': {'name':'gnome_ai_quota',
                'title':'GNOME AI Quota','version':'1.5'}, 'capabilities':None})
        send({'method':'initialized'})
        account = request(2, 'account/read', {'refreshToken':False}) or {}
        if (account.get('account') or {}).get('type') != 'chatgpt':
            raise RuntimeError('Codex needs a ChatGPT sign-in. API-key usage has no ChatGPT quota.')
        return request(3, 'account/rateLimits/read', {'excludeResetCreditDetails':True})
    finally:
        selector.close()
        if proc.stdin:
            proc.stdin.close()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        if proc.stdout:
            proc.stdout.close()


def parse_limits(result):
    if not isinstance(result, dict):
        raise ValueError('Missing Codex rate-limit response.')
    multiple = result.get('rateLimitsByLimitId')
    snapshots = list(multiple.items()) if isinstance(multiple, dict) and multiple else [
        ('codex', result.get('rateLimits'))]
    buckets = []
    for limit_id, snap in snapshots:
        if not isinstance(snap, dict):
            continue
        name = snap.get('limitName') or limit_id
        group = PREFIX if limit_id == 'codex' else f'{PREFIX} · {name}'
        for slot in ('primary','secondary'):
            window = snap.get(slot)
            if not isinstance(window, dict):
                continue
            used = window.get('usedPercent')
            if isinstance(used, bool) or not isinstance(used, (int,float)) or not 0 <= used <= 100:
                continue
            minutes = window.get('windowDurationMins')
            kind = '5h' if minutes == 300 else 'weekly' if minutes == 10080 else f'{minutes}m' if isinstance(minutes,int) and minutes > 0 else slot
            stamp = window.get('resetsAt')
            reset = None
            if isinstance(stamp,(int,float)) and not isinstance(stamp,bool):
                try:
                    reset = datetime.fromtimestamp(stamp,timezone.utc)
                except (OverflowError,ValueError,OSError):
                    pass
            buckets.append(Bucket(group, 'Codex account rate limits reported by the local CLI. ChatGPT may share this allowance on eligible plans.',
                                  f'{limit_id}:{slot}',kind,kind,1-float(used)/100,False,reset,'','codex'))
    if not buckets:
        raise ValueError('Codex returned no rate-limit windows.')
    return buckets


def encode_buckets(buckets):
    return [dict(group=b.group, group_description=b.group_description, id=b.id, name=b.name,
                 window=b.window, fraction=b.fraction, disabled=b.disabled,
                 reset=b.reset.isoformat() if b.reset else None, description=b.description, source=b.source) for b in buckets]


def decode_buckets(items):
    return [Bucket(**{**item, 'reset':datetime.fromisoformat(item['reset']) if item.get('reset') else None}) for item in items]


def main():
    try:
        result = read_limits(codex_binary())
        print(json.dumps({'ok':True,'buckets':encode_buckets(parse_limits(result))}))
    except (OSError, ValueError, RuntimeError, TypeError) as exc:
        # Never print raw RPC responses, account identifiers or server stderr.
        message = str(exc) if isinstance(exc, RuntimeError) else 'Could not read Codex limits. Check CLI installation and login.'
        print(json.dumps({'ok':False,'error':message}))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
