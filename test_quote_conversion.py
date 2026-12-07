# -*- coding: utf-8 -*-
"""Quote message (price line, closing paragraph, inline buttons) and reminders
(short text + buttons, quiet hours Europe/Kyiv, RU/UA)."""
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest import mock

from test_ads_start_help import Base, msg, CHAT, m, h, fun
import docubridge_clang as clang
import docubridge_keyboards as kbd
import docubridge_quote_texts as qt
import docubridge_reminders as rem

UTC = timezone.utc
DATA = {"role": "sender", "from_country": "Украина", "to_country": "Россия", "doc_type": "Доверенность",
        "weight_grams": 100, "pages_a4": 3}

RU_PRICE = "Стоимость: 140 евро за конверт до 500 г, независимо от количества листов."
UK_PRICE = "Вартість: 140 євро за конверт до 500 г, незалежно від кількості аркушів."
RU_CLOSING = ("Цена зависит от веса конверта. Чтобы оформить, нажмите кнопку ниже: "
              "спросим города, имя и телефон, это около минуты.")
UK_CLOSING = ("Ціна залежить від ваги конверта. Щоб оформити, натисніть кнопку нижче: "
              "запитаємо міста, ім'я та телефон, це близько хвилини.")
RU_REMIND_QUOTE = ("Расчёт сохранён: 140 евро за конверт до 500 г. Оформить заявку можно за минуту. "
                   "Если что-то непонятно, нажмите «Есть вопрос» — ответим в течение дня.")
UK_REMIND_QUOTE = ("Розрахунок збережено: 140 євро за конверт до 500 г. Оформити заявку можна за хвилину. "
                   "Якщо щось незрозуміло, натисніть «Є питання» — відповімо протягом дня.")


def cbs(markup):
    return [b.callback_data for row in markup.keyboard for b in row]


def labels(markup):
    return [b.text for row in markup.keyboard for b in row]


class TestQuoteText(unittest.TestCase):
    def test_ru_price_line_and_closing_paragraph_verbatim(self):
        t = kbd.format_quote_message(DATA)
        self.assertIn(RU_PRICE, t)
        self.assertTrue(t.endswith(RU_CLOSING))
        self.assertNotIn("Ориентировочная стоимость: €", t)
        self.assertNotIn("Цена от городов не зависит", t)
        for word in ("оплат", "предоплат"):
            self.assertNotIn(word, t.lower())

    def test_uk_version(self):
        t = kbd.format_quote_message(DATA, "uk")
        self.assertIn(UK_PRICE, t)
        self.assertTrue(t.endswith(UK_CLOSING))
        self.assertIn("Україна → Росія", t)
        self.assertNotIn("Стоимость", t)

    def test_numbers_come_from_constants_not_text(self):
        with mock.patch.object(qt, "ENVELOPE_MAX_G", 400), mock.patch.object(
                kbd, "compute_quote", return_value={"price_eur": 150, "eta_working": "10–14", "notes": None}):
            self.assertIn("Стоимость: 150 евро за конверт до 400 г, независимо от количества листов.",
                          kbd.format_quote_message(DATA))
            self.assertIn("Вартість: 150 євро за конверт до 400 г, незалежно від кількості аркушів.",
                          kbd.format_quote_message(DATA, "uk"))

    def test_over_half_kilo_branch_unchanged(self):
        heavy = dict(DATA, weight_grams=800)
        t = kbd.format_quote_message(heavy)
        self.assertIn("Ориентировочная стоимость: по согласованию", t)
        self.assertIn("Примечание: вес > 0,5 кг — стоимость по согласованию", t)
        self.assertNotIn("140 евро", t)
        self.assertIn("за домовленістю", kbd.format_quote_message(heavy, "uk"))

    def test_first_sentence_is_a_separate_constant(self):
        self.assertEqual(qt.QUOTE_PRICE_BASIS["ru"], "Цена зависит от веса конверта.")
        self.assertEqual(qt.QUOTE_PRICE_BASIS["uk"], "Ціна залежить від ваги конверта.")
        with mock.patch.dict(qt.QUOTE_PRICE_BASIS, {"ru": "Тариф единый."}):
            t = kbd.format_quote_message(DATA)
        self.assertTrue(t.endswith("Тариф единый. Чтобы оформить, нажмите кнопку ниже: "
                                   "спросим города, имя и телефон, это около минуты."))

    def test_inline_keyboard(self):
        ru, uk = kbd.quote_inline_keyboard("ru"), kbd.quote_inline_keyboard("uk")
        self.assertEqual(labels(ru)[:2], ["✅ Оформить заявку", "💬 Спросить менеджера"])
        self.assertEqual(cbs(ru), list(qt.QUOTE_CALLBACKS))
        self.assertEqual(cbs(uk), list(qt.QUOTE_CALLBACKS))
        self.assertEqual(labels(uk)[:2], ["✅ Оформити заявку", "💬 Запитати менеджера"])


