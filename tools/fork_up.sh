#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

: "${FORK_STATE:=$HOME/.hub-fork}"
: "${FORK_CONFIG:=$FORK_STATE/config}"   # inside the copy: nothing of it in the machine's ~/.config (its registry of hubs too)
: "${FORK_WEB_PORT:=8801}"
: "${FORK_FILES_PORT:=8802}"
: "${FORK_PYTHON:=python3.12}"
# The copy's Claude sign-in folder is a setting of the copy (hub.json `claude_config_dir`, Settings → Sessions); empty — the
# machine's own sign-in, as its Codex runs on the machine's Codex one. FORK_CLAUDE_CONFIG_DIR is only the first value: it
# goes into the settings when the key is not there yet. The sandbox below is opened for that one folder (a different one set
# later on the page needs the copy restarted; the page says so).
: "${FORK_CLAUDE_CONFIG_DIR:=}"
: "${FORK_LIVE_STATE:=$HOME/.hub-personal}"
: "${FORK_LIVE_CONFIG:=$HOME/.config/hub-personal}"

# Codex: the core finds an installed one itself (core/enginecatalog.binary, no HUB_CODEX=1) and passes by a wrapper that pins
# CODEX_HOME (the machine's own ~/.local/bin/codex does: it would send the copy to the personal sign-in). Here the first real
# binary is named to it as HUB_CODEX_BIN; none — Codex is "not installed" on the copy's page, the copy comes up all the same.
is_wrapper() { head -c 2 "$1" | grep -q '^#!' && grep -q 'CODEX_HOME=' "$1"; }
if [ -z "${FORK_CODEX_BIN:-}" ]; then
    for cand in /opt/homebrew/bin/codex /usr/local/bin/codex "$HOME/.local/bin/codex"; do
        if [ -x "$cand" ] && ! is_wrapper "$cand"; then
            FORK_CODEX_BIN="$cand"
            break
        fi
    done
fi
if [ -n "${FORK_CODEX_BIN:-}" ] && is_wrapper "$FORK_CODEX_BIN"; then
    echo "fork_up.sh: $FORK_CODEX_BIN sets CODEX_HOME (it would use the personal sign-in) — not used; set FORK_CODEX_BIN to the real binary." >&2
    FORK_CODEX_BIN=""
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

# the calling session's own Claude token and folder must not become the copy's sign-in (a session of the working hub has
# CLAUDE_CONFIG_DIR of the working hub's folder): the copy's Claude sessions get the folder of the setting at every launch
unset CLAUDE_CODE_OAUTH_TOKEN FORK_SECRET_DONE CLAUDE_CONFIG_DIR HUB_CONFIG
FORK_CLAUDE_OPEN="$(FORK_CLAUDE_CONFIG_DIR="$FORK_CLAUDE_CONFIG_DIR" "$FORK_PYTHON" "$REPO/tools/fork_claude_dir.py" "$FORK_CONFIG")"
export FORK_CLAUDE_OPEN
# the copy shares nothing with the machine's other hubs: it neither reads their registry nor lists or changes them (core/instance.isolated)
export HUB_ISOLATED=1
export HUB_FORK_CLAUDE_OPEN="${FORK_CLAUDE_OPEN:-@default}"   # the page compares the setting with it
export HUB_STATE_DIR="$FORK_STATE"
export HUB_CONFIG_DIR="$FORK_CONFIG"
export HUB_WEB_PORT="$FORK_WEB_PORT"
export HUB_FILES_PORT="$FORK_FILES_PORT"
[ -n "${FORK_CODEX_BIN:-}" ] && export HUB_CODEX_BIN="$FORK_CODEX_BIN"
export HUB_NO_SYSTEM_AGENTS=1
export HUB_NO_OFFICIAL_MARKETPLACE=1
export HUB_NO_REPORT=1
export HUB_NO_STATS=1

# writes under the home folder are refused except for the copy and its engines (tools/fork_guard.py); the personal hub stays denied
PROFILE="$("$FORK_PYTHON" "$REPO/tools/fork_guard.py" "$FORK_STATE" "$FORK_CONFIG" "$FORK_LIVE_STATE" "$FORK_LIVE_CONFIG")"

if [ -n "${FORK_UP_DRY_RUN:-}" ]; then   # tests: what the copy would get, not started
    dry_token="${CLAUDE_CODE_OAUTH_TOKEN:-}"
    echo "token_length=${#dry_token} config=${CLAUDE_CONFIG_DIR:-} open=${FORK_CLAUDE_OPEN} isolated=${HUB_ISOLATED}"
    exit 0
fi

exec sandbox-exec -p "$PROFILE" "$FORK_PYTHON" "$REPO/bin/hub-up" --only hubd,web,files,scheduler "$@"
