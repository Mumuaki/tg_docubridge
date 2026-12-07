# -*- coding: utf-8 -*-
"""Traffic sources: /start parameter scheme, first touch, funnel events, partner/referral links,
source stats. DB is faked; nothing here talks to Postgres."""
import json
import re
import unittest
from types import SimpleNamespace
from unittest import mock

from test_ads_start_help import Base, msg, CHAT, m, h, fpost
import docubridge_source as src
import docubridge_db_source as dbsrc
import docubridge_db_state as dbs
import docubridge_admin as adm
import docubridge_referral as ref
import docubridge_notify as notify

P = src.parse_start_payload


class TestParse(unittest.TestCase):
    def test_labels(self):
        cases = {
            None: (None, "direct", "direct"),
            "": (None, "direct", "direct"),
            "ua_ru": ("ua_ru", "ua_ru", "route"),
            "UA_BY": ("ua_by", "ua_by", "route"),
            "dokumenty": (None, "dokumenty", "showcase"),
            "tg_ads_3": (None, "tg_ads_3", "tg_ads"),
            "tggroup_chat-ua": (None, "tggroup_chat-ua", "tggroup"),
            "fb_Group": (None, "fb_group", "fb"),
            "site_otpravka": (None, "site_otpravka", "site"),
            "seo_otpravka-dokumentov-v-rf": (None, "seo_otpravka-dokumentov-v-rf", "seo"),
            "partner_acme": (None, "partner_acme", "partner"),
            "ref_k3m9x2ab": (None, "ref_k3m9x2ab", "ref"),
        }
        for raw, (route, key, kind) in cases.items():
            link = P(raw)
            self.assertEqual((link.route_key, link.source_key, link.source_kind), (route, key, kind), raw)

    def test_route_and_source_in_one_parameter(self):
        link = P("ua_ru__seo_otpravka-dokumentov")
        self.assertEqual((link.route_key, link.source_key, link.source_kind),
                         ("ua_ru", "seo_otpravka-dokumentov", "seo"))
        link = P("by_ua__partner_acme")
        self.assertEqual((link.route_key, link.source_key), ("by_ua", "partner_acme"))
        # source codes with single underscores / dashes are not confused with the separator
        self.assertEqual(P("partner_a_b-c").source_key, "partner_a_b-c")
        self.assertIsNone(P("partner_a_b-c").route_key)

    def test_unknown_is_kept_not_lost(self):
        for raw in ("partner_", "ua_ru__", "ru_by", "hello world", "x" * 100, "ref_", "tg_ads_!"):
            link = P(raw)
            self.assertEqual(link.source_kind, "unknown", raw)
            self.assertEqual(link.raw, raw[:src.RAW_STORE_MAX])
            self.assertTrue(link.source_key)
        self.assertEqual(len(P("x" * 100).source_key), 64)

    def test_resolve_start_payload_backward_compatible_and_combined(self):
        for key, (fc, tc) in m.START_PAYLOAD_ROUTES.items():
            self.assertEqual(m.resolve_start_payload(key)["from_country"], fc)
            a = m.resolve_start_payload(f"{key}__tg_ads_7")
            self.assertEqual((a["kind"], a["from_country"], a["to_country"]), ("route", fc, tc))
        for p in ("tg_ads_3", "partner_acme", "ref_abc", "dokumenty", "whatever"):
            self.assertEqual(m.resolve_start_payload(p)["kind"], "menu", p)
        self.assertEqual(m.resolve_start_payload("  ")["kind"], "welcome")


class TestLinks(unittest.TestCase):
    def test_partner_and_ref_links(self):
        self.assertEqual(src.partner_link("acme"), "https://t.me/islogix_bot?start=partner_acme")
        self.assertEqual(src.partner_link("Acme-1", "ua_ru"),
                         "https://t.me/islogix_bot?start=ua_ru__partner_acme-1")
        self.assertEqual(src.ref_link("k3m9x2ab"), "https://t.me/islogix_bot?start=ref_k3m9x2ab")

    def test_limits(self):
        for bad in ("", "a b", "нотариус", "x" * 57, "-x"):
            with self.assertRaises(ValueError, msg=bad):
                src.partner_link(bad)
        self.assertEqual(len(src.build_start_param("partner_" + "x" * 56)), 64)
        with self.assertRaises(ValueError):
            src.build_start_param("partner_x", "ru_by")

    def test_built_link_parses_back(self):
        for route in (None, "ua_ru", "by_ua"):
            link = P(src.build_start_param("partner_acme", route))
            self.assertEqual((link.route_key, link.source_key, link.source_kind), (route, "partner_acme", "partner"))


