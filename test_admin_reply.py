# -*- coding: utf-8 -*-
"""/reply: a manager answers a client through the bot; manager cards show @username and a /reply hint.
Holiday questions get the canned answer without a handoff card."""
import os
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from test_autonomy import Base, GROUP, cb
from test_ads_start_help import CHAT, m, h
from test_funnel_complete import USER
import docubridge_reply as rp
import docubridge_profile as prof
import docubridge_notify as nt
import docubridge_handoff as ho
import docubridge_next_steps as ns
import docubridge_admin as adm
import docubridge_runtime as rt
import docubridge_notify_cfg as ncfg

ADMIN = 361000001
MANAGER = 4242
STRANGER = 9999
CLIENT = 737910532

RU_HOLIDAY = ("Здравствуйте! В праздничные дни наш офис и офисы партнёров не работают. "
              "Движутся только отправления, которые уже выехали из пунктов накопления и сортировки "
              "и ещё не доехали до следующего пункта.")
UK_HOLIDAY = ("Вітаємо! У святкові дні наш офіс і офіси партнерів не працюють. "
              "Рухаються лише відправлення, які вже виїхали з пунктів накопичення та сортування "
              "і ще не доїхали до наступного пункту.")


def gmsg(text, user=ADMIN, chat=None, ctype="private", reply_text=None):
    chat = ADMIN if chat is None else chat
    rt_msg = NS(text=reply_text, caption=None) if reply_text is not None else None
    return NS(text=text, chat=NS(id=chat, type=ctype), from_user=NS(id=user), reply_to_message=rt_msg)


class ReplyBase(Base):
    def setUp(self):
        super().setUp()
        prof._mem.clear()
        import docubridge_config as cfg
        for tgt in (cfg, adm):
            p = mock.patch.object(tgt, "ADMIN_CHAT_ID", str(ADMIN)); p.start(); self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"LEADS_MANAGER_IDS": str(MANAGER)}); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(rp, "save_message"); self.saved = p.start(); self.addCleanup(p.stop)
        m.bot.send_message.reset_mock()

    def to(self, chat):
        return [c.args[1] for c in m.bot.send_message.call_args_list if c.args[0] == chat]


class TestParse(unittest.TestCase):
    def test_simple(self):
        self.assertEqual(rp.parse_reply(gmsg(f"/reply {CLIENT} Здравствуйте!")), (CLIENT, "Здравствуйте!", None))

    def test_multiline_kept_as_written(self):
        cid, text, err = rp.parse_reply(gmsg(f"/reply {CLIENT} Строка 1\nСтрока 2\n\nСтрока 4"))
        self.assertEqual((cid, err), (CLIENT, None))
        self.assertEqual(text, "Строка 1\nСтрока 2\n\nСтрока 4")

    def test_bot_suffix(self):
        self.assertEqual(rp.parse_reply(gmsg(f"/reply@islogix_bot {CLIENT} ok"))[:2], (CLIENT, "ok"))

    def test_bad_args(self):
        self.assertIsNotNone(rp.parse_reply(gmsg("/reply"))[2])
        self.assertIsNotNone(rp.parse_reply(gmsg("/reply abc текст"))[2])
        self.assertIsNotNone(rp.parse_reply(gmsg(f"/reply {CLIENT}"))[2])

    def test_reply_to_card_without_chat_id(self):
        card = f"🙋 Нужен человек: клиент просит человека\nTicket: —\nChat ID: {CLIENT}\nКлиент: @clem_no"
        self.assertEqual(rp.parse_reply(gmsg("/reply Спасибо, ответим завтра", reply_text=card))[:2],
                         (CLIENT, "Спасибо, ответим завтра"))
        self.assertEqual(rp.parse_reply(gmsg(f"/reply {CLIENT} текст", reply_text="Chat ID: 1"))[0], CLIENT)
        self.assertIsNotNone(rp.parse_reply(gmsg("/reply текст", reply_text="без id"))[2])


