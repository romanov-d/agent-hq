"""Explicit host-local macOS folder chooser; no scan, shell or import side effect."""
import os
import subprocess
import sys
import threading

_OSASCRIPT='/usr/bin/osascript'
_SCRIPT='''try
    set selectedFolder to choose folder with prompt "Choose the Git repository to import"
    return POSIX path of selectedFolder
on error number -128
    return ""
end try'''
_BUSY=threading.Lock()


def available():
    if sys.platform!='darwin':
        return False
    # This fallback belongs only to the local, source-mode browser UI. A
    # packaged renderer cannot ask its backend to show a host process dialog:
    # the approved native window must own the NSOpenPanel user gesture.
    from agenthq import bundled_git
    try:
        if bundled_git.resolve() is not None:
            return False
    except bundled_git.BundleError:
        return False
    return os.path.isfile(_OSASCRIPT) and os.access(_OSASCRIPT,os.X_OK)


def choose_folder():
    """Return only a deliberately selected local directory or cancellation.

    This is trusted loopback owner UI, not an arbitrary command route or a
    remote browser's filesystem picker. A separate exact import validates Git.
    No path/default supplied by the browser is ever embedded in the script.
    """
    if not available():return {'status':'unavailable','path':None,'native':False}
    if not _BUSY.acquire(blocking=False):return {'status':'busy','path':None,'native':True}
    try:
        try:
            result=subprocess.run([_OSASCRIPT,'-e',_SCRIPT],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL,timeout=120,env={'PATH':os.defpath})
        except (OSError,subprocess.TimeoutExpired):return {'status':'unavailable','path':None,'native':True}
        if result.returncode!=0:return {'status':'unavailable','path':None,'native':True}
        if len(result.stdout)>16384:return {'status':'unavailable','path':None,'native':True}
        try:value=result.stdout.decode('utf-8','strict')
        except UnicodeError:return {'status':'unavailable','path':None,'native':True}
        if value.endswith('\n'):value=value[:-1]
        if not value:return {'status':'cancelled','path':None,'native':True}
        # AppleScript may append one directory separator. Never silently
        # normalize a different folder, an alias, control characters or '..'.
        value=value[:-1] if value.endswith('/') and len(value)>1 else value
        if (not os.path.isabs(value) or value==os.path.sep or len(os.fsencode(value))>4096
                or any(ord(c)<32 or ord(c)==127 for c in value)
                or os.path.normpath(value)!=value or os.path.realpath(value)!=value
                or not os.path.isdir(value)):
            return {'status':'unavailable','path':None,'native':True}
        return {'status':'selected','path':value,'native':True}
    finally:_BUSY.release()