class QuoteBase(Base):
    def setUp(self):
        mp = mock.patch.dict(sys.modules, {"docubridge_lang": None})   # language_code path only (PR #16 absent)
        mp.start(); self.addCleanup(mp.stop)
        clang._mem.clear()
        fun._recent_presses.clear()
        super().setUp()
        self.answers = []
        p = mock.patch.object(m.bot, "answer_callback_query",
                              side_effect=lambda cid, text=None, **kw: self.answers.append(text))
        p.start(); self.patches.append(p)

    def to_quote(self, uk=False):
        if uk:
            clang._mem[CHAT] = "uk"
        h.start(msg("/start ua_ru"))
        for t in (m.BTN_CALC, "Доверенность", "до 100 г"):
            h.any_text(msg(t))
        self.assertEqual(self.states[CHAT][0], "quote_shown")
        return len(self.sent)          # message_id of the quote message (stub numbering)

    def press(self, data, message_id=None):
        mid = message_id or len(self.sent)
        call = NS(id="c1", data=data, message=NS(chat=NS(id=CHAT, type="private"), message_id=mid),
                  from_user=NS(id=CHAT))
        fun.quote_cb(call) if data in qt.QUOTE_CALLBACKS else (
            fun.reminder_go_cb(call) if data.startswith(qt.REMIND_CB_GO) else fun.reminder_ask_cb(call))
        return call


