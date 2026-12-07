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

exec "$FORK_PYTHON" "$REPO/bin/hub" "$@"
