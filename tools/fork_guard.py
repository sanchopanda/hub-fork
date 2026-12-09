"""The write guard of a fork copy: the macOS sandbox profile `tools/fork_up.sh` starts the copy under.

The copy must not touch the owner's world (design 8.2, criterion 2): not the personal hub's folders and not the owner's files
and repositories (incident 08.12: a session of the copy wrote a real file into the owner's storage folder). So writes under the
home folder are refused except where a copy and the engines it drives have to write: the copy's own state and settings, each
engine's own folders (sign-in refresh, conversations, caches), the temporary folders. The personal hub's folders stay denied
even where they sit under an allowed one. Reads are not limited. A path under the home folder that is not listed is read-only
to the copy: add it to FORK_WRITE_ALLOW (colon-separated) to open it on purpose.

    python3 tools/fork_guard.py <state> <config> <live state> <live config>     # prints the profile
"""
import os
import re
import sys

# under the home folder, the only things the copy writes (owner's word 08.12: nothing outside the copy but what the engines'
# own sign-ins need): codex's sign-in file (the copy's codex-home/auth.json links to it), agy's and opencode's own folders,
# caches, the shell's session files. Claude's sign-in is the copy's setting `claude_config_dir` (tools/fork_claude_dir.py):
# that one folder is opened; with the setting empty — the machine's own (~/.claude and ~/.claude.json with its neighbours)
CLAUDE_DEFAULT = (".claude",)
HOME_ALLOW = (".codex/auth.json", ".codex/auth.json.lock", ".gemini",
              ".opencode", ".config/opencode", ".local/share/opencode", ".local/state/opencode", ".cache", ".npm",
              "Library/Caches", "Library/Logs", ".zsh_sessions", ".zsh_history")
HOME_PREFIX = (".claude.json",)   # and its neighbours: `.claude.json.backup`, `.lock`, the temporary file of an atomic write
TEMP = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders", "/dev")


def quote(path):
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def profile(home, state, config, live_state, live_config, extra=(), temp=TEMP, claude_dir=""):
    """The SBPL text. Later rules win: the broad denial first, the allowances after it, the personal hub's denial last.
    claude_dir: the Claude sign-in folder to open ("" — the machine's own sign-in)."""
    real = os.path.realpath
    claude = [real(claude_dir)] if claude_dir else [os.path.join(real(home), p) for p in CLAUDE_DEFAULT]
    allow = [real(state), real(config), *temp, *(os.path.join(real(home), p) for p in HOME_ALLOW), *claude, *map(real, extra)]
    lines = ["(version 1)", "(allow default)", f"(deny file-write* (subpath {quote(real(home))}))"]
    lines += [f"(allow file-write* (subpath {quote(p)}) (literal {quote(p)}))" for p in allow]
    if not claude_dir:
        lines += [f'(allow file-write* (regex #"^{re.escape(os.path.join(real(home), p))}(\\.[^/]+)?$"))' for p in HOME_PREFIX]
    lines.append(f"(deny file-write* (subpath {quote(real(live_state))}) (subpath {quote(real(live_config))}))")
    return "\n".join(lines)


def main(argv):
    if len(argv) != 4:
        print(__doc__)
        return 2
    extra = [p for p in os.environ.get("FORK_WRITE_ALLOW", "").split(":") if p]
    print(profile(os.path.expanduser("~"), *argv, extra=extra, claude_dir=os.environ.get("FORK_CLAUDE_OPEN", "")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