class TestStartHandler(Base):
    def run_start(self, text, **user):
        u = msg(text)
        u.from_user = SimpleNamespace(id=CHAT, username="t", **user)
        with mock.patch.object(h, "record_start_event") as rec, mock.patch.object(h, "record_first_touch") as ft:
            h.start(u)
        return rec, ft

    def test_first_touch_recorded_with_raw_payload_and_language(self):
        rec, ft = self.run_start("/start ua_ru__tg_ads_3", language_code="uk")
        rec.assert_called_once_with(CHAT, "ua_ru__tg_ads_3", "t")
        ft.assert_called_once_with(CHAT, "ua_ru__tg_ads_3", "uk")

    def test_route_plus_source_opens_route_and_keeps_raw_ref(self):
        self.run_start("/start by_ua__partner_acme")
        st, data = self.states[CHAT]
        self.assertEqual(st, "route_offer")
        self.assertEqual((data["from_country"], data["to_country"]), ("Беларусь", "Украина"))
        self.assertEqual(data["ref"], "by_ua__partner_acme")

    def test_source_only_shows_plain_menu_and_unknown_is_saved(self):
        for payload in ("tg_ads_3", "partner_acme", "ref_k3m9x2ab", "tggroup_x", "fb_x"):
            self.sent.clear()
            self.run_start(f"/start {payload}")
            st, data = self.states[CHAT]
            self.assertEqual((st, data["ref"]), ("greeting", payload))
            self.assertIn("Выберите маршрут", self.texts())
            self.assertNotIn("витрины", self.texts())
        for payload in ("site_main", "seo_x", "something_new"):     # old wording kept for site/unknown
            self.sent.clear()
            self.run_start(f"/start {payload}")
            self.assertIn("витрины", self.texts())
            self.assertEqual(self.states[CHAT][1]["ref"], payload)

    def test_start_log_has_source(self):
        with mock.patch("builtins.print") as pr:
            self.run_start("/start ua_by__seo_x")
        logged = " ".join(str(c.args[0]) for c in pr.call_args_list if c.args)
        self.assertIn("payload=ua_by__seo_x", logged)
        self.assertIn("source=seo_x source_kind=seo route=ua_by", logged)


class FakeCursor:
    def __init__(self, conn): self.conn = conn
    def execute(self, sql, args=None):
        self.conn.calls.append((sql, args))
        if self.conn.fail_with_event and "funnel_events" in sql:
            raise RuntimeError("boom")
    def fetchone(self): return self.conn.fetch.pop(0) if self.conn.fetch else None
    def fetchall(self): return self.conn.fetch.pop(0) if self.conn.fetch else []
    def close(self): pass


class FakeConn:
    def __init__(self, fetch=None, fail_with_event=False):
        self.calls, self.fetch, self.fail_with_event, self.autocommit = [], list(fetch or []), fail_with_event, True
    def cursor(self, **kw): return FakeCursor(self)
    def commit(self): pass
    def rollback(self): pass


class TestSetStateEvents(unittest.TestCase):
    def setUp(self):
        self.conn = FakeConn()
        ps = [mock.patch.object(dbs, "DB_URL", "postgres://x"), mock.patch.object(dbs, "get_conn", lambda: self.conn),
              mock.patch.object(dbs, "return_conn"), mock.patch.object(dbsrc, "_tables_ready", True)]
        for p in ps: p.start(); self.addCleanup(p.stop)

    def test_event_rides_in_the_same_statement(self):
        dbs.set_state(7, "quote_shown", {"weight_grams": 300})
        self.assertEqual(len(self.conn.calls), 1)                     # no extra round trip
        sql, args = self.conn.calls[0]
        self.assertIn("INSERT INTO funnel_events", sql)
        self.assertEqual(args[:2], (7, "quote_shown"))
        self.assertEqual(json.loads(args[2]), {"weight_g": 300, "price_named": True})

    def test_heavy_envelope_marked_as_no_price(self):
        dbs.set_state(7, "quote_shown", {"weight_grams": 900})
        self.assertEqual(json.loads(self.conn.calls[0][1][2]), {"weight_g": 900, "price_named": False})

    def test_untracked_state_and_not_ready_tables_skip_event(self):
        dbs.set_state(7, "greeting", {})
        self.assertNotIn("funnel_events", self.conn.calls[0][0])
        with mock.patch.object(dbsrc, "_tables_ready", False):
            dbs.set_state(7, "route_offer", {})
        self.assertNotIn("funnel_events", self.conn.calls[1][0])

    def test_event_failure_never_blocks_the_state_write(self):
        self.conn.fail_with_event = True
        self.assertTrue(dbs.set_state(7, "route_offer", {"x": 1}))
        self.assertEqual(len(self.conn.calls), 2)
        self.assertNotIn("funnel_events", self.conn.calls[1][0])
        self.assertIn("user_state", self.conn.calls[1][0])


