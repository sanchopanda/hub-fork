"""The secret card in Telegram (modules/telegram/bot.py): the question with its one button "Won't give it" and where to
type the value; a reply to it — words, a file, a voice message — never becomes a message of the journal (Telegram is no
way for a value), the bot says so; a value put in on the page takes the buttons off."""
import tests  # noqa: F401 — do not see the machine's settings
import json
import os
import unittest

from core import journal
from tests import test_telegram

VALUE = "made-up-key-4815162342"


class SecretCardTelegram(unittest.TestCase):
    def setUp(self):
        self.t = test_telegram.TelegramTest("test_history_not_resent_and_owner_message_goes_to_hub")
        self.t.setUp()
        self.addCleanup(self.t.tearDown)
        self.fake, self.bot, self.j = self.t.fake, self.t.bot, self.t.j
        self.j.append("session.requested", "maps", {"session_id": "s", "cwd": "/w", "channel": "cli", "owner": True})
        self.j.append("session.started", "maps", {"session_id": "s"})

    def ask(self):
        ev = self.j.append("secret.asked", "maps", {"item": "gitlab-token", "why": "open a merge request",
                                                    "channel": "session", "owner": False, "sender": "maps"})
        self.bot.tick()
        return ev["seq"]

    def card(self):
        return [b for b in self.fake.sent() if "asks for the secret" in b.get("text", "")][-1]

    def buttons(self, body):
        return [b["text"] for row in (body.get("reply_markup") or {}).get("inline_keyboard") or [] for b in row]

    def card_id(self):
        return next(mid for mid, r in self.bot.st["routes"].items() if r.get("secret"))

    def on_disk(self):
        """Every byte the bot and the journal keep."""
        out = []
        for folder, _, names in os.walk(self.t.dir):
            for name in names:
                with open(os.path.join(folder, name), "rb") as f:
                    out.append(f.read())
        return b"".join(out)

    def test_the_card_has_one_button_and_says_where_to_type_the_value(self):
        self.bot.web_url = lambda: "http://hub.example"
        seq = self.ask()
        card = self.card()
        self.assertEqual(self.buttons(card), ["Won't give it"])
        self.assertIn(f"http://hub.example/#/s/maps/q{seq}", card["text"])
        for edit in self.fake.sent("editMessageText"):
            self.assertNotIn("reply", edit["text"].lower())   # no invitation to answer in words

    def test_without_an_address_the_card_names_the_session_on_the_page(self):
        self.bot.web_url = lambda: None
        self.ask()
        self.assertIn("Open the session maps on the hub page", self.card()["text"])

    def test_a_reply_with_a_value_is_neither_recorded_nor_answers_the_card(self):
        self.ask()
        card = int(self.card_id())
        self.fake.updates = [self.t.msg(VALUE, 500, reply_to=card),
                             self.t.msg("", 501, reply_to=card, document={"file_id": "f", "file_name": "key.txt"},
                                        caption=VALUE),
                             self.t.msg("", 502, reply_to=card, voice={"file_id": "v", "duration": 3})]
        for u in self.fake.updates[1:]:
            del u["message"]["text"]
        self.bot.poll(timeout=0)
        self.assertEqual(self.t.spooled(), [])
        self.assertEqual([m for m, _ in self.fake.calls if m == "getFile"], [])   # nothing downloaded
        refusals = [b for b in self.fake.sent() if "never accepted here" in b.get("text", "")]
        self.assertEqual(len(refusals), 3)
        self.assertNotIn(VALUE, json.dumps(refusals))
        self.assertNotIn(VALUE.encode(), self.on_disk())

    def test_a_reply_to_the_card_s_reminder_is_not_recorded_either(self):
        seq = self.ask()
        self.j.append("timer.fired", f"q:maps:secret:maps:{seq}", {"n": 1})
        self.bot.tick()
        mid, _ = max((int(m), r) for m, r in self.bot.st["routes"].items())
        self.assertIn("Reminder", self.fake.sent()[-1]["text"])
        self.fake.updates = [self.t.msg(VALUE, 500, reply_to=mid)]
        self.bot.poll(timeout=0)
        self.assertEqual(self.t.spooled(), [])
        self.assertNotIn(VALUE.encode(), self.on_disk())

    def test_a_reply_the_bot_fails_on_is_still_not_recorded(self):
        self.ask()
        card = int(self.card_id())
        real = self.bot.words
        self.bot.words = lambda m, text, who: (_ for _ in ()).throw(KeyError("x"))
        self.addCleanup(setattr, self.bot, "words", real)
        self.fake.updates = [self.t.msg(VALUE, 500, reply_to=card)]
        self.bot.poll(timeout=0)
        self.assertEqual(self.t.spooled(), [])
        self.assertNotIn(VALUE.encode(), self.on_disk())

    def test_wont_give_it_answers_the_card(self):
        self.ask()
        data = self.card()["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.t.press(30, data)
        (got,) = self.t.spooled()
        self.assertEqual((got["type"], list(got["data"]["answers"].values())), ("permission.answered", ["Won't give it"]))

    def test_a_value_put_in_on_the_page_takes_the_button_off(self):
        seq = self.ask()
        self.j.append("secret.saved", "maps", {"item": "gitlab-token", "changed": ["new", "value"],
                                               "card": f"secret:maps:{seq}", "session": "maps", "via": "local",
                                               "channel": "web", "owner": True})
        self.bot.tick()
        closed = self.fake.sent("editMessageText")[-1]
        self.assertEqual(closed["reply_markup"], {"inline_keyboard": []})
        self.assertIn("🔑 gitlab-token", closed["text"])
        self.assertEqual([e["type"] for e in journal.read(self.j.path)][-1], "secret.saved")


if __name__ == "__main__":
    unittest.main()
