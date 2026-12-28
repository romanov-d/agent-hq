"""Owner-reviewed first-run setup (local dashboard only)."""
from collections import OrderedDict
from contextlib import closing
import os
from pathlib import Path
import secrets
import stat
import sys
import threading
import time

from agenthq import codex_install, core, limit_setup, project_picker

_lock = threading.Lock()
_pending = OrderedDict()
TTL = 120
LIMITS = ('codex', 'claude')


def _profile():
    return Path(os.getenv('CODEX_HOME') or Path.home()/'.codex').expanduser()


def _stamp(path):
    if path.resolve() != path.absolute():
        raise ValueError('Setup path is a link; no settings changed.')
    try:
        s = path.lstat()
    except FileNotFoundError:
        return None
    # POSIX owner checking is available only on POSIX. Windows source
    # installation/MCP/memory remains disabled; usage-only preferences still
    # require a regular, unlinked file and canonical path.
    owner = getattr(os, "getuid", None)
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or (owner and s.st_uid != owner()):
        raise ValueError('Setup file is not a regular, user-owned file.')
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def _identity(selected):
    paths = []
    exe = None
    if selected.get('codex'):
        exe = codex_install.executable()
        paths += [_profile()/name for name in ('config.toml','hooks.json',codex_install.RECEIPT)]
    if selected.get('limits'):
        paths.append(limit_setup._prefs())
        if 'claude' in selected['limits']:
            paths.append(limit_setup._claude())
    return (exe, tuple((str(p), _stamp(p)) for p in paths))


def _registration_present():
    # A receipt is not required for a manually installed MCP. Never inspect
    # credentials or reveal configuration contents. Unknown/unsafe configuration
    # suppresses automatic setup and avoids replacing an existing entry.
    path = _profile()/'config.toml'
    try:
        if _stamp(path) is None:
            return False
        if path.stat().st_size > 1024*1024:
            return None
        text = path.read_text(encoding='utf-8')
        try:
            import tomllib
        except ImportError:
            # Older supported Python cannot parse arbitrary TOML safely here.
            return None
        data = tomllib.loads(text)
        servers = data.get('mcp_servers', {})
        return 'agent-hq' in servers if isinstance(servers, dict) else None
    except (OSError, ValueError, UnicodeError):
        return None


def status():
    prefs = limit_setup.status()
    codex_cli = bool(codex_install.executable())
    can_install = os.name == 'posix' and not getattr(sys,'frozen',False)
    receipt = _profile()/codex_install.RECEIPT
    existing = receipt.is_file()
    registered = _registration_present()
    return {'autoprompt': not existing and registered is False and not any(p['connected'] for p in prefs.values()),
        'providers':{
        'codex':dict(prefs['codex'], cli=codex_cli,
                     can_setup=can_install and codex_cli and (existing or registered is False),
                     existing=existing, registered=registered),
        'claude':dict(prefs['claude'],cli=bool(limit_setup.shutil.which('claude')),
                      can_setup=False)},
        'project_memory': can_install,
        'autostart': False}


def projects():
    # The existing dashboard exposes this same scope token; paths are not returned.
    with closing(core.connect()) as conn:
        return [dict(id=r['id'],name=r['name'],token=r['scope_token']) for r in
                conn.execute("SELECT id,name,path,scope_token FROM projects WHERE path IS NOT NULL AND path<>'' AND status<>'archive' ORDER BY name,id")
                if r['scope_token'] and os.path.isabs(r['path'])]


def _memory(spec, *, digest=None):
    if (not isinstance(spec,dict) or set(spec)!={'id','token','file','operation'}
        or type(spec['id']) is not int or spec['file'] not in ('AGENTS.md','CLAUDE.md')
        or spec['operation'] not in ('install','uninstall')):
        raise ValueError('Select one registered project and instruction file.')
    from agenthq import managed_instructions
    with closing(core.connect()) as conn:
        row=project_picker.require_scope(conn,spec['id'],spec['token'])
        path=row['path']
        if not path or not os.path.isabs(path):
            raise ValueError('Choose an existing registered repository.')
        root=Path(path).resolve(strict=True)
    return managed_instructions.run(Path(core.db_path()).expanduser().resolve(strict=True),
        root,spec['file'],spec['operation'],apply=digest is not None,allow_owner=digest is not None,
        reviewed_digest=digest)