class TestQuoteButtons(QuoteBase):
    def test_quote_sent_with_inline_buttons_only(self):
        self.to_quote()
        text, markup = self.sent[-1]
        self.assertIn(RU_PRICE, text)
        self.assertEqual(cbs(markup), list(qt.QUOTE_CALLBACKS))

    def test_uk_client_gets_uk_quote_and_buttons(self):
        self.to_quote(uk=True)
        text, markup = self.sent[-1]
        self.assertIn(UK_PRICE, text); self.assertTrue(text.endswith(UK_CLOSING))
        self.assertEqual(labels(markup)[0], "✅ Оформити заявку")

    def test_apply_button_equals_typed_button(self):
        self.to_quote()
        self.press(qt.QUOTE_CB_APPLY)
        via_button = (self.states[CHAT][0], self.sent[-1][0])
        self.states.clear(); self.sent.clear()
        self.to_quote(); h.any_text(msg(m.BTN_APPLY))
        self.assertEqual(via_button, (self.states[CHAT][0], self.sent[-1][0]))
        self.assertEqual(via_button[0], "ask_from_city")

    def test_manager_button_equals_typed_button(self):
        self.to_quote()
        self.press(qt.QUOTE_CB_MANAGER)
        self.assertEqual(self.states[CHAT][0], "quote_shown")                 # state kept
        self.assertIn("Менеджер:", self.sent[-1][0]); self.assertIn(RU_PRICE, self.sent[-1][0])
        via_button = self.sent[-1][0]
        self.sent.clear(); fun._recent_presses.clear()
        h.any_text(msg(m.MENU_MANAGER))
        self.assertEqual(via_button, self.sent[-1][0])

    def test_uk_manager_prefix(self):
        self.to_quote(uk=True)
        self.press(qt.QUOTE_CB_MANAGER)
        self.assertIn("напишіть у будь-який момент", self.sent[-1][0])
        self.assertNotIn("напишите в любой момент", self.sent[-1][0])

    def test_back_and_menu_buttons(self):
        self.to_quote(); self.press(qt.QUOTE_CB_BACK)
        self.assertEqual(self.states[CHAT][0], "ask_volume")
        self.sent.clear(); self.to_quote(); self.press(qt.QUOTE_CB_MENU)
        self.assertEqual(self.states[CHAT][0], "greeting")

    def test_old_reply_buttons_and_typed_text_still_work(self):
        self.to_quote(); h.any_text(msg("оформить"))
        self.assertEqual(self.states[CHAT][0], "ask_from_city")
        self.to_quote(); h.any_text(msg(m.BTN_BACK))
        self.assertEqual(self.states[CHAT][0], "ask_volume")
        self.to_quote(); self.sent.clear(); h.any_text(msg("что-то непонятное"))
        self.assertEqual(self.states[CHAT][0], "quote_shown")
        self.assertIn("Нажмите «Оформить заявку»", self.sent[-1][0])

    def test_pressed_message_loses_its_buttons(self):
        mid = self.to_quote()
        self.press(qt.QUOTE_CB_APPLY, mid)
        self.assertIsNone(self.sent[mid - 1][1])

    def test_stale_press_is_safe_and_makes_no_duplicates(self):
        mid = self.to_quote()
        self.press(qt.QUOTE_CB_APPLY, mid)
        self.assertEqual(self.states[CHAT][0], "ask_from_city")
        n_sent, state = len(self.sent), self.states[CHAT]
        for action in qt.QUOTE_CALLBACKS:                              # old buttons, client already moved on
            self.press(action, mid)
        self.assertEqual(self.states[CHAT], state)
        self.assertEqual(len(self.sent), n_sent)
        self.assertEqual(self.answers[-1], "Эта кнопка уже неактуальна.")

    def test_stale_press_uk_text_and_no_state(self):
        clang._mem[CHAT] = "uk"
        self.states[CHAT] = ("completed", {"ticket": "DB1"})
        self.press(qt.QUOTE_CB_APPLY, 1)
        self.assertEqual(self.answers[-1], "Ця кнопка вже неактуальна.")
        self.assertEqual(self.states[CHAT], ("completed", {"ticket": "DB1"}))

    def test_double_tap_on_manager_sends_once(self):
        mid = self.to_quote()
        self.press(qt.QUOTE_CB_MANAGER, mid)
        n = len(self.sent)
        self.press(qt.QUOTE_CB_MANAGER, mid)
        self.assertEqual(len(self.sent), n)

    def test_group_chat_press_ignored(self):
        self.to_quote(); n = len(self.sent)
        call = NS(id="c", data=qt.QUOTE_CB_APPLY, message=NS(chat=NS(id=-5, type="supergroup"), message_id=1))
        fun.quote_cb(call)
        self.assertEqual(len(self.sent), n); self.assertEqual(self.states[CHAT][0], "quote_shown")


