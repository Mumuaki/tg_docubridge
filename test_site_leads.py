# -*- coding: utf-8 -*-
"""Site-form leads: /sitelead parse, tickets, sheet dedup, /stats and digest lines."""
import os
import sys
import unittest
from datetime import date, datetime
from types import SimpleNamespace
from unittest import mock

os.environ["DOCUBRIDGE_SKIP_STARTUP"] = "1"
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "000000000:TEST_TOKEN_FOR_UNIT_TESTS")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import docubridge_site_leads as sl  # noqa: E402
import docubridge_admin as adm  # noqa: E402
import docubridge_notify as nt  # noqa: E402
import docubridge_sheets as sh  # noqa: E402
import docubridge_helpers as helpers  # noqa: E402
import test_sheets_outbox as tso  # noqa: E402


SERGEY = (
    "/sitelead 23.11.2026; Сергей; 0993280929; hshd04401@gmail.com; "
    "Украина (Самар, Днепропетровская обл.); Россия (Саратов); "
    "Заявление о принятии наследства, доверенность, витяг, копия паспорта; 25; "
    "ответа клиента нет"
)
KV = """/sitelead
дата: 12.11.2026
имя: Владимир Клиндухов
телефон: +79883678523
email: klinduhov_vlad@mail.ru
откуда: Украина
куда: Россия (Краснодар)
документ: Справка о согласии жены на продажу квартиры
комментарий: ответа клиента нет
"""


class TestParse(unittest.TestCase):
    def test_semicolon_sergey(self):
        fields, err = sl.parse_sitelead(SERGEY)
        self.assertIsNone(err)
        self.assertEqual(fields["lead_date"], date(2026, 11, 23))
        self.assertEqual(fields["name"], "Сергей")
        self.assertEqual(fields["phone_norm"], "+380993280929")
        self.assertEqual(fields["email"], "hshd04401@gmail.com")
        self.assertEqual(fields["from_place"], "Украина (Самар, Днепропетровская обл.)")
        self.assertEqual(fields["to_place"], "Россия (Саратов)")
        self.assertEqual(fields["pages_a4"], "25")
        self.assertEqual(fields["doc_type"].split(",")[0], "Заявление о принятии наследства")
        self.assertEqual(fields["comment"], "ответа клиента нет")

    def test_kv_klinduhov_and_iso_date(self):
        fields, err = sl.parse_sitelead(KV)
        self.assertIsNone(err)
        self.assertEqual(fields["lead_date"], date(2026, 11, 12))
        self.assertEqual(fields["name"], "Владимир Клиндухов")
        self.assertEqual(fields["phone_norm"], "+79883678523")
        self.assertIsNone(fields["pages_a4"])
        iso, err = sl.parse_sitelead("/sitelead 2026-11-23; Анна; +380501112233")
        self.assertIsNone(err)
        self.assertEqual(iso["lead_date"], date(2026, 11, 23))

    def test_usage_on_bad_input(self):
        for text, hint in (
            ("/sitelead", "укажите данные"),
            ("/sitelead толькоимя", "минимум дата"),
            ("/sitelead 32.13.2026; Сергей; 0993280929", "непонятная дата"),
            ("/sitelead 23.11.2026; Сергей; 123", "непонятный телефон"),
            ("/sitelead 23.11.2026; X; 0993280929", "непонятное имя"),
            ("/sitelead 23.11.2026; Сергей; 0993280929; не-почта", "непонятный email"),
            ("/sitelead 23.11.2026; Сергей; 0993280929;;; ; ; много", "листов"),
        ):
            fields, err = sl.parse_sitelead(text)
            self.assertIsNone(fields, text)
            self.assertTrue(err, text)
            self.assertTrue(any(part in err for part in hint.split()), (text, err, hint))

    def test_command_mention_stripped(self):
        fields, err = sl.parse_sitelead("/sitelead@islogix_bot 23.11.2026; Сергей; 0993280929")
        self.assertIsNone(err)
        self.assertEqual(fields["name"], "Сергей")


class TestTicket(unittest.TestCase):
    def test_slug_and_format(self):
        self.assertEqual(sl.ticket_name_slug("Сергей"), "Сергей")
        self.assertEqual(sl.ticket_name_slug("Владимир Клиндухов"), "Клиндухов")
        self.assertEqual(sl.make_site_ticket(date(2026, 11, 23), "Сергей"), "SITE-231126-Сергей")
        self.assertEqual(sl.make_site_ticket(date(2026, 11, 12), "Владимир Клиндухов"),
                         "SITE-121126-Клиндухов")
        self.assertTrue(sl.is_site_ticket("SITE-231126-Сергей"))
        self.assertFalse(sl.is_site_ticket("DB767167"))

    def test_suffix_on_collision(self):
        taken = {"SITE-231126-Сергей"}
        self.assertEqual(sl.make_site_ticket(date(2026, 11, 23), "Сергей", taken),
                         "SITE-231126-Сергей-2")
        taken.add("SITE-231126-Сергей-2")
        self.assertEqual(sl.make_site_ticket(date(2026, 11, 23), "Сергей", taken),
                         "SITE-231126-Сергей-3")