class TestFirstTouch(unittest.TestCase):
    def setUp(self):
        self.conn = FakeConn(fetch=[("tg_ads_3",)])
        ps = [mock.patch.object(dbsrc, "DB_URL", "postgres://x"),
              mock.patch.object(dbsrc, "get_conn", lambda: self.conn), mock.patch.object(dbsrc, "return_conn"),
              mock.patch.object(dbsrc, "submit", lambda label, fn: fn())]
        for p in ps: p.start(); self.addCleanup(p.stop)

    def test_source_is_never_overwritten_language_is_refreshed(self):
        dbsrc.record_first_touch(5, "ua_ru__partner_acme", "uk-UA")
        sql, args = self.conn.calls[0]
        update = sql.split("DO UPDATE", 1)[1]
        self.assertNotIn("source_key =", update)
        self.assertNotIn("first_payload", update)
        self.assertIn("lang", update)
        self.assertEqual((args[1], args[2], args[3], args[4], args[5]),
                         ("ua_ru__partner_acme", "partner_acme", "partner", "ua_ru", "uk"))
        self.assertEqual(dbsrc.cached_source(5), "tg_ads_3")        # first-touch key from the DB row

    def test_attach_source_prefers_first_touch_then_last_ref(self):
        data = {"ref": "ua_ru"}
        with mock.patch.object(dbsrc, "get_user_source", return_value={
                "source_key": "partner_acme", "source_kind": "partner", "first_payload": "partner_acme"}):
            dbsrc.attach_source(5, data)
        self.assertEqual((data["source_key"], data["source_kind"], data["source_payload"]),
                         ("partner_acme", "partner", "partner_acme"))
        data = {"ref": "tg_ads_9"}
        with mock.patch.object(dbsrc, "get_user_source", return_value=None):
            dbsrc.attach_source(5, data)
        self.assertEqual((data["source_key"], data["source_kind"]), ("tg_ads_9", "tg_ads"))
        data = {}
        with mock.patch.object(dbsrc, "get_user_source", side_effect=RuntimeError("db")):
            dbsrc.attach_source(5, data)                               # never raises
        self.assertNotIn("source_key", data)

    def test_ddl_is_idempotent_only(self):
        ddl = dbsrc.SOURCE_DDL
        self.assertEqual(len(re.findall(r"CREATE TABLE", ddl)), len(re.findall(r"CREATE TABLE IF NOT EXISTS", ddl)))
        self.assertEqual(len(re.findall(r"CREATE INDEX", ddl)), len(re.findall(r"CREATE INDEX IF NOT EXISTS", ddl)))
        for word in ("DROP", "ALTER", "DELETE", "TRUNCATE"):
            self.assertNotIn(word, ddl)


class TestOrderCarriesSource(Base):
    def test_ticket_payload_has_first_touch_source(self):
        h.start(msg("/start ua_by"))
        for t in (m.BTN_CALC, "Доверенность", "до 100 г", m.BTN_APPLY, "Київ", "Мінськ", "Ігор Коваль", "067 123 45 67"):
            h.any_text(msg(t))
        self.assertEqual(self.states[CHAT][0], "confirm")
        seen = {}

        def fake_run(label, fn, default=None, retry=True):   # payload is complete before the DB call
            seen["label"] = label
            return "DB4242"
        row = {"source_key": "partner_acme", "source_kind": "partner", "first_payload": "partner_acme"}
        captured = {}
        orig = dbs.attach_source

        def spy(chat_id, payload):
            out = orig(chat_id, payload)
            captured.update(payload)
            return out
        with mock.patch.object(dbsrc, "get_user_source", return_value=row), \
                mock.patch.object(dbs, "DB_URL", "postgres://x"), mock.patch.object(dbs, "_run", fake_run), \
                mock.patch.object(dbs, "attach_source", spy), \
                mock.patch.object(fpost, "notify_admin_lead"), mock.patch.object(fpost, "export_shipment_async"):
            h.any_text(msg(m.BTN_CONFIRM))
        self.assertEqual(seen["label"], "create_shipment")
        self.assertEqual(captured["source_key"], "partner_acme")      # first touch…
        self.assertEqual(captured["ref"], "ua_by")                    # …next to the last link used


