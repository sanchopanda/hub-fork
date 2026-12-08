#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

: "${FORK_STATE:=$HOME/.hub-fork}"
: "${FORK_CONFIG:=$HOME/.config/hub-fork}"
: "${FORK_WEB_PORT:=8801}"
: "${FORK_FILES_PORT:=8802}"
: "${FORK_PYTHON:=python3.12}"
# Claude Code's sign-in of the copy (optional): a command that prints an OAuth token, e.g. the work hub's pool token
# (`hub-part conduit token`). It runs here, its output goes into CLAUDE_CODE_OAUTH_TOKEN of the copy only, and is never
# printed, logged or written to a file. Without it the copy's Claude sessions use the machine's own `claude` sign-in.
: "${FORK_CLAUDE_TOKEN_CMD:=}"
: "${FORK_LIVE_STATE:=$HOME/.hub-personal}"
: "${FORK_LIVE_CONFIG:=$HOME/.config/hub-personal}"

# The copy needs a codex binary that honours its own CODEX_HOME. A wrapper that pins CODEX_HOME (the machine's own
# ~/.local/bin/codex does) would send the copy to the personal sign-in, so the first real binary wins and a wrapper is refused.
is_wrapper() { head -c 2 "$1" | grep -q '^#!' && grep -q 'CODEX_HOME=' "$1"; }
if [ -z "${FORK_CODEX_BIN:-}" ]; then
    for cand in /opt/homebrew/bin/codex /usr/local/bin/codex "$HOME/.local/bin/codex"; do
        if [ -x "$cand" ] && ! is_wrapper "$cand"; then
            FORK_CODEX_BIN="$cand"
            break
        fi
    done
fi
if [ -z "${FORK_CODEX_BIN:-}" ] || is_wrapper "$FORK_CODEX_BIN"; then
    echo "fork_up.sh: no codex binary that leaves CODEX_HOME alone (a wrapper that sets CODEX_HOME would use the personal sign-in) — set FORK_CODEX_BIN to the real binary." >&2
    exit 1
fi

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
# The copy's Codex sign-in is a symlink to the machine's ~/.codex/auth.json (one file, as in the personal hub): no login step.
"$FORK_PYTHON" "$REPO/tools/fork_codex_link.py" "$FORK_STATE" >&2

# The copy is its own hub: nothing that names the calling session (or the hub that runs it) may leak in. A leaked
# HUB_TREE would let the caller's hub kill the copy when that session ends; a leaked HUB_SESSION makes commands speak as it.
unset HUB_SESSION HUB_TREE HUB_AGENT_FILE HUB_ACCOUNT HUB_UP_CORE HUB_UP_CHILD HUB_NESTED_FLAGS HUB_NESTED_DENY \
      HUB_SERVICE_INTERACTIVE

if [ -n "$FORK_CLAUDE_TOKEN_CMD" ]; then
    CLAUDE_TOKEN="$(bash -c "$FORK_CLAUDE_TOKEN_CMD" 2>/dev/null </dev/null || true)"
    if [ -z "$CLAUDE_TOKEN" ]; then
        echo "fork_up.sh: FORK_CLAUDE_TOKEN_CMD printed no token — the copy starts without a Claude token (its Claude sessions will say 'Not logged in')." >&2
    else
        echo "fork_up.sh: Claude token for the copy: ${#CLAUDE_TOKEN} characters" >&2
        export CLAUDE_CODE_OAUTH_TOKEN="$CLAUDE_TOKEN"
    fi
    unset CLAUDE_TOKEN
fi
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