class TestStatusParse(unittest.TestCase):
    def test_reject_and_order(self):
        p, err = sl.parse_siteleadstatus("/siteleadstatus SITE-231126-Сергей отказ")
        self.assertIsNone(err)
        self.assertEqual(p, {"ticket": "SITE-231126-Сергей", "status": "отказ", "shipment_ticket": None})
        p, err = sl.parse_siteleadstatus("/siteleadstatus SITE-121126-Клиндухов стал заявкой DB767167")
        self.assertIsNone(err)
        self.assertEqual(p["status"], "стал заявкой DB767167")
        self.assertEqual(p["shipment_ticket"], "DB767167")
        p, err = sl.parse_siteleadstatus("/siteleadstatus SITE-121126-Клиндухов DB1234")
        self.assertEqual(p["shipment_ticket"], "DB1234")

    def test_bad_status(self):
        for text in ("/siteleadstatus", "/siteleadstatus SITE-231126-Сергей",
                     "/siteleadstatus DB1234 отказ", "/siteleadstatus SITE-231126-Сергей DB1"):
            p, err = sl.parse_siteleadstatus(text)
            self.assertIsNone(p, text)
            self.assertTrue(err, text)


class TestSheetRow(unittest.TestCase):
    def test_row_matches_header_and_part_a(self):
        fields, _ = sl.parse_sitelead(SERGEY)
        fields["ticket"] = "SITE-231126-Сергей"
        row = sl.build_site_lead_sheet_row(fields)
        self.assertEqual(len(row), len(sh.SHEET_HEADER))
        self.assertEqual(row[0], "SITE-231126-Сергей")
        self.assertEqual(row[1], "2026-11-23")
        self.assertEqual(row[2], "")          # Chat ID empty
        self.assertEqual(row[3], "sender")
        self.assertEqual(row[10], "")         # no invented price
        self.assertEqual(row[12], "'0993280929")
        self.assertEqual(row[13], "site-form")
        self.assertEqual(row[14], "лид с сайта")
        self.assertEqual(row[16], "email hshd04401@gmail.com; ответа клиента нет")


class TestSheetDedup(tso.SheetsBase):
    def test_existing_ticket_not_appended(self):
        sheet = tso.FakeSheet(["SITE-231126-Сергей"])
        sh._ws_cache = sheet
        fields, _ = sl.parse_sitelead(SERGEY)
        fields["ticket"] = "SITE-231126-Сергей"
        res = sh.export_row_if_missing(sl.build_site_lead_sheet_row(fields))
        self.assertEqual(res, "exists")
        self.assertEqual(sheet.tickets(), ["SITE-231126-Сергей"])

    def test_new_ticket_appended_once(self):
        sheet = tso.FakeSheet(["DB767167"])
        sh._ws_cache = sheet
        fields, _ = sl.parse_sitelead(SERGEY)
        fields["ticket"] = "SITE-231126-Сергей"
        row = sl.build_site_lead_sheet_row(fields)
        self.assertEqual(sh.export_row_if_missing(row), "appended")
        self.assertEqual(sh.export_row_if_missing(row), "exists")
        self.assertEqual(sheet.tickets(), ["DB767167", "SITE-231126-Сергей"])


class TestInsertDedup(unittest.TestCase):
    def test_phone_date_unique_returns_existing(self):
        existing = {"ticket": "SITE-231126-Сергей", "phone_norm": "+380993280929",
                    "lead_date": date(2026, 11, 23), "name": "Сергей"}
        fetch_results = [
            existing,   # SELECT by phone+date
        ]

        class Cur:
            def __init__(self):
                self.sql = []

            def execute(self, sql, args=None):
                self.sql.append(sql)

            def fetchone(self):
                return fetch_results.pop(0) if fetch_results else None

            def fetchall(self):
                return []

            def close(self):
                pass

        conn = mock.MagicMock()
        conn.cursor.return_value = Cur()
        fields, _ = sl.parse_sitelead(SERGEY)
        with mock.patch.object(sl, "DB_URL", "postgres://x"), \
                mock.patch.object(sl, "get_conn", return_value=conn), \
                mock.patch.object(sl, "return_conn"):
            res = sl.insert_site_lead(fields)
        self.assertTrue(res["ok"])
        self.assertFalse(res["created"])
        self.assertEqual(res["ticket"], "SITE-231126-Сергей")
        self.assertEqual(res["reason"], "duplicate_phone_date")


