"""`hub secret ask <name> --why "…"`: a session lacks a key or a password — the owner types it into a card in the
session's feed, the value goes into the vault, the session gets only the name (core/secretcard.py). This process sends no
value (there is none yet): it reads the vault's metadata as `hub secret list` does — whether the name is there and its
version — so the card can say "replace", and puts the fact secret.asked from its session. The card's number is the
fact's: q<seq>."""
import os
import uuid

from core import coretext, i18n, journal, spool
from modules.secrets import vault

WAIT = 10   # s for the core's decision; not decided by then — the command again tells the number (a second card never opens)
BLOCKED = ("lost", "no_lib", "key_inside")   # no value could be saved: the owner sees to the vault first


def parse(argv):
    """(name, why) — or None when the line is not `ask` as the help has it."""
    if len(argv) != 3 or argv[1] != "--why" or not vault.NAME.match(argv[0]) or not argv[2].strip():
        return None
    return argv[0], argv[2]


def main(argv, session, state):
    """-> exit code; prints the card's number or the reason there is none."""
    got = parse(argv)
    if got is None:
        print(i18n.t("cli.secrets.ask_usage"))
        return 2
    if not session:   # the owner's terminal puts a value in itself; a plugin or a module asks nobody
        print(i18n.t("cli.secrets.ask_session"))
        return 2
    item, why = got
    # "broken" goes on: a sandboxed session may not reach the key store; the page's process writes and says if it cannot
    status = vault.status(state)
    if status in BLOCKED:
        print(i18n.t("cli.secrets.ask_vault", state=status))
        return 2
    try:
        data = {"item": item, "why": why, "exists": item in vault.items(state), "rev": vault.rev(state, item)}
    except vault.Error as e:
        print(i18n.t(e.key, **e.params))
        return 2
    seq, refused = put(state, session, data)
    if refused:
        print(i18n.t("cli.secrets.ask_refused", why=coretext.human(refused)))
        return 2
    print(i18n.t("cli.secrets.ask_spooled", item=item) if seq is None
          else i18n.t("cli.secrets.ask_open", id=f"q{seq}", item=item))
    return 0


def put(state, session, data):
    """The fact secret.asked from the session, and the core's decision: (seq, None) accepted, (seq, why) rejected,
    (None, None) not decided within WAIT."""
    data = {**data, "channel": "session", "owner": False, "sender": session, "req": uuid.uuid4().hex[:12]}
    path = os.path.join(state, "journal.jsonl")
    start = journal.mark(path)
    spool.put(os.path.join(state, "spool"), "secret.asked", session, data, src="session")
    return journal.decided(path, data["req"], WAIT, start=start)
