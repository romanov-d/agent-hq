"""Optional app-owned Git runtime. No arbitrary path or environment override.

The fixed manifest adjacent to shipped source is trusted only within a
canonical owner/root-controlled layout. It describes the exact bundled Git
tree, not a user's repository. This is integrity/permission verification,
not vendor signature authentication or an OS-immutable execution guarantee:
the owner and privileged host are trusted. System dynamic library closure
and public release provenance require separate acceptance.
"""
from collections import namedtuple
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import stat
import sys
import threading

_ROOT = Path(os.path.abspath(__file__)).parents[1]
_SCHEMA = 'agenthq-bundled-git/1'
_NAME = re.compile(r'[A-Za-z0-9_.+@-]+\Z')
_SHA = re.compile(r'[a-f0-9]{64}\Z')
_MODE = re.compile(r'0[0-7]{3}\Z')
_ALLOWED_MODES = frozenset((0o400,0o444,0o500,0o555,0o600,0o644,0o700,0o755))
_LIMIT = 2 * 1024 * 1024
_FILES = 4096
_DIRS = 4096
_MAX_BYTES = 512 * 1024 * 1024
_MAX_FILE = 128 * 1024 * 1024
_BINARY = 'bin/git'
_EXEC = 'libexec/git-core'
_TEMPLATES = 'share/git-core/templates'
Runtime = namedtuple('Runtime', 'binary exec_path templates')
_LOCK = threading.RLock()
_CACHE = None  # process-local manifest digest/root identity + verified file fingerprints
_REQUIRED = False  # explicit packaged entrypoint latch within its own process


class BundleError(ValueError):
    """Fixed diagnostic; an invalid declared runtime never falls back to Git."""


def need(ok, message='bundled Git runtime unavailable or changed'):
    if not ok:
        raise BundleError(message)


def _path(value):
    need(type(value) is str and 0<len(value)<=512 and
         all(p not in ('.','..') and _NAME.fullmatch(p) for p in value.split('/')),
         'invalid bundled Git relative path')
    return value


def _fingerprint(info):
    return (info.st_dev,info.st_ino,info.st_uid,info.st_mode,info.st_nlink,info.st_size,
            info.st_mtime_ns,info.st_ctime_ns)


def _lstat(path):
    try:return path.lstat()
    except FileNotFoundError:return None


def _owner():
    return {0,os.getuid()}


def _dir(path,uid=None,*,ancestor=False):
    info=path.lstat()
    need(stat.S_ISDIR(info.st_mode) and info.st_uid in _owner() and
         (uid is None or uid==info.st_uid),'untrusted bundled Git directory')
    # Root-owned sticky temporary ancestors cannot be used by another uid to
    # replace the private owned child; useful for isolated fixture app layouts.
    # All application/runtime directories themselves must be non-writable by
    # group/other; arbitrary writable ancestors are always rejected.
    safe=not (info.st_mode & 0o022)
    sticky=ancestor and info.st_uid==0 and bool(info.st_mode & stat.S_ISVTX)
    need((safe or sticky) and not(info.st_mode & (stat.S_ISUID|stat.S_ISGID)),
         'writable or unsafe bundled Git directory')
    return info


def _regular_info(info,uid):
    need(stat.S_ISREG(info.st_mode) and info.st_uid==uid and info.st_nlink==1 and
         stat.S_IMODE(info.st_mode) in _ALLOWED_MODES,'untrusted bundled Git file')
    return info


def _open_read(path,uid,limit,*,expected=None,hash_only=False):
    before=_regular_info(path.lstat(),uid)
    need(0<=before.st_size<=limit and (expected is None or _fingerprint(before)==expected),
         'bundled Git file changed or exceeds limit')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        info=_regular_info(os.fstat(fd),uid)
        need(_fingerprint(info)==_fingerprint(before),'bundled Git file replaced')
        data=bytearray();digest=hashlib.sha256();size=0
        while size<=limit:
            block=os.read(fd,min(131072,limit-size+1))
            if not block:break
            size+=len(block);need(size<=limit,'bundled Git file too large')
            digest.update(block)
            if not hash_only:data.extend(block)
        need(size==before.st_size and _fingerprint(os.fstat(fd))==_fingerprint(before)
             and _fingerprint(path.lstat())==_fingerprint(before),'bundled Git file modified during verification')
        return (digest.hexdigest() if hash_only else bytes(data),_fingerprint(before))
    finally:os.close(fd)