ROWS = [
    {"key": "tg_ads_3", "kind": "tg_ads", "starts": 10, "start_chats": 8, "offer_chats": 7, "quote_events": 9,
     "quote_chats": 5, "orders": 2},
    {"key": "tg_ads_4", "kind": "tg_ads", "starts": 2, "start_chats": 2, "offer_chats": 1, "quote_events": 1,
     "quote_chats": 1, "orders": 0},
    {"key": "ref_k3m9x2ab", "kind": "ref", "starts": 1, "start_chats": 1, "offer_chats": 1, "quote_events": 0,
     "quote_chats": 0, "orders": 0},
    {"key": "ua_ru", "kind": "route", "starts": 5, "start_chats": 5, "offer_chats": 5, "quote_events": 6,
     "quote_chats": 3, "orders": 1},
]


class TestStatsFormat(unittest.TestCase):
    def test_kind_and_key_breakdown(self):
        text = "\n".join(src.format_source_lines(ROWS, 7))
        self.assertIn("Telegram Ads: старт 12 (10 чат.) · оффер 8 · расчёт 10 (6 чат.) · заявок 2", text)
        self.assertIn("Рефералы:", text)
        self.assertIn("• tg_ads_3: старт 10", text)
        self.assertNotIn("ref_k3m9x2ab", text)                    # ref_* collapsed
        self.assertLess(text.index("Telegram Ads"), text.index("Ссылка маршрута"))

    def test_digest_variant_has_no_key_list(self):
        text = "\n".join(src.format_source_lines(ROWS, 1, detail=False))
        self.assertNotIn("По меткам", text)
        self.assertEqual(src.format_source_lines([], 1), [])

    def test_admin_stats_shows_sources(self):
        base = {"days": 7, "starts": 3, "start_chats": 3, "orders": 1, "orders_tracked": 1, "reminders": 0,
                "by_payload": [("ua_ru", 3)], "by_route": [], "by_state": [], "by_source": ROWS}
        self.assertIn("Источники — первое касание чата (7 дн.)", adm.format_stats([base], base))
        base["by_source"] = []
        self.assertNotIn("Источники", adm.format_stats([base], base))

    def test_digest_appends_source_block_and_survives_errors(self):
        sent = []
        with mock.patch.object(notify.ndb, "digest_shipments", return_value=[]), \
                mock.patch.object(notify.ncfg, "admin_id", return_value=1), \
                mock.patch.object(notify.bot, "send_message", side_effect=lambda c, t: sent.append(t)), \
                mock.patch("docubridge_db_source.get_source_stats", return_value=ROWS):
            self.assertTrue(notify.send_digest(9, "07.12.2026"))
        self.assertIn("Источники", "\n".join(sent))
        sent.clear()
        with mock.patch.object(notify.ndb, "digest_shipments", return_value=[]), \
                mock.patch.object(notify.ncfg, "admin_id", return_value=1), \
                mock.patch.object(notify.bot, "send_message", side_effect=lambda c, t: sent.append(t)), \
                mock.patch("docubridge_db_source.get_source_stats", side_effect=RuntimeError("db")):
            self.assertTrue(notify.send_digest(9, "07.12.2026"))
        self.assertTrue(sent)


