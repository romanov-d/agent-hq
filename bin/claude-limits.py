"""Optional Claude Code statusLine command. Persist only usage and reset numbers."""
import json
import os
import sys
import tempfile
from pathlib import Path

def record(data):
    raw = json.loads(data).get('rate_limits') or {}
    clean = {}
    for key in ('five_hour','seven_day'):
        item = raw.get(key) or {}
        used, reset = item.get('used_percentage'), item.get('resets_at')
        if type(used) in (float,int) and 0 <= used <= 100 and type(reset) is int:
            clean[key] = dict(used_percentage=used, resets_at=reset)
    folder = Path.home()/'.agent-hq'
    folder.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=folder, delete=False) as out:
        json.dump(clean, out)
    os.replace(out.name, folder/'claude-limits.json')
    return (' · '.join(label+' '+str(clean[key]['used_percentage'])+'%' for key,label in
                     [('five_hour','5h'),('seven_day','7d')] if key in clean) or 'Claude Code')

if __name__ == '__main__':
    data = sys.stdin.buffer.read()
    try:
        label = record(data)
    except (OSError, ValueError, AttributeError):
        label = 'Claude'
    if '--forward' in sys.argv:
        sys.stdout.buffer.write(data)
    else:
        print(label)
