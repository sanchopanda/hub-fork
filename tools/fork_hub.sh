#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

: "${FORK_STATE:=$HOME/.hub-fork}"
: "${FORK_CONFIG:=$FORK_STATE/config}"   # inside the copy: nothing of it in the machine's ~/.config (its registry of hubs too)
: "${FORK_WEB_PORT:=8801}"
: "${FORK_FILES_PORT:=8802}"
: "${FORK_PYTHON:=python3.12}"
: "${FORK_LIVE_STATE:=$HOME/.hub-personal}"
: "${FORK_LIVE_CONFIG:=$HOME/.config/hub-personal}"

# Same rule as fork_up.sh: not a wrapper that pins CODEX_HOME (it would send the copy to the personal sign-in).
is_wrapper() { head -c 2 "$1" | grep -q '^#!' && grep -q 'CODEX_HOME=' "$1"; }
if [ -z "${FORK_CODEX_BIN:-}" ]; then
    for cand in /opt/homebrew/bin/codex /usr/local/bin/codex "$HOME/.local/bin/codex"; do
        if [ -x "$cand" ] && ! is_wrapper "$cand"; then
            FORK_CODEX_BIN="$cand"
            break
        fi
    done
fi

# The copy is its own hub: nothing that names the calling session (or the hub that runs it) may leak in. A leaked
# HUB_TREE would let the caller's hub kill the copy when that session ends; a leaked HUB_SESSION makes commands speak as it.
unset HUB_SESSION HUB_TREE HUB_AGENT_FILE HUB_ACCOUNT HUB_UP_CORE HUB_UP_CHILD HUB_NESTED_FLAGS HUB_NESTED_DENY \
      HUB_OWNER_CLAUDE_CONFIG_DIR HUB_SERVICE_INTERACTIVE CLAUDE_CODE_OAUTH_TOKEN

# the copy shares nothing with the machine's other hubs: it neither reads their registry nor lists or changes them (core/instance.isolated)
export HUB_ISOLATED=1
export HUB_STATE_DIR="$FORK_STATE"
export HUB_CONFIG_DIR="$FORK_CONFIG"
export HUB_WEB_PORT="$FORK_WEB_PORT"
export HUB_FILES_PORT="$FORK_FILES_PORT"
[ -n "${FORK_CODEX_BIN:-}" ] && export HUB_CODEX_BIN="$FORK_CODEX_BIN"   # Codex itself is found by the core when installed
export HUB_NO_SYSTEM_AGENTS=1
export HUB_NO_OFFICIAL_MARKETPLACE=1
export HUB_NO_REPORT=1
export HUB_NO_STATS=1

exec "$FORK_PYTHON" "$REPO/bin/hub" "$@"
