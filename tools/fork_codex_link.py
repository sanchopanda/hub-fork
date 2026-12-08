"""Give a fork copy the machine's Codex sign-in without copying the token.

The personal hub keeps `codex-home/auth.json` as a symlink to the terminal's `~/.codex/auth.json`: one FILE, so a refreshed
token is written once and no copy goes stale. The fork copy does the same. A refresh token is one-time: a copied file
would be knocked out by the first refresh of the other. The sign-in file is never read or printed here.

    python3 tools/fork_codex_link.py <state dir> [<shared codex home>]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # run as a script from tools/
import platforms  # noqa: E402


def link(state_dir: str, shared_home: str | None = None) -> str:
    """Make <state>/codex-home/auth.json a symlink to <shared>/auth.json; returns what happened:
    "linked", "kept" (the copy already has its own auth.json — left alone), "missing" (no shared sign-in)."""
    shared = os.path.join(shared_home or os.path.join(os.path.expanduser("~"), ".codex"), "auth.json")
    home = os.path.join(state_dir, "codex-home")
    target = os.path.join(home, "auth.json")
    if os.path.lexists(target):
        return "kept"
    if not os.path.isfile(shared):
        return "missing"
    platforms.current.makedirs_private(home)
    os.symlink(shared, target)
    return "linked"


def main(argv: list[str]) -> int:
    if not argv or len(argv) > 2:
        print(__doc__)
        return 2
    print(f"codex sign-in of the copy: {link(*argv)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
