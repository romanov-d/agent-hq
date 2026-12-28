#!/bin/sh
# Agent HQ • macOS and Linux. Run as your own user.
set -eu
umask 077
# Stable v0.7.1 source commit. Preview is installed separately from a reviewed checkout.
revision=0d2555c6b3f0148ef6c4b2b25dd9db2e82ec603c
case $(uname -s) in Darwin|Linux) ;; *) echo 'This installer supports macOS and Linux; see the repository for platform status.' >&2; exit 1;; esac
for tool in python3 git; do
    command -v "$tool" >/dev/null || { echo "Install $tool and try again." >&2; exit 1; }
done
python3 -I -c 'import sqlite3, sys; sys.exit(0 if sys.version_info >= (3,8) else "Python 3.8+ required")'
base="${HOME:?}/.local/share/agent-hq"
mkdir -p "$base/releases"
tmp=$(mktemp -d "$base/releases/.install.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
git init -q "$tmp/src"
git -C "$tmp/src" fetch --quiet --depth=1 https://github.com/romanov-d/agent-hq.git "$revision"
commit=$(git -C "$tmp/src" rev-parse 'FETCH_HEAD^{commit}')
case "$revision" in v*) ;; *) test "$commit" = "$revision" || exit 1;; esac
git -C "$tmp/src" checkout -q --detach "$commit"
(cd "$tmp" && AGENTHQ_DB="$tmp/test.db" python3 -I "$tmp/src/bin/agent-hq" status) >/dev/null
python3 -I - "$base" "$tmp" "$commit" <<'PY'
from pathlib import Path
import os, sys
base, tmp = map(Path, sys.argv[1:3])
dest = base / "releases" / sys.argv[3]
if not dest.exists():
    os.rename(tmp / "src", dest)
elif dest.is_symlink() or not (dest / "bin/agent-hq").is_file():
    sys.exit("Installation directory is incomplete. Review it before reinstalling.")
link = base / "current"
if link.exists() and not link.is_symlink():
    sys.exit("Refusing to replace an existing file or directory.")
(tmp / "link").symlink_to(dest)
os.replace(tmp / "link", link)
PY
echo 'Installed. Reopen with python3 -I "$HOME/.local/share/agent-hq/current/bin/agent-hq" ui'
if [ "${AGENTHQ_INSTALL_ONLY:-0}" != 1 ]; then
    python3 -I "$base/current/bin/agent-hq" ui
fi
