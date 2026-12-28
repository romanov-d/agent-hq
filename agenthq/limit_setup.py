"""Per-user opt-in for local account usage. Detection never reads session contents."""
import json
import os
import shlex
import shutil
import sys
import tempfile
import threading
from pathlib import Path

_LOCK = threading.Lock()
PROVIDERS = ('codex', 'claude')


def _home():
    return Path.home() / '.agent-hq'


def _claude():
    return Path(os.getenv('CLAUDE_CONFIG_DIR') or Path.home()/'.claude') / 'settings.json'


def _detected(name):
    if shutil.which(name) or any((Path.home()/'.local/bin'/exe).is_file()
                                 for exe in (name, name+'.exe')):
        return True
    if name == 'codex':
        from agenthq import codex_install
        if codex_install.executable():
            return True
        root = Path(os.getenv('CODEX_HOME') or Path.home()/'.codex')
        return (root/'sessions').is_dir() or (root/'config.toml').is_file()
    return _claude().is_file() or (_claude().parent/'projects').is_dir()


def _read(path):
    if path.is_symlink():
        raise ValueError('Refusing to replace a link.')
    if not path.exists():
        return {}
    if not path.is_file() or path.stat().st_size > 1024*1024:
        raise ValueError('Unsupported settings file.')
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(value, dict):
        raise ValueError('Invalid settings object.')
    return value


def _write(path, data, executable=False):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('wb', dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.close()
            if executable:
                tmp.chmod(0o700)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _save(path, value):
    _write(path, (json.dumps(value, ensure_ascii=False, indent=2)+'\n').encode())


def _prefs():
    return _home()/'limit-connections.json'


def _enabled(prefs, name):
    return prefs.get(name) is True or os.getenv('AGENTHQ_'+name.upper()+'_LIMITS') == '1'


def enabled(name):
    try:
        return _enabled(_read(_prefs()), name)
    except (OSError, ValueError):
        return os.getenv('AGENTHQ_'+name.upper()+'_LIMITS') == '1'


def status():
    prefs = _read(_prefs())
    return {name: dict(detected=_detected(name), connected=_enabled(prefs, name),
                       managed=os.getenv('AGENTHQ_'+name.upper()+'_LIMITS') == '1')
            for name in PROVIDERS}


def _install_helper():
    # Keep a stable path when a checkout or desktop installation is upgraded.
    if getattr(sys, 'frozen', False):
        name = 'hq-claude-limits' + ('.exe' if os.name == 'nt' else '')
        source = Path(sys.executable).parent/name
        args = [_home()/name]
    else:
        source = Path(__file__).resolve().parents[1]/'bin/claude-limits.py'
        args = [Path(sys.executable), '-I', _home()/source.name]
    _write(args[-1], source.read_bytes(), executable=True)
    return ' '.join(shlex.quote(Path(a).as_posix()) for a in args)


def _setup_claude(prefs, connect):
    path = _claude()
    settings = _read(path)
    line = settings.get('statusLine')
    if connect:
        if line is not None and (not isinstance(line, dict) or line.get('type') != 'command'
                                 or not isinstance(line.get('command'), str) or not line['command'].strip()):
            raise ValueError('Unsupported Claude status line.')
        if line and ('hq-claude-limits' in line['command'] or 'claude-limits.py' in line['command']):
            return
        command = _install_helper()
        if line:
            # Claude runs the existing command in its own shell. HQ never executes it.
            command += ' --forward | (\n' + line['command'] + '\n)'
        installed = dict(line or {}, type='command', command=command)
        prefs['previous'] = line
        prefs['installed'] = installed
        settings['statusLine'] = installed
    else:
        if 'installed' not in prefs or line != prefs['installed']:
            return  # Do not overwrite subsequent manual edits.
        if prefs.get('previous') is None:
            settings.pop('statusLine', None)
        else:
            settings['statusLine'] = prefs['previous']
    return path, settings


def configure(request):
    if (not isinstance(request, dict) or set(request) != {'connect','providers'}
            or type(request['connect']) is not bool or not isinstance(request['providers'], list)
            or not 1 <= len(request['providers']) <= 2
            or any(name not in PROVIDERS for name in request['providers'])):
        raise ValueError('Invalid providers.')
    with _LOCK:
        connect = request['connect']
        prefs = _read(_prefs())
        previous = prefs.copy()
        changed = None
        for name in PROVIDERS:
            if name not in request['providers'] or _enabled(prefs, name) == connect:
                continue
            if connect and not _detected(name):
                raise ValueError('Provider not detected.')
            if name == 'claude':
                changed = _setup_claude(prefs, connect)
                if not connect:
                    prefs.pop('installed', None)
                    prefs.pop('previous', None)
            prefs[name] = connect
        _save(_prefs(), prefs)
        if changed:
            try:
                _save(*changed)
            except Exception:
                _save(_prefs(), previous)
                raise
        return status()