class TestLanguage(unittest.TestCase):
    def setUp(self):
        mp = mock.patch.dict(sys.modules, {"docubridge_lang": None})
        mp.start(); self.addCleanup(mp.stop)
        clang._mem.clear()

    def test_language_code_mapping(self):
        for code, exp in (("uk", "uk"), ("uk-UA", "uk"), ("ru", "ru"), ("en", "ru"), ("be", "ru"), (None, None), ("", None)):
            self.assertEqual(clang.lang_from_code(code), exp, code)

    def test_note_user_and_default(self):
        self.assertEqual(clang.get_lang(7), "ru")
        clang.note_user(7, NS(language_code="uk"))
        self.assertEqual(clang.get_lang(7), "uk")
        clang.note_user(7, NS(language_code="ru"))
        self.assertEqual(clang.get_lang(7), "ru")
        clang.note_user(8, NS())                                     # no code → nothing stored
        self.assertEqual(clang.get_lang(8), "ru")

    def test_db_write_only_when_language_changes(self):
        with mock.patch.object(clang, "DB_URL", "postgres://x"), mock.patch.object(clang, "_save") as save:
            for _ in range(3):
                clang.note_user(9, NS(language_code="uk"))
            clang.note_user(9, NS(language_code="ru"))
        self.assertEqual([c.args for c in save.call_args_list], [(9, "uk"), (9, "ru")])

    def test_db_fallback_only_when_allowed(self):
        with mock.patch.object(clang, "_db_lang", return_value="uk") as db:
            self.assertEqual(clang.get_lang(11), "ru"); db.assert_not_called()
            self.assertEqual(clang.get_lang(11, allow_db=True), "uk")
            self.assertEqual(clang.get_lang(11), "uk")                # remembered

    def test_pr16_module_wins_when_present(self):
        fake = types.ModuleType("docubridge_lang")
        fake.get_lang = lambda chat_id, user=None, default="ru": "uk" if chat_id == 5 else (
            getattr(user, "language_code", None) or default)
        with mock.patch.dict(sys.modules, {"docubridge_lang": fake}):
            self.assertEqual(clang.get_lang(5), "uk")
            clang.note_user(6, NS(language_code="uk"))
            self.assertEqual(clang.get_lang(6), "uk")                 # language_code passed through
            self.assertEqual(clang.get_lang(7), "ru")

    def test_update_hook_records_language(self):
        upd = NS(message=NS(chat=NS(id=21), from_user=NS(language_code="uk")), edited_message=None, callback_query=None)
        h.note_update_language(upd)
        self.assertEqual(clang.get_lang(21), "uk")
        cq = NS(message=None, edited_message=None,
                callback_query=NS(message=NS(chat=NS(id=22)), from_user=NS(language_code="uk")))
        h.note_update_language(cq)
        self.assertEqual(clang.get_lang(22), "uk")
        h.note_update_language(NS(message=None, edited_message=None, callback_query=None))   # no crash


def kyiv(y, mo, d, hh, mm=0):
    """Kyiv wall time (winter, UTC+2) → aware UTC datetime."""
    return datetime(y, mo, d, hh, mm, tzinfo=UTC) - timedelta(hours=2)