class TestReplyCommand(ReplyBase):
    def test_success(self):
        rp.reply_cmd(gmsg(f"/reply {CLIENT} Здравствуйте!\nПо праздникам"))
        self.assertEqual(self.to(CLIENT), ["Здравствуйте!\nПо праздникам"])
        self.assertEqual(self.to(ADMIN), [f"✅ Отправлено в {CLIENT}"])
        self.saved.assert_called_once_with(CLIENT, None, "Здравствуйте!\nПо праздникам")
        kw = [c.kwargs for c in m.bot.send_message.call_args_list if c.args[0] == CLIENT][0]
        self.assertNotIn("parse_mode", kw)

    def test_manager_from_group(self):
        rp.reply_cmd(gmsg(f"/reply {CLIENT} ok", user=MANAGER, chat=GROUP, ctype="supergroup"))
        self.assertEqual(self.to(CLIENT), ["ok"])
        self.assertEqual(self.to(GROUP), [f"✅ Отправлено в {CLIENT}"])

    def test_group_gate_allows_reply_only_for_managers(self):
        def upd(user, text="/reply 1 hi"):
            return NS(message=NS(chat=NS(id=GROUP, type="supergroup"), text=text, from_user=NS(id=user)),
                      edited_message=None, callback_query=None, channel_post=None, edited_channel_post=None)
        self.assertIn("reply", nt.GROUP_COMMANDS)
        self.assertTrue(nt.update_allowed(upd(MANAGER)))
        self.assertTrue(nt.update_allowed(upd(ADMIN)))
        self.assertFalse(nt.update_allowed(upd(STRANGER)))

    def test_error_blocked(self):
        err = Exception("x"); err.description = "Forbidden: bot was blocked by the user"
        with mock.patch.object(m.bot, "send_message", side_effect=[err, None]) as send:
            rp.reply_cmd(gmsg(f"/reply {CLIENT} hi"))
        self.assertIn("клиент заблокировал бота", send.call_args_list[-1].args[1])
        self.saved.assert_not_called()

    def test_error_chat_not_found(self):
        err = Exception("x"); err.description = "Bad Request: chat not found"
        with mock.patch.object(m.bot, "send_message", side_effect=[err, None]) as send:
            rp.reply_cmd(gmsg(f"/reply {CLIENT} hi"))
        self.assertIn("чат не найден", send.call_args_list[-1].args[1])

    def test_usage_on_bad_args(self):
        rp.reply_cmd(gmsg("/reply"))
        self.assertIn("Использование: /reply <chat_id> <текст>", self.to(ADMIN)[0])

    def test_non_admin_ignored(self):
        handler = [hh for hh in m.bot.message_handlers
                   if "reply" in (hh.get("filters", {}).get("commands") or [])]
        self.assertEqual(len(handler), 1)
        f = handler[0]["filters"]["func"]
        self.assertFalse(f(gmsg(f"/reply {CLIENT} hi", user=STRANGER, chat=STRANGER)))
        self.assertTrue(f(gmsg(f"/reply {CLIENT} hi", user=ADMIN)))
        self.assertTrue(f(gmsg(f"/reply {CLIENT} hi", user=MANAGER, chat=GROUP, ctype="supergroup")))


