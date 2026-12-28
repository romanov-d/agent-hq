#!/bin/sh
set -eu
folder=$(mktemp -d)
trap 'rm -rf "$folder"' EXIT
export HOME="$folder/Home with spaces" AGENTHQ_INSTALL_ONLY=1
mkdir "$HOME"
git config --global url."file://$PWD".insteadOf https://github.com/romanov-d/agent-hq.git
sed "s/^revision=.*/revision=$(git rev-parse HEAD)/" install.sh > "$folder/install"
sh "$folder/install"
cli="$HOME/.local/share/agent-hq/current/bin/agent-hq"
(cd "$HOME" && python3 -I "$cli" status)
printf 'keep' > "$HOME/.agent-hq/preserve"
sh "$folder/install"
test "$(cat "$HOME/.agent-hq/preserve")" = keep
test "$(git -C "$(dirname "$cli")" rev-parse HEAD)" = "$(git rev-parse HEAD)"
