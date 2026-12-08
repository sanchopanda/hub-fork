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
import sys

# under the home folder, what the copy and its engines write (claude, codex, agy, opencode and the tools they start)
HOME_ALLOW = (".claude", ".claude-work", ".claude.json", ".claude.json.lock", ".codex", ".gemini", ".opencode", ".cache", ".npm",
              ".config", ".local", ".zsh_sessions", ".zsh_history", ".gitconfig.lock", "Library")
TEMP = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders", "/dev")


def quote(path):
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def profile(home, state, config, live_state, live_config, extra=(), temp=TEMP):
    """The SBPL text. Later rules win: the broad denial first, the allowances after it, the personal hub's denial last."""
    real = os.path.realpath
    allow = [real(state), real(config), *temp, *(os.path.join(real(home), p) for p in HOME_ALLOW), *map(real, extra)]
    lines = ["(version 1)", "(allow default)", f"(deny file-write* (subpath {quote(real(home))}))"]
    lines += [f"(allow file-write* (subpath {quote(p)}) (literal {quote(p)}))" for p in allow]
    lines.append(f"(deny file-write* (subpath {quote(real(live_state))}) (subpath {quote(real(live_config))}))")
    return "\n".join(lines)


def main(argv):
    if len(argv) != 4:
        print(__doc__)
        return 2
    extra = [p for p in os.environ.get("FORK_WRITE_ALLOW", "").split(":") if p]
    print(profile(os.path.expanduser("~"), *argv, extra=extra))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
