# -*- coding: utf-8 -*-
"""DB-8: the price (€140) is shown to the client only on the quote screen.

Everything else the bot says to the client (offer, answers to «сколько стоит», confirm step,
thanks, terms, discount handoff, quote_shown reminder, AI prompt) must not name the price.
Logic that needs the price (Sheets, lead cards, admin card) is not touched."""
import re
import unittest

from test_autonomy import Base
from test_ads_start_help import m
import docubridge_helpers as hp
import docubridge_keyboards as kbd
import docubridge_quote_texts as qt
import docubridge_runtime as rt
import docubridge_texts as tx

PRICE_RE = re.compile(r"€|\b140\b|евро|євро", re.I)
DATA = {"role": "sender", "from_country": "Украина", "to_country": "Беларусь", "doc_type": "Доверенность",
        "weight_grams": 100, "pages_a4": 3, "name": "Ирина", "phone": "0671234567"}


class TestPriceOnlyInQuote(Base):
    def assertNoPrice(self, text, where):
        self.assertIsNone(PRICE_RE.search(text or ""), f"price shown in {where}: {text!r}")

    def test_quote_screen_still_shows_price(self):
        self.assertIn("Стоимость: 140 евро за конверт до 500 г", kbd.format_quote_message(DATA))
        self.assertIn("Вартість: 140 євро за конверт до 500 г", kbd.format_quote_message(DATA, "uk"))

    def test_offer_and_price_questions_have_no_price(self):
        h = __import__("test_ads_start_help").h
        from test_ads_start_help import msg
        h.start(msg("/start ua_ru"))
        self.assertNoPrice(self.texts(), "offer")
        self.assertIn("конверте до 500 г", self.texts())
        self.sent.clear()
        h.any_text(msg("а сколько стоит?"))
        self.assertNoPrice(self.texts(), "price question on offer")
        self.assertIn("стоимость бот покажет в расчёте", self.texts())

    def test_confirm_summary_has_no_price(self):
        t = kbd.format_confirm_summary(DATA)
        self.assertNoPrice(t, "confirm summary")
        self.assertIn("Срок:", t)

    def test_thanks_and_terms_have_no_price(self):
        self.order()
        msgs = self.client_msgs()
        joined = "\n".join(msgs)
        self.assertIn("Заявка оформлена", joined)
        for t in msgs:
            if "Предварительный расчёт" in t:
                continue          # the quote screen itself
            self.assertNoPrice(t, "after-order message")

    def test_overweight_thanks_and_terms_have_no_price_line(self):
        self.to_quote()
        self.say(m.BTN_APPLY, "Киев", "Минск", "✅ Ірина Коваль", "067 123 45 67")
        self.confirm()
        for t in self.client_msgs():
            if "Предварительный расчёт" in t:
                continue
            self.assertNoPrice(t, "after-order message")

    def test_discount_handoff_has_no_price(self):
        for lang in ("ru", "uk"):
            self.assertNoPrice(tx.T["ho_discount"][lang], f"ho_discount {lang}")
        self.assertNotIn("{price}", tx.T["ho_discount"]["ru"])

    def test_quote_reminder_has_no_price(self):
        for lang in ("ru", "uk"):
            self.assertNoPrice(qt.reminder_text("quote_shown", lang, {}), f"reminder {lang}")
        self.assertEqual(qt.REMINDER_QUOTE["ru"],
                         "Расчёт сохранён. Оформить заявку можно за минуту. "
                         "Если что-то непонятно, нажмите «Есть вопрос» — ответим в течение дня.")
        self.assertEqual(qt.REMINDER_QUOTE["uk"],
                         "Розрахунок збережено. Оформити заявку можна за хвилину. "
                         "Якщо щось незрозуміло, натисніть «Есть вопрос» — відповімо протягом дня.")

    def test_ai_prompt_has_no_price(self):
        self.assertNoPrice(rt.AI_SYSTEM_PROMPT, "AI prompt")

    def test_templates_after_order_have_no_price(self):
        for key in ("thanks", "terms"):
            for lang in ("ru", "uk"):
                self.assertNotIn("€", tx.T[key][lang])
                self.assertNotIn("price", tx.T[key][lang])
        for key in ("price", "price_short"):
            self.assertNotIn(key, tx.T)


if __name__ == "__main__":
    unittest.main()
