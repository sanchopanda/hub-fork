#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

: "${FORK_STATE:=$HOME/.hub-fork}"
: "${FORK_CONFIG:=$HOME/.config/hub-fork}"
: "${FORK_WEB_PORT:=8801}"
: "${FORK_FILES_PORT:=8802}"
: "${FORK_PYTHON:=python3.12}"
: "${FORK_CODEX_BIN:=$HOME/.local/bin/codex}"
: "${FORK_LIVE_STATE:=$HOME/.hub-personal}"
: "${FORK_LIVE_CONFIG:=$HOME/.config/hub-personal}"

if ! command -v sandbox-exec >/dev/null 2>&1; then
    echo "fork_up.sh: sandbox-exec not found — refusing to start the copy without the macOS write-guard sandbox." >&2
    exit 1
fi

for live_dir in "$FORK_LIVE_STATE" "$FORK_LIVE_CONFIG"; do
    if [ ! -d "$live_dir" ]; then
        echo "fork_up.sh: live folder does not exist: $live_dir — refusing to start with an unresolvable guard path." >&2
        exit 1
    fi
done

LIVE_STATE_REAL="$("$FORK_PYTHON" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$FORK_LIVE_STATE")"
LIVE_CONFIG_REAL="$("$FORK_PYTHON" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$FORK_LIVE_CONFIG")"

mkdir -p "$FORK_STATE/logs" "$FORK_CONFIG"

export HUB_STATE_DIR="$FORK_STATE"
export HUB_CONFIG_DIR="$FORK_CONFIG"
export HUB_WEB_PORT="$FORK_WEB_PORT"
export HUB_FILES_PORT="$FORK_FILES_PORT"
export HUB_CODEX=1
export HUB_CODEX_BIN="$FORK_CODEX_BIN"
export HUB_NO_SYSTEM_AGENTS=1
export HUB_NO_OFFICIAL_MARKETPLACE=1
export HUB_NO_REPORT=1
export HUB_NO_STATS=1

PROFILE="(version 1)(allow default)(deny file-write* (subpath \"$LIVE_STATE_REAL\") (subpath \"$LIVE_CONFIG_REAL\"))"

exec sandbox-exec -p "$PROFILE" "$FORK_PYTHON" "$REPO/bin/hub-up" --only hubd,web,files,scheduler "$@"
