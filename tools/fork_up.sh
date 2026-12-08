#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

: "${FORK_STATE:=$HOME/.hub-fork}"
: "${FORK_CONFIG:=$FORK_STATE/config}"   # inside the copy: nothing of it in the machine's ~/.config (its registry of hubs too)
: "${FORK_WEB_PORT:=8801}"
: "${FORK_FILES_PORT:=8802}"
: "${FORK_PYTHON:=python3.12}"
# Claude Code's folder of the copy (optional): set — exported as CLAUDE_CONFIG_DIR of the copy; not set — Claude Code takes
# its usual sign-in. The copy runs on the engines' own sign-ins (claude, codex, agy, opencode), nothing is copied from them.
: "${FORK_CLAUDE_CONFIG_DIR:=}"
# Claude's long-lived token of the owner (`claude setup-token`) is a secret of the hub's vault under this name: when it is
# there, the script runs itself again under `hub secret exec`, which puts it into CLAUDE_CODE_OAUTH_TOKEN of the copy (the
# value is never printed or written anywhere here). Without it Claude is left alone: the copy has no Claude sign-in.
: "${FORK_CLAUDE_SECRET:=fork-claude-token}"
if [ "${FORK_SECRET_DONE:-}" != 1 ] && command -v hub >/dev/null 2>&1 \
        && hub secret list 2>/dev/null | grep -qw -- "$FORK_CLAUDE_SECRET"; then
    FORK_SECRET_DONE=1 exec hub secret exec --env "CLAUDE_CODE_OAUTH_TOKEN=$FORK_CLAUDE_SECRET" -- "$0" "$@"
fi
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

if [ ! -f "$FORK_STATE/journal.jsonl" ]; then
    echo "fork_up.sh: $FORK_STATE is not a copy yet — make one: python3.12 tools/fork_new.py \"$FORK_STATE\" \"$FORK_CONFIG\"" >&2
    exit 1
fi

LIVE_STATE_REAL="$("$FORK_PYTHON" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$FORK_LIVE_STATE")"
LIVE_CONFIG_REAL="$("$FORK_PYTHON" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$FORK_LIVE_CONFIG")"

mkdir -p "$FORK_STATE/logs" "$FORK_CONFIG"
# The copy's Codex sign-in is a symlink to the machine's ~/.codex/auth.json (one file, as in the personal hub): no login step.
"$FORK_PYTHON" "$REPO/tools/fork_codex_link.py" "$FORK_STATE" >&2

# The copy is its own hub: nothing that names the calling session (or the hub that runs it) may leak in. A leaked
# HUB_TREE would let the caller's hub kill the copy when that session ends; a leaked HUB_SESSION makes commands speak as it.
unset HUB_SESSION HUB_TREE HUB_AGENT_FILE HUB_ACCOUNT HUB_UP_CORE HUB_UP_CHILD HUB_NESTED_FLAGS HUB_NESTED_DENY \
      HUB_OWNER_CLAUDE_CONFIG_DIR HUB_SERVICE_INTERACTIVE

# the calling session's own Claude token must not become the copy's sign-in; only the secret above does
if [ "${FORK_SECRET_DONE:-}" != 1 ]; then
    unset CLAUDE_CODE_OAUTH_TOKEN
fi
unset FORK_SECRET_DONE
if [ -n "$FORK_CLAUDE_CONFIG_DIR" ]; then
    export CLAUDE_CONFIG_DIR="$FORK_CLAUDE_CONFIG_DIR"
elif [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then
    # with the token Claude needs a folder of its own to write in, inside the copy (the sandbox allows nothing else)
    mkdir -p "$FORK_STATE/claude-home"
    export CLAUDE_CONFIG_DIR="$FORK_STATE/claude-home"
else
    unset CLAUDE_CONFIG_DIR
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

# writes under the home folder are refused except for the copy and its engines (tools/fork_guard.py); the personal hub stays denied
PROFILE="$("$FORK_PYTHON" "$REPO/tools/fork_guard.py" "$FORK_STATE" "$FORK_CONFIG" "$FORK_LIVE_STATE" "$FORK_LIVE_CONFIG")"

if [ -n "${FORK_UP_DRY_RUN:-}" ]; then   # tests: what the copy would get, not started
    dry_token="${CLAUDE_CODE_OAUTH_TOKEN:-}"
    echo "token_length=${#dry_token} config=${CLAUDE_CONFIG_DIR:-}"
    exit 0
fi

exec sandbox-exec -p "$PROFILE" "$FORK_PYTHON" "$REPO/bin/hub-up" --only hubd,web,files,scheduler "$@"
