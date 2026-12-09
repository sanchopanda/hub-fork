"""The card for sessions a provider's limit cut, with the other providers as buttons and "Wait for the reset" (design §8.6 rule 9,
criterion 7). The Telegram of the fork copy is off: this is checked with a fake Bot API."""
import tests  # noqa: F401 — don't see the machine's settings
import json
import time
import unittest

from core import journal
from tests import test_telegram as base

OWNER_ID = base.OWNER
NOW = time.time()


class CutCard(unittest.TestCase):
    # the fake Bot API and journal of tests/test_telegram.py (without its tests: they run there)
    tearDown = base.TelegramTest.tearDown
    spooled, msg, ingest = base.TelegramTest.spooled, base.TelegramTest.msg, base.TelegramTest.ingest

    def setUp(self):
        base.TelegramTest.setUp(self)
        self.bot.cut_cards = True

    def cut(self, name="lead", model="agy/gemini-4-neon"):
        j = self.j
        j.append("account.limits", None, {"engine": "codex", "status": "allowed", "windows": {"five_hour": {"used": 0.62, "resets": NOW + 7800}}})
        j.append("limits.read", None, {"provider": "agy", "channel": "core", "error": None, "windows": [
            {"key": "gemini_five_hour", "label": "g", "used": 1.0, "resets": NOW + 5400}]}, src="core")
        j.append("session.requested", name, {"cwd": "/w", "session_id": f"s-{name}", "channel": "cli", "owner": True})
        j.append("session.started", name, {"session_id": f"s-{name}"})
        j.append("session.model_set", name, {"model": model, "channel": "cli", "owner": True})
        j.append("turn.started", name, {"marker": None})
        j.append("turn.result", name, {"text": "Quota exceeded for this model group", "is_error": True, "turns": 1})
        j.append("turn.stopped", name, {})

    def buttons(self):
        sent = [b for b in self.fake.sent() if b.get("reply_markup")]
        self.assertTrue(sent)
        markup = sent[-1]["reply_markup"]
        markup = json.loads(markup) if isinstance(markup, str) else markup
        return sent[-1], [b for row in markup["inline_keyboard"] for b in row]

    def test_one_card_for_the_group_with_the_providers_that_have_room_and_wait(self):
        self.cut()
        self.bot.tick()
        card, buttons = self.buttons()
        self.assertIn("Antigravity", card["text"])
        self.assertIn("lead", card["text"])
        texts = [b["text"] for b in buttons]
        self.assertTrue(any(t.startswith("Codex · 38% left") for t in texts), texts)
        self.assertTrue(any(t.startswith("OpenCode · per token") for t in texts), texts)
        self.assertFalse(any(t.startswith("Antigravity") for t in texts))     # its limit is used up
        self.assertEqual(texts[-1], "Wait for the reset")
        self.bot.tick()
        self.assertEqual(len([b for b in self.fake.sent() if b.get("reply_markup")]), 1)   # once per group

    def test_a_button_is_the_owners_choice_for_the_group(self):
        self.cut()
        self.bot.tick()
        _, buttons = self.buttons()
        codex = next(b for b in buttons if b["text"].startswith("Codex"))
        self.fake.updates = [{"update_id": 9, "callback_query": {"id": "c1", "from": {"id": OWNER_ID}, "data": codex["callback_data"],
                                                                  "message": {"message_id": 1, "chat": {"id": OWNER_ID, "type": "private"}}}}]
        self.bot.spec_wait = 0
        self.bot.poll(timeout=0)
        (ev,) = [e for e in self.spooled() if e["type"] == "cut.decided"]
        self.assertEqual((ev["data"]["choice"], ev["data"]["channel"], ev["data"]["owner"]), ("codex", "telegram", True))
        self.assertNotIn("decisions", ev["data"])        # the questions about pinned executors are the page's only: they wait

    def test_wait_is_a_choice_too(self):
        self.cut()
        self.bot.tick()
        _, buttons = self.buttons()
        wait = buttons[-1]
        self.fake.updates = [{"update_id": 10, "callback_query": {"id": "c2", "from": {"id": OWNER_ID}, "data": wait["callback_data"],
                                                                   "message": {"message_id": 1, "chat": {"id": OWNER_ID, "type": "private"}}}}]
        self.bot.spec_wait = 0
        self.bot.poll(timeout=0)
        (ev,) = [e for e in self.spooled() if e["type"] == "cut.decided"]
        self.assertEqual(ev["data"]["choice"], "wait")

    def test_a_stranger_cannot_press_it(self):
        self.cut()
        self.bot.tick()
        _, buttons = self.buttons()
        self.fake.updates = [{"update_id": 11, "callback_query": {"id": "c3", "from": {"id": 12345}, "data": buttons[0]["callback_data"],
                                                                   "message": {"message_id": 1, "chat": {"id": 12345, "type": "private"}}}}]
        self.bot.poll(timeout=0)
        self.assertEqual([e for e in self.spooled() if e["type"] == "cut.decided"], [])

    def test_no_card_for_a_turn_that_was_not_cut_by_a_limit(self):
        self.j.append("session.requested", "s", {"cwd": "/w", "session_id": "s-s", "channel": "cli", "owner": True})
        self.j.append("session.started", "s", {"session_id": "s-s"})
        self.j.append("turn.started", "s", {"marker": None})
        self.j.append("turn.result", "s", {"text": "done", "is_error": False, "turns": 1})
        self.bot.tick()
        self.assertEqual([b for b in self.fake.sent() if b.get("reply_markup")], [])


if __name__ == "__main__":
    unittest.main()