class TestSourceStatsQuery(unittest.TestCase):
    def test_merges_starts_events_orders_by_first_touch(self):
        conn = FakeConn(fetch=[
            [("tg_ads_3", "tg_ads", 4, 3)],
            [("tg_ads_3", "tg_ads", "route_offer", 3, 3), ("tg_ads_3", "tg_ads", "quote_shown", 5, 2)],
            [("tg_ads_3", "tg_ads", 1), ("нет данных", "nodata", 2)],
        ])
        with mock.patch.object(dbsrc, "DB_URL", "postgres://x"), mock.patch.object(dbsrc, "get_conn", lambda: conn), \
                mock.patch.object(dbsrc, "return_conn"):
            rows = dbsrc.get_source_stats(7)
        by = {r["key"]: r for r in rows}
        self.assertEqual(by["tg_ads_3"], {"key": "tg_ads_3", "kind": "tg_ads", "starts": 4, "start_chats": 3,
                                          "offer_chats": 3, "quote_events": 5, "quote_chats": 2, "orders": 1})
        self.assertEqual(by["нет данных"]["orders"], 2)


class TestPartnerLinkCommand(unittest.TestCase):
    def test_reply(self):
        r = adm.partnerlink_reply(["Acme-Notary"])
        self.assertIn("https://t.me/islogix_bot?start=partner_acme-notary", r)
        self.assertIn("https://t.me/islogix_bot?start=ua_ru__partner_acme", adm.partnerlink_reply(["acme", "ua_ru"]))
        self.assertIn("Использование", adm.partnerlink_reply([]))
        self.assertIn("Неверный код", adm.partnerlink_reply(["нотариус"]))
        self.assertIn("Неверный код", adm.partnerlink_reply(["acme", "xx_yy"]))
        self.assertIn("лимит", adm.partnerlink_reply(["x" * 57]))

    def test_known_command_and_handler_access(self):
        self.assertFalse(m.is_unknown_command("/partnerlink acme"))
        handler = next(h_ for h_ in m.bot.message_handlers if h_["function"] is adm.admin_partnerlink)
        flt = handler["filters"]["func"]
        mk = lambda uid, typ="private": SimpleNamespace(chat=SimpleNamespace(type=typ), from_user=SimpleNamespace(id=uid))
        with mock.patch.object(adm, "can_press_status", side_effect=lambda uid: uid == 1):
            self.assertTrue(flt(mk(1)))
            self.assertFalse(flt(mk(2)))
            self.assertFalse(flt(mk(1, "supergroup")))

    def test_sends_to_chat(self):
        with mock.patch.object(adm.bot, "send_message") as sm:
            adm.admin_partnerlink(SimpleNamespace(text="/partnerlink acme", chat=SimpleNamespace(id=3)))
        self.assertIn("start=partner_acme", sm.call_args[0][1])