class TestStatsAndDigest(unittest.TestCase):
    def test_format_stats_line(self):
        sample = {"days": 7, "starts": 10, "start_chats": 8, "orders": 2,
                  "orders_tracked": 2, "by_payload": [], "by_route": [],
                  "by_state": [], "site_leads": 2}
        txt = adm.format_stats([sample], sample)
        self.assertIn("лиды с сайта: 2 (за 7 дн.)", txt)

    def test_format_stats_zero_when_key_missing(self):
        sample = {"days": 1, "starts": 1, "start_chats": 1, "orders": 0,
                  "by_payload": [], "by_route": [], "by_state": []}
        txt = adm.format_stats([sample], sample)
        self.assertIn("лиды с сайта: 0 (за 1 дн.)", txt)

    def test_digest_lists_site_leads(self):
        leads = [{"ticket": "SITE-231126-Сергей", "lead_date": date(2026, 11, 23),
                  "name": "Сергей", "phone": "0993280929",
                  "from_place": "Украина (Самар)", "to_place": "Россия (Саратов)"}]
        text = nt.build_digest([], "29.11.2026", site_leads=leads)
        self.assertIn("лиды с сайта: 1 (за 24 ч)", text)
        self.assertIn("SITE-231126-Сергей · 23.11 · Сергей · 0993280929 · Украина (Самар) → Россия (Саратов)", text)

    def test_known_commands_and_group(self):
        self.assertIn("sitelead", helpers.KNOWN_COMMANDS)
        self.assertIn("siteleadstatus", helpers.KNOWN_COMMANDS)
        self.assertIn("sitelead", nt.GROUP_COMMANDS)
        self.assertIn("siteleadstatus", nt.GROUP_COMMANDS)


class TestCommands(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.p = mock.patch.object(sl, "_can_sitelead", return_value=True)
        self.p.start()
        self.send = mock.patch("docubridge_runtime.bot.send_message",
                               side_effect=lambda c, t, **k: self.sent.append(t))
        self.send.start()

    def tearDown(self):
        mock.patch.stopall()

    def _msg(self, text, chat_id=777, user=777):
        return SimpleNamespace(text=text, chat=SimpleNamespace(id=chat_id, type="private"),
                               from_user=SimpleNamespace(id=user))

    def test_usage_reply(self):
        sl._handle_sitelead(self._msg("/sitelead"))
        self.assertTrue(self.sent)
        self.assertIn("/sitelead дата; имя; телефон", self.sent[0])
        sl._handle_siteleadstatus(self._msg("/siteleadstatus"))
        self.assertIn("/siteleadstatus", self.sent[1])

    def test_create_and_duplicate_replies(self):
        fields, _ = sl.parse_sitelead(SERGEY)
        lead = {**fields, "ticket": "SITE-231126-Сергей"}
        with mock.patch.object(sl, "insert_site_lead",
                               return_value={"ok": True, "created": True,
                                             "ticket": lead["ticket"], "lead": lead}), \
                mock.patch.object(sl, "export_site_lead_async") as exp:
            sl._handle_sitelead(self._msg(SERGEY))
        self.assertIn("Лид сохранён", self.sent[0])
        self.assertIn("SITE-231126-Сергей", self.sent[0])
        exp.assert_called_once()
        with mock.patch.object(sl, "insert_site_lead",
                               return_value={"ok": True, "created": False,
                                             "reason": "duplicate_phone_date",
                                             "ticket": lead["ticket"], "lead": lead}), \
                mock.patch.object(sl, "export_site_lead_async"):
            sl._handle_sitelead(self._msg(SERGEY))
        self.assertIn("уже есть", self.sent[1])
        self.assertIn("SITE-231126-Сергей", self.sent[1])

    def test_status_not_found(self):
        with mock.patch.object(sl, "DB_URL", "postgres://x"), \
                mock.patch.object(sl, "update_site_lead_status", return_value=None):
            sl._handle_siteleadstatus(self._msg("/siteleadstatus SITE-231126-Сергей отказ"))
        self.assertIn("не найден", self.sent[0])

    def test_status_updated(self):
        lead = {"ticket": "SITE-231126-Сергей", "status": "отказ", "name": "Сергей",
                "phone": "0993280929", "lead_date": date(2026, 11, 23)}
        with mock.patch.object(sl, "update_site_lead_status", return_value=lead), \
                mock.patch.object(sl, "refresh_site_lead_sheet") as rs:
            sl._handle_siteleadstatus(self._msg("/siteleadstatus SITE-231126-Сергей отказ"))
        rs.assert_called_once()
        self.assertIn("отказ", self.sent[0])

    def test_no_db(self):
        with mock.patch.object(sl, "insert_site_lead",
                               return_value={"ok": False, "reason": "db_unavailable"}):
            sl._handle_sitelead(self._msg(SERGEY))
        self.assertIn("нет подключения к БД", self.sent[0])


class TestDdl(unittest.TestCase):
    def test_idempotent_ddl(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS site_leads", sl.SITE_LEADS_DDL)
        self.assertIn("CREATE UNIQUE INDEX IF NOT EXISTS site_leads_phone_date_idx", sl.SITE_LEADS_DDL)
        self.assertIn("sheet_synced_at", sl.SITE_LEADS_DDL)
        self.assertIn("sheet_claimed_at", sl.SITE_LEADS_DDL)

    def test_ensure_off_without_db(self):
        with mock.patch.object(sl, "DB_URL", ""):
            self.assertFalse(sl.ensure_site_leads_tables())


if __name__ == "__main__":
    unittest.main()