def _pairs(items):
    doc=dict(items)
    need(len(doc)==len(items),'ambiguous bundled Git manifest')
    return doc


def _arch():
    machine=platform.machine().lower()
    return {'aarch64':'arm64','amd64':'x86_64'}.get(machine,machine)


def _manifest(raw):
    doc=json.loads(raw.decode('utf-8'),object_pairs_hook=_pairs,
                   parse_constant=lambda _: (_ for _ in ()).throw(BundleError('invalid bundled Git JSON')))
    need(type(doc) is dict and set(doc)=={'schema','kind','platform','architecture','binary','exec_path',
                                        'templates','files','directories'} and
         type(doc['schema']) is int and doc['schema']==1 and doc['kind']==_SCHEMA and
         doc['platform']==sys.platform and doc['architecture']==_arch() and
         _arch() in ('arm64','x86_64') and sys.platform in ('darwin','linux') and
         doc['binary']==_BINARY and doc['exec_path']==_EXEC and doc['templates']==_TEMPLATES,
         'bundled Git manifest or target platform differs')
    dirs=doc['directories'];files=doc['files']
    need(type(dirs) is list and 1<=len(dirs)<=_DIRS and type(files) is list and 1<=len(files)<=_FILES,
         'bounded bundled Git inventory required')
    directories=set()
    for d in dirs:
        d=_path(d);need(d not in directories,'duplicate bundled Git directory');directories.add(d)
    entries={};total=0
    for f in files:
        need(type(f) is dict and f.get('kind') in ('file','symlink'),'invalid bundled Git inventory entry')
        path=_path(f.get('path'));need(path not in entries and path not in directories,'duplicate bundled Git path')
        if f['kind']=='file':
            need(set(f)=={'path','kind','mode','size','sha256'} and
                 type(f['size']) is int and 0<=f['size']<=_MAX_FILE and
                 type(f['mode']) is str and _MODE.fullmatch(f['mode']) and int(f['mode'],8) in _ALLOWED_MODES and
                 type(f['sha256']) is str and _SHA.fullmatch(f['sha256']),'invalid bundled Git regular file record')
            total+=f['size'];need(total<=_MAX_BYTES,'bundled Git inventory exceeds size limit')
        else:
            # Reviewed Dugite aliases are only direct sibling executable
            # names in git-core. No path traversal, chains, directory aliases
            # or alternate executable/manifest aliases are allowed.
            need(set(f)=={'path','kind','target'} and str(PurePosixPath(path).parent)==_EXEC and
                 type(f['target']) is str and _NAME.fullmatch(f['target']) and f['target'] not in ('.','..'),
                 'unsupported bundled Git alias')
        entries[path]=f
    need(_BINARY in entries and entries[_BINARY]['kind']=='file' and int(entries[_BINARY]['mode'],8)&0o100
         and {_EXEC,_TEMPLATES,'bin'}<=directories,'incomplete bundled Git layout')
    for path in (*directories,*entries):
        parent=str(PurePosixPath(path).parent)
        need(parent=='.' or parent in directories,'unknown bundled Git parent directory')
    for path,f in entries.items():
        if f['kind']=='symlink':
            target=_EXEC+'/'+f['target'];item=entries.get(target)
            need(item is not None and item['kind']=='file' and int(item['mode'],8)&0o100,
                 'bundled Git alias target is not a direct hashed executable')
    return directories,entries