class TestQuietHours(unittest.TestCase):
    def test_send_time_table(self):
        D = (2026, 12, 8)
        cases = [
            (kyiv(*D, 12, 0), kyiv(*D, 12, 0)),                 # day: as is
            (kyiv(*D, 9, 0), kyiv(*D, 9, 0)),                   # 09:00 is not quiet
            (kyiv(*D, 20, 59), kyiv(*D, 20, 59)),
            (kyiv(*D, 21, 0), kyiv(2026, 12, 9, 10, 0)),        # evening → next day 10:00
            (kyiv(*D, 23, 30), kyiv(2026, 12, 9, 10, 0)),
            (kyiv(*D, 2, 0), kyiv(*D, 10, 0)),                  # night → same day 10:00
            (kyiv(*D, 8, 59), kyiv(*D, 10, 0)),
        ]
        for due, exp in cases:
            self.assertEqual(rem.reminder_send_time(due), exp, due)

    def test_summer_time_uses_kyiv_offset(self):
        due = datetime(2026, 7, 8, 18, 30, tzinfo=UTC)          # 21:30 Kyiv (UTC+3)
        self.assertEqual(rem.reminder_send_time(due), datetime(2026, 7, 9, 7, 0, tzinfo=UTC))

    def test_deferred_reminder_never_outlives_the_48h_window(self):
        start = kyiv(2026, 12, 8, 0, 0)
        for minute in range(0, 24 * 60, 7):
            updated = start + timedelta(minutes=minute)
            due = updated + timedelta(minutes=rem.REMIND_AFTER_MIN)
            wait = rem.reminder_send_time(due) - updated
            self.assertLess(wait, timedelta(hours=rem.REMIND_MAX_AGE_H - 24), updated)

    def test_nothing_is_sent_or_claimed_at_night(self):
        for hh in (21, 23, 3, 8):
            with mock.patch.object(rem, "find_reminder_candidates") as f, \
                    mock.patch.object(rem, "claim_reminder") as c:
                self.assertEqual(rem.run_reminders_once(kyiv(2026, 12, 8, hh, 30)), 0)
            f.assert_not_called(); c.assert_not_called()

    def run_at(self, now, updated):
        rows = [{"chat_id": 11, "state": "quote_shown", "data": {}, "updated_at": updated}]
        with mock.patch.object(rem, "find_reminder_candidates", return_value=rows), \
                mock.patch.object(rem, "claim_reminder", return_value=True) as c, \
                mock.patch.object(rem, "send_reminder") as send, mock.patch.object(rem, "ADMIN_CHAT_ID", 0):
            n = rem.run_reminders_once(now)
        return n, c.call_count, send.call_count

    def test_night_due_reminder_waits_for_ten_then_goes_out(self):
        updated = kyiv(2026, 12, 8, 22, 0)                      # due 23:30 → 10:00 next day
        self.assertEqual(self.run_at(kyiv(2026, 12, 9, 9, 30), updated), (0, 0, 0))   # 09:30: still waiting, not claimed
        self.assertEqual(self.run_at(kyiv(2026, 12, 9, 10, 0), updated), (1, 1, 1))
        self.assertEqual(self.run_at(kyiv(2026, 12, 9, 15, 0), updated), (1, 1, 1))   # a late tick is fine

    def test_daytime_due_reminder_goes_out_immediately(self):
        updated = kyiv(2026, 12, 8, 11, 0)
        self.assertEqual(self.run_at(kyiv(2026, 12, 8, 12, 31), updated), (1, 1, 1))

    def test_due_before_21_but_tick_after_21_is_deferred(self):
        updated = kyiv(2026, 12, 8, 19, 20)                     # due 20:50
        self.assertEqual(self.run_at(kyiv(2026, 12, 8, 21, 5), updated), (0, 0, 0))
        self.assertEqual(self.run_at(kyiv(2026, 12, 9, 10, 5), updated), (1, 1, 1))

    def test_claim_still_guards_duplicates(self):
        rows = [{"chat_id": 11, "state": "quote_shown", "data": {}}]
        with mock.patch.object(rem, "find_reminder_candidates", return_value=rows), \
                mock.patch.object(rem, "claim_reminder", return_value=False), \
                mock.patch.object(rem, "send_reminder") as send, mock.patch.object(rem, "ADMIN_CHAT_ID", 0):
            self.assertEqual(rem.run_reminders_once(kyiv(2026, 12, 8, 12, 0)), 0)
        send.assert_not_called()

    def test_query_returns_updated_at(self):
        import docubridge_db_reminders as dbr
        conn = mock.MagicMock(); cur = conn.cursor.return_value; cur.fetchall.return_value = []
        with mock.patch.object(dbr, "DB_URL", "postgres://x"), mock.patch.object(dbr, "get_conn", return_value=conn), \
                mock.patch.object(dbr, "return_conn"):
            dbr.find_reminder_candidates(["x"], 90, 48)
        self.assertIn("us.updated_at", cur.execute.call_args[0][0].split("FROM")[0])