def preview(selected):
    if not isinstance(selected,dict) or set(selected) - {'codex','limits','memory'} or not selected:
        raise ValueError('Select one or more setup actions.')
    report = status()
    items = []
    if 'codex' in selected:
        if selected['codex'] not in ('connect','disconnect') or not report['providers']['codex']['can_setup']:
            raise ValueError('Codex MCP setup is unavailable.')
        # Receipt indicates that this checkout may own hooks/entries; actual install
        # and uninstall validate the exact registration and refuse conflicting ownership.
        items.append('Add only Agent HQ MCP and lifecycle hooks; trust them in Codex separately.'
                     if selected['codex']=='connect' else 'Remove only the MCP and hooks owned by this copy.')
    if 'limits' in selected:
        value=selected['limits']
        if (not isinstance(value,dict) or not value or set(value)-set(LIMITS)
                or any(type(v) is not bool for v in value.values())):
            raise ValueError('Select supported limit data sources.')
        for name,connect in value.items():
            state=report['providers'][name]
            if state['managed'] or (connect and (not state['detected'] or (name=='claude' and not state['cli']))):
                raise ValueError('Usage source is unavailable or managed.')
            if name=='codex':
                items.append('Read Codex account usage via the installed CLI, with local history fallback (window, percent, reset only).'
                             if connect else 'Stop reading Codex usage records.')
            else:
                items.append('Install local usage-only helper and retain existing Claude status line.'
                             if connect else 'Restore owned Claude status line if unchanged, stop reading usage.')
    mem = None
    if 'memory' in selected:
        if not report['project_memory']:
            raise ValueError('Project memory setup unavailable in this build.')
        mem = _memory(selected['memory'])
        items.append(('Add' if selected['memory']['operation']=='install' else 'Remove')
                     +' a managed Agent HQ block in '+mem['file']+'; preserve other text.')
    return items,mem,_identity(selected)


def action(payload):
    if not isinstance(payload,dict) or not isinstance(payload.get('operation'),str):
        raise ValueError('Invalid setup request.')
    with _lock:
        now = time.monotonic()
        while _pending and next(iter(_pending.values()))[0] <= now:
            _pending.popitem(last=False)
        op=payload['operation']
        if op=='preview' and set(payload)=={'operation','selected'}:
            selected=payload['selected']
            items,mem,identity=preview(selected)
            token=secrets.token_urlsafe(24)
            if len(_pending)>=12:
                _pending.popitem(last=False)
            _pending[token]=(now+TTL,selected,mem,identity)
            return {'review':token,'items':items,'excerpt':mem['managed_excerpt'] if mem else None}
        if (op!='apply' or set(payload)!={'operation','review','consent'}
            or payload['consent'] is not True or not isinstance(payload['review'],str)):
            raise ValueError('Review and explicitly confirm setup first.')
        record=_pending.pop(payload['review'],None)
        if not record:
            raise ValueError('Setup review expired. Review again.')
        _,selected,mem,identity=record
        _,current_mem,current=preview(selected)
        if identity!=current or (mem and current_mem['review_digest']!=mem['review_digest']):
            raise ValueError('Settings or selected project changed. Review again.')
        results=[]
        # Capabilities have independent rollback/repair boundaries. Report each
        # one separately; never claim all setup succeeded after a partial error.
        def step(name, work):
            try:
                work()
                results.append({'name':name,'ok':True})
            except (OSError,ValueError):
                results.append({'name':name,'ok':False})
        if 'codex' in selected:
            step('Codex MCP & hooks',lambda:codex_install.configure(uninstall=selected['codex']=='disconnect'))
        for name,enable in selected.get('limits',{}).items():
            step(name+' limits',lambda name=name,enable=enable:
                 limit_setup.configure({'connect':enable,'providers':[name]}))
        if mem:
            step(mem['file'], lambda:_memory(selected['memory'],digest=mem['review_digest']))
        return {'results':results}