def _inventory(root,uid,directories,entries,cache):
    verified={};seen_dirs=set();seen_files=set();count=0
    todo=[(root,'')]
    while todo:
        path,prefix=todo.pop();_dir(path,uid)
        with os.scandir(path) as it:
            for child in it:
                name=(prefix+'/' if prefix else '')+child.name
                _path(name);count+=1;need(count<=len(directories)+len(entries),'extra bundled Git entry')
                p=Path(child.path);info=p.lstat()
                if stat.S_ISDIR(info.st_mode):
                    need(name in directories and name not in seen_dirs,'unlisted bundled Git directory')
                    _dir(p,uid);seen_dirs.add(name);todo.append((p,name));continue
                rec=entries.get(name)
                need(rec is not None and name not in seen_files,'unlisted bundled Git file')
                seen_files.add(name)
                if rec['kind']=='symlink':
                    need(stat.S_ISLNK(info.st_mode) and info.st_uid==uid and info.st_nlink==1 and
                         os.readlink(p)==rec['target'] and _fingerprint(p.lstat())==_fingerprint(info),
                         'bundled Git alias changed')
                    continue
                _regular_info(info,uid)
                need(info.st_size==rec['size'] and stat.S_IMODE(info.st_mode)==int(rec['mode'],8),
                     'bundled Git file metadata changed')
                now=_fingerprint(info)
                prior=cache.get(name)
                # Main binary hash is always freshly observed before selection.
                # Helpers may reuse only an unchanged process-local fingerprint;
                # a modified helper is re-read and checked against the manifest.
                if name!=_BINARY and prior==(now,rec['sha256']):
                    verified[name]=prior
                else:
                    value,observed=_open_read(p,uid,_MAX_FILE,expected=now,hash_only=True)
                    need(value==rec['sha256'],'bundled Git SHA-256 mismatch')
                    verified[name]=(observed,value)
    need(seen_dirs==directories and seen_files==set(entries),'incomplete bundled Git inventory')
    return verified


def resolve():
    """Resolve only the fixed adjacent declaration; absent source mode stays unchanged."""
    global _CACHE
    with _LOCK:
        try:
            runtime=_ROOT/'runtime';runtime_info=_lstat(runtime)
            if runtime_info is None:
                need(not _REQUIRED,"required bundled Git runtime missing")
                _CACHE=None;return None
            need(stat.S_ISDIR(runtime_info.st_mode),'linked bundled runtime directory')
            manifest=runtime/'git-manifest.json';git=runtime/'git'
            if _lstat(manifest) is None:
                need(not _REQUIRED and _lstat(git) is None,'incomplete bundled Git declaration')
                _CACHE=None;return None
            need(sys.platform in ("darwin","linux") and hasattr(os,"getuid"),
                 "unsupported bundled Git host")
            need(_ROOT.is_absolute() and _ROOT.resolve(strict=True)==_ROOT,'noncanonical bundled application root')
            root_info=_dir(_ROOT);uid=root_info.st_uid
            for p in _ROOT.parents:_dir(p,ancestor=True)
            _dir(runtime,uid);git_info=_dir(git,uid)
            raw,stamp=_open_read(manifest,uid,_LIMIT)
            directories,entries=_manifest(raw)
            key=(_fingerprint(root_info),_fingerprint(git_info),stamp,hashlib.sha256(raw).hexdigest())
            old=_CACHE[1] if _CACHE and _CACHE[0]==key else {}
            verified=_inventory(git,uid,directories,entries,old)
            binary=git/_BINARY;exec_path=git/_EXEC;templates=git/_TEMPLATES
            need(binary.resolve(strict=True)==binary and exec_path.resolve(strict=True)==exec_path and
                 templates.resolve(strict=True)==templates,'noncanonical bundled Git target')
            _CACHE=(key,verified)
            return Runtime(str(binary),str(exec_path),str(templates))
        except BundleError:
            _CACHE=None;raise
        except (OSError,UnicodeError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            _CACHE=None;raise BundleError('bundled Git runtime unavailable or changed') from None


def require_runtime():
    """Packaged entrypoint must call before launch; no missing-tree fallback.

    Latch in that same process so disappearance of both marker and bundle
    after initial verification cannot turn into ordinary source mode.
    """
    global _REQUIRED
    with _LOCK:
        runtime=resolve()
        need(runtime is not None,'required bundled Git runtime missing')
        _REQUIRED=True
        return runtime


def environment(base,runtime):
    if runtime is None:return base
    # No ambient loader, proxy, shell startup, provider credential, or Git
    # environment can substitute code/settings for the verified runtime.
    allowed={'HOME','TMPDIR','TMP','TEMP','LC_ALL','LANG'}
    env={k:v for k,v in base.items() if k in allowed and isinstance(v,str)}
    env.update(PATH=str(Path(runtime.binary).parent)+os.pathsep+os.defpath,
               GIT_EXEC_PATH=runtime.exec_path,GIT_TEMPLATE_DIR=runtime.templates,
               GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_SYSTEM=os.devnull,GIT_CONFIG_GLOBAL=os.devnull,
               GIT_NO_REPLACE_OBJECTS='1',GIT_TERMINAL_PROMPT='0',GIT_OPTIONAL_LOCKS='0',
               GIT_ALLOW_PROTOCOL='',GIT_NO_LAZY_FETCH='1')
    return env