class TestReminderTexts(unittest.TestCase):
    def setUp(self):
        mock.patch.dict(sys.modules, {"docubridge_lang": None}).start()
        clang._mem.clear()
        self.send = mock.patch.object(rem.bot, "send_message").start()
        mock.patch.object(rem, "save_message").start()
        self.addCleanup(mock.patch.stopall)

    def test_quote_shown_text_and_buttons_ru_uk(self):
        rem.send_reminder(11, "quote_shown")
        args, kw = self.send.call_args
        self.assertEqual(args[1], RU_REMIND_QUOTE)
        self.assertEqual(labels(kw["reply_markup"]), ["▶️ Продолжить", "💬 Есть вопрос"])
        self.assertEqual(cbs(kw["reply_markup"]), ["rem:go:quote_shown", "rem:ask:quote_shown"])
        clang._mem[12] = "uk"
        rem.send_reminder(12, "quote_shown")
        args, kw = self.send.call_args
        self.assertEqual(args[1], UK_REMIND_QUOTE)
        self.assertEqual(labels(kw["reply_markup"]), ["▶️ Продовжити", "💬 Є питання"])

    def test_reminder_numbers_from_constants(self):
        with mock.patch.object(qt, "PRICE_ORDINARY_EUR", 150), mock.patch.object(qt, "ENVELOPE_MAX_G", 400):
            rem.send_reminder(11, "quote_shown")
        self.assertIn("150 евро за конверт до 400 г", self.send.call_args[0][1])

    def test_general_text_ru_and_uk(self):
        rem.send_reminder(11, "ask_phone")
        self.assertEqual(self.send.call_args[0][1],
                         "👋 Вы начали оформление доставки документов, но не закончили "
                         "(остановились на шаге «телефон»).\nВсё сохранено — продолжим с того же места?")
        clang._mem[12] = "uk"
        rem.send_reminder(12, "ask_from_city")
        self.assertEqual(self.send.call_args[0][1],
                         "👋 Ви почали оформлення доставки документів, але не завершили "
                         "(зупинилися на кроці «місто відправлення»).\nУсе збережено — продовжимо з того самого місця?")

    def test_uk_language_from_db_when_not_in_memory(self):
        with mock.patch.object(clang, "_db_lang", return_value="uk"):
            rem.send_reminder(13, "route_offer")
        self.assertIn("Ви почали оформлення", self.send.call_args[0][1])

    def test_every_remind_state_has_uk_title(self):
        for st in rem.REMIND_STATES:
            self.assertIn(st, qt.STEP_TITLES_UK)


class TestReminderButtons(QuoteBase):
    def test_continue_resends_the_step_only_on_press(self):
        self.to_quote(); n = len(self.sent)
        self.press("rem:go:quote_shown")
        self.assertEqual(len(self.sent), n + 1)                      # the whole quote again
        self.assertIn(RU_PRICE, self.sent[-1][0])
        self.assertEqual(self.states[CHAT][0], "quote_shown")

    def test_question_goes_to_the_manager_path(self):
        self.to_quote()
        self.press("rem:ask:quote_shown")
        self.assertIn("Менеджер:", self.sent[-1][0])
        self.assertEqual(self.states[CHAT][0], "quote_shown")

    def test_question_on_data_step_and_on_offer(self):
        h.start(msg("/start ua_ru")); h.any_text(msg(m.BTN_CALC))
        self.assertEqual(self.states[CHAT][0], "ask_doc_type")
        self.press("rem:ask:ask_doc_type")
        self.assertIn("Менеджер:", self.sent[-1][0])
        self.sent.clear(); fun._recent_presses.clear()
        h.start(msg("/start ua_ru"))
        self.assertEqual(self.states[CHAT][0], "route_offer")
        self.press("rem:ask:route_offer")
        self.assertIn("Менеджер:", self.sent[-1][0])

    def test_stale_reminder_press_ignored(self):
        self.to_quote(); h.any_text(msg(m.BTN_APPLY))
        self.assertEqual(self.states[CHAT][0], "ask_from_city"); n = len(self.sent)
        self.press("rem:go:quote_shown"); self.press("rem:ask:quote_shown")
        self.assertEqual(len(self.sent), n)
        self.assertEqual(self.states[CHAT][0], "ask_from_city")
        self.assertEqual(self.answers[-1], "Эта кнопка уже неактуальна.")

    def test_unknown_state_in_button_ignored(self):
        self.to_quote(); n = len(self.sent)
        self.press("rem:go:completed")
        self.assertEqual(len(self.sent), n)


if __name__ == "__main__":
    unittest.main()