class TestReferral(unittest.TestCase):
    ROW = {"ticket": "DB1234", "chat_id": 42, "payload": {}}

    def run_offer(self, row=None, claim=True, lang_row=None, send_exc=None, code="k3m9x2ab"):
        with mock.patch.object(ref, "get_or_create_ref_code", return_value=code), \
                mock.patch.object(ref, "claim_referral_offer", return_value=claim) as cl, \
                mock.patch.object(ref, "release_referral_offer") as rel, \
                mock.patch.object(ref, "get_user_source", return_value=lang_row), \
                mock.patch.object(ref, "save_message"), \
                mock.patch.object(ref.bot, "send_message", side_effect=send_exc) as sm:
            ok = ref.maybe_offer_referral(row or self.ROW)
        return ok, sm, cl, rel

    def test_ru_text_default(self):
        ok, sm, _, _ = self.run_offer()
        self.assertTrue(ok)
        text = sm.call_args[0][1]
        self.assertIn("Отправление DB1234 доставлено", text)
        self.assertIn("https://t.me/islogix_bot?start=ref_k3m9x2ab", text)
        self.assertNotIn("42", text.replace("DB1234", ""))        # no Telegram id in the link

    def test_ukrainian_by_order_lang_or_telegram_language(self):
        ok, sm, _, _ = self.run_offer(lang_row={"lang": "uk"})
        self.assertIn("Відправлення DB1234 доставлено", sm.call_args[0][1])
        ok, sm, _, _ = self.run_offer(row={**self.ROW, "payload": {"lang": "uk"}}, lang_row={"lang": "ru"})
        self.assertIn("Відправлення", sm.call_args[0][1])
        ok, sm, _, _ = self.run_offer(row={**self.ROW, "payload": {"lang": "ru"}}, lang_row={"lang": "uk"})
        self.assertIn("Отправление", sm.call_args[0][1])

    def test_texts_promise_nothing(self):
        for lang in ("ru", "uk"):
            t = src.referral_text("DB1", "https://t.me/x", lang).lower()
            for word in ("бонус", "скидк", "знижк", "подар", "подарун", "€", "%", "бесплатн", "безкоштовн", "кэшбэк"):
                self.assertNotIn(word, t)

    def test_once_per_ticket_and_failures(self):
        ok, sm, _, _ = self.run_offer(claim=False)
        self.assertFalse(ok); sm.assert_not_called()
        ok, sm, _, _ = self.run_offer(code=None)
        self.assertFalse(ok); sm.assert_not_called()
        ok, sm, _, rel = self.run_offer(send_exc=RuntimeError("blocked"))
        self.assertFalse(ok); rel.assert_called_once_with("DB1234")

    def test_hooked_only_to_delivered(self):
        row = {"ticket": "DB1234", "chat_id": 42, "payload": {}, "status": "delivered"}
        for status, expected in (("delivered", 1), ("at_hub", 0), ("accepted", 0)):
            with mock.patch.object(adm, "normalize_status", wraps=adm.normalize_status), \
                    mock.patch.object(adm, "update_shipment_status", return_value=row), \
                    mock.patch.object(adm, "get_shipment_by_ticket", return_value=None), \
                    mock.patch.object(adm, "update_status_async"), mock.patch.object(adm.bot, "send_message"), \
                    mock.patch.object(adm, "maybe_offer_referral", return_value=True) as offer:
                ok, text = adm.apply_status_change("DB1234", status, "комментарий")
            self.assertTrue(ok)
            self.assertEqual(offer.call_count, expected, status)
            self.assertEqual("ссылка для знакомых" in text, expected == 1)

    def test_hook_error_does_not_break_status_change(self):
        row = {"ticket": "DB1234", "chat_id": 42, "payload": {}}
        with mock.patch.object(adm, "update_shipment_status", return_value=row), \
                mock.patch.object(adm, "update_status_async"), mock.patch.object(adm.bot, "send_message"), \
                mock.patch.object(adm, "maybe_offer_referral", side_effect=RuntimeError("x")):
            ok, text = adm.apply_status_change("DB1234", "delivered", "c")
        self.assertTrue(ok)


class TestRefCodeAndClaim(unittest.TestCase):
    def test_code_alphabet_and_claim_sql(self):
        conn = FakeConn(fetch=[None, ("abcd2345",)])
        with mock.patch.object(dbsrc, "DB_URL", "postgres://x"), mock.patch.object(dbsrc, "get_conn", lambda: conn), \
                mock.patch.object(dbsrc, "return_conn"):
            code = dbsrc.get_or_create_ref_code(5)
        self.assertEqual(code, "abcd2345")
        generated = conn.calls[1][1][1]
        self.assertEqual(len(generated), dbsrc.REF_LEN)
        self.assertTrue(all(c in dbsrc.REF_ALPHABET for c in generated))
        self.assertTrue(re.fullmatch(r"[a-z0-9]+", generated))
        conn = FakeConn(fetch=[("DB1",)])
        with mock.patch.object(dbsrc, "DB_URL", "postgres://x"), mock.patch.object(dbsrc, "get_conn", lambda: conn), \
                mock.patch.object(dbsrc, "return_conn"):
            self.assertTrue(dbsrc.claim_referral_offer("DB1", 5, "abcd2345"))
        self.assertIn("ON CONFLICT (ticket) DO NOTHING", conn.calls[0][0])
        with mock.patch.object(dbsrc, "DB_URL", ""):
            self.assertFalse(dbsrc.claim_referral_offer("DB1", 5, "x"))
            self.assertIsNone(dbsrc.get_or_create_ref_code(5))


class TestFunnelEventsFromButtons(Base):
    def test_manager_contact_and_back_are_logged(self):
        h.start(msg("/start ua_ru"))
        h.any_text(msg(m.BTN_CALC))
        with mock.patch("docubridge_funnel.record_funnel_event") as ev:
            h.any_text(msg(m.MENU_MANAGER))
            h.any_text(msg(m.BTN_BACK))
        names = [c.args[1] for c in ev.call_args_list]
        self.assertEqual(names, ["manager_contact", "back"])
        self.assertEqual(ev.call_args_list[0].args[2], {"state": "ask_doc_type"})


if __name__ == "__main__":
    unittest.main()
