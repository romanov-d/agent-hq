#!/bin/sh
# Launch from a reviewed source checkout in Finder. No installation or login.
set -eu
cd -P "$(dirname "$0")"
if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3 is required to open this source checkout. Nothing was installed."
    exit 1
fi
echo "Opening Agent HQ in your browser. Leave this window open while you work."
echo "Press Control-C here to stop this local server. Tasks stay saved."
exec python3 -I "$PWD/bin/agent-hq" ui "$@"
