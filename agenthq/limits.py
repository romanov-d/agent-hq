"""Read optional local usage snapshots. Only window numbers leave this module."""
import json
import os
import time
from .limit_setup import enabled
from datetime import datetime, timedelta, timezone
from pathlib import Path


def windows(raw, provider, observed, now):
    if not isinstance(raw, dict) or not 0 <= observed <= now + 60:
        return []
    result = []
    for key, minutes in (('five_hour', 300), ('seven_day', 10080)) if provider == 'Claude Code' else (('primary', 300), ('secondary', 10080)):
        item = raw.get(key)
        if not isinstance(item, dict):
            continue
        spent = item.get('used_percentage' if provider == 'Claude Code' else 'used_percent')
        reset = item.get('resets_at')
        duration = item.get('window_minutes', minutes)
        if (type(spent) not in (int, float) or not 0 <= spent <= 100
                or type(reset) is not int or not now < reset < now + 366 * 86400
                or type(duration) is not int or not 0 < duration <= 525600):
            continue
        result.append(dict(provider=provider, minutes=duration, used=round(spent, 1),
                           reset=reset, observed=int(observed)))
    return result


def codex(now):
    root = Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')/'sessions'
    today = datetime.now(timezone.utc)
    found = []
    for offset in range(3):
        folder = root/(today-timedelta(days=offset)).strftime('%Y/%m/%d')
        for path in folder.glob('*.jsonl'):
            if not path.is_symlink() and path.is_file():
                found.append((path.stat().st_mtime, path))
    latest = []
    for modified, path in sorted(found, reverse=True)[:6]:
        if latest and modified < latest[0]['observed']:
            break
        with path.open('rb') as stream:
            stream.seek(max(0, os.fstat(stream.fileno()).st_size-1048576))
            data = stream.read(1048576)
        for line in reversed(data.splitlines()):
            if b'"rate_limits"' not in line or len(line) > 65536:
                continue
            try:
                event = json.loads(line)
                payload = event['payload']
                raw = payload['rate_limits']
                if event['type'] != 'event_msg' or payload['type'] != 'token_count' or raw.get('limit_id') != 'codex':
                    continue
                stamp = datetime.fromisoformat(event['timestamp'].replace('Z','+00:00')).timestamp()
                records = windows(raw, 'Codex', stamp, now)
                if records and (not latest or stamp > latest[0]['observed']):
                    latest = records
                if records:
                    break
            except (TypeError, KeyError, ValueError, AttributeError, RecursionError, OverflowError):
                continue
    return latest


def snapshot():
    now = time.time()
    data = []
    if enabled('codex'):
        # The official account read stays opt-in. Local session events are a
        # fallback, not an assertion that the current account has these limits.
        from agenthq import quota_rpc
        try:
            reported=quota_rpc.cached(now)
        except (OSError, ValueError):
            reported=[]
        local=[]
        # Do not open session files when a complete freshly read official
        # snapshot is available. If absent or stale, keep the local fallback.
        fresh={r['minutes'] for r in reported if now-r['observed']<=900}
        if fresh!={300,10080}:
            try:local=codex(now)
            except OSError:pass
        # Do not replace fresh account windows with estimates or a different
        # model bucket. Only fill absent windows from the older local report,
        # and mark that provenance clearly.
        for minutes in (300,10080):
            remote=next((r for r in reported if r['minutes']==minutes),None)
            saved=next((r for r in local if r['minutes']==minutes),None)
            if remote and (not saved or remote['observed']>=saved['observed']):
                data.append(remote)
            elif saved:
                data.append(dict(saved,source='codex_session'))

    if enabled('claude'):
        path = Path.home()/'.agent-hq'/'claude-limits.json'
        try:
            if path.is_file() and not path.is_symlink() and path.stat().st_size <= 4096:
                data.extend(windows(json.loads(path.read_bytes()), 'Claude Code', path.stat().st_mtime, now))
        except (OSError, ValueError, RecursionError):
            pass
    return data