class TestCards(ReplyBase):
    def test_profile_label(self):
        u = NS(username="clem_no", first_name="Clem", last_name=None)
        prof.note_user(CLIENT, u)
        self.assertEqual(prof.client_label(CLIENT, allow_db=False), "@clem_no Clem")
        self.assertEqual(prof.client_label(CLIENT, NS(username=None, first_name="A", last_name="B"),
                                           allow_db=False), "A B")
        self.assertEqual(prof.client_label(1, allow_db=False, fallback_name="Ирина"), "Ирина")
        self.assertEqual(prof.client_label(2, allow_db=False), "—")

    def test_handoff_card_has_username_and_hint(self):
        user = NS(id=CHAT, username="clem_no", first_name="Clem", last_name="No")
        card = ho.build_handoff_card(CHAT, "human", "праздники?", "greeting", {}, user)
        self.assertIn("Chat ID: 555", card)
        self.assertIn("Клиент: @clem_no Clem No", card)
        self.assertTrue(card.endswith("Ответить клиенту: /reply 555 "))
        card2 = ho.build_handoff_card(CHAT, "human", "x", "greeting", {"name": "Ирина"}, None)
        self.assertIn("Клиент: Ирина", card2)

    def test_lead_card_has_telegram_and_hint(self):
        prof.note_user(CLIENT, NS(username="clem_no", first_name="Clem", last_name=None))
        card = nt.build_lead_card(CLIENT, {"ticket": "DB1", "role": "sender"})
        self.assertIn(f"Chat ID: {CLIENT}\nTelegram: @clem_no Clem\n", card)
        self.assertTrue(card.endswith(f"Ответить клиенту: /reply {CLIENT} "))

    def test_address_and_order_cards_have_hint(self):
        card = ns.address_card("DB1", {}, "@clem_no Clem", CLIENT, "сегодня", "ru")
        self.assertTrue(card.endswith(f"Ответить клиенту: /reply {CLIENT} "))
        row = {"ticket": "DB1", "chat_id": CLIENT, "payload": {}, "status": "accepted"}
        with mock.patch.object(adm, "format_track_message", return_value="история"):
            oc = adm.format_order_card(row, [])
        self.assertIn("Telegram:", oc)
        self.assertTrue(oc.endswith(f"Ответить клиенту: /reply {CLIENT} "))


class TestHoliday(Base):
    def setUp(self):
        super().setUp()
        ho._mem_last.clear()

    def test_keywords(self):
        for t in ("вы работаете в праздники?", "Праздничные дни", "а в Новый год?", "новогодние",
                  "на Рождество", "ви працюєте у свята?", "святкові дні", "Новий рік", "на Різдво"):
            self.assertTrue(ns.is_holiday_question(t), t)
        for t in ("сколько стоит?", "когда доставите", "выходные", "святость", "новый заказ", "связка"):
            self.assertFalse(ns.is_holiday_question(t), t)

    def test_ru_answer_no_card_step_kept(self):
        self.to_quote()
        self.say(m.BTN_APPLY)
        before = self.state()
        self.fwd_m.reset_mock(); m.bot.send_message.reset_mock()
        self.say("Здравствуйте, вы работаете в праздники?")
        self.assertEqual(self.state(), before)
        self.assertTrue(self.client_msgs()[0].startswith(RU_HOLIDAY))
        self.assertEqual(self.group_cards(), [])
        self.fwd_m.assert_not_called()

    def test_uk_answer(self):
        import docubridge_lang as L
        L.remember(CHAT, "Чи працюєте ви у святкові дні?")
        self.assertEqual(L.get_lang(CHAT), "uk")
        self.say("Чи працюєте ви у святкові дні?")
        self.assertTrue(self.client_msgs()[0].startswith(UK_HOLIDAY))
        self.assertEqual(self.group_cards(), [])

    def test_env_override(self):
        with mock.patch.dict(os.environ, {"DOCUBRIDGE_HOLIDAY_TEXT": "Другой текст"}):
            self.assertEqual(ns.holiday_answer("ru"), "Другой текст")
            self.assertEqual(ns.holiday_answer("uk"), "Другой текст")
        with mock.patch.dict(os.environ, {"DOCUBRIDGE_HOLIDAY_TEXT_UK": "Інший"}):
            self.assertEqual(ns.holiday_answer("uk"), "Інший")

    def test_ai_prompt_has_holiday_fact(self):
        self.assertIn("в праздничные дни офис DocuBridge и офисы партнёров не работают", rt.AI_SYSTEM_PROMPT)
        self.assertIn("святкові дні", rt.AI_SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
