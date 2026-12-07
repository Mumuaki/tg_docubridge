# -*- coding: utf-8 -*-
"""Traffic source per chat (first touch), funnel step events, referral codes/offers, source stats.

Tables (all CREATE … IF NOT EXISTS, no existing table is altered):
  user_source     one row per chat: first /start label (never overwritten), language, personal ref code
  funnel_events   one row per funnel step shown / manager press / «back» (analysis of drop-off)
  referral_offers one row per delivered ticket: «send the referral link» is sent once
Writes that do not affect the reply go through the background writer (docubridge_db_writer).
"""
import json
import secrets
from typing import Dict, List, Optional

import psycopg2.extras

from docubridge_config import DB_URL
from docubridge_db_pool_a import get_conn, return_conn, db_run, begin_transaction
from docubridge_db_writer import submit
from docubridge_helpers import ENVELOPE_MAX_G
from docubridge_source import parse_start_payload, lang_from_code, RAW_STORE_MAX

SOURCE_DDL = """
CREATE TABLE IF NOT EXISTS user_source (
    chat_id       BIGINT PRIMARY KEY,
    first_payload TEXT,
    source_key    TEXT NOT NULL,
    source_kind   TEXT NOT NULL,
    route_key     TEXT,
    lang          TEXT,
    ref_code      TEXT UNIQUE,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS user_source_key_idx ON user_source (source_key);
CREATE TABLE IF NOT EXISTS funnel_events (
    id         BIGSERIAL PRIMARY KEY,
    chat_id    BIGINT NOT NULL,
    event      TEXT NOT NULL,
    detail     JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS funnel_events_time_idx ON funnel_events (created_at, event);
CREATE INDEX IF NOT EXISTS funnel_events_chat_idx ON funnel_events (chat_id, created_at);
CREATE TABLE IF NOT EXISTS referral_offers (
    ticket     TEXT PRIMARY KEY,
    chat_id    BIGINT NOT NULL,
    ref_code   TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""

# Funnel steps worth an event row (set_state is called for all states; others are skipped)
EVENT_STATES = {"route_offer", "ask_doc_type", "ask_volume", "quote_shown", "ask_from_city", "confirm"}
BACKFILL_LIMIT = 20000
REF_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"   # no look-alikes (i l o 0 1), lower-case only
REF_LEN = 8

EVENT_CTE = "WITH ev AS (INSERT INTO funnel_events (chat_id, event, detail) VALUES (%s, %s, %s::jsonb) RETURNING 1) "
_tables_ready = False        # per process: set once ensure_source_tables() succeeded here

# chat_id -> source_key for log lines only (per process, bounded); the DB row is the truth
_src_cache: Dict[int, str] = {}
_SRC_CACHE_MAX = 5000


def _run(label, fn, default=None, retry=True):
    return db_run(label, fn, default, retry, getconn=lambda: get_conn(), putconn=lambda c: return_conn(c))


def cached_source(chat_id) -> Optional[str]:
    try:
        return _src_cache.get(int(chat_id))
    except (TypeError, ValueError):
        return None


def _remember(chat_id: int, key: str) -> None:
    if len(_src_cache) >= _SRC_CACHE_MAX:
        _src_cache.clear()
    _src_cache[int(chat_id)] = key


def funnel_event_args(chat_id, state: str, data: Optional[Dict]):
    """(chat_id, event, detail_json) for set_state's CTE, or None (state not tracked / table not ready)."""
    if not _tables_ready or state not in EVENT_STATES:
        return None
    detail = None
    if state == "quote_shown":
        w = int((data or {}).get("weight_grams") or 0)
        detail = {"weight_g": w, "price_named": 0 < w <= ENVELOPE_MAX_G}
    return (int(chat_id), state, json.dumps(detail) if detail else None)


def ensure_source_tables() -> bool:
    """Idempotent DDL + one-off style backfill of first-touch rows from start_events."""
    if not DB_URL:
        return False

    def _do(conn):
        begin_transaction(conn)
        cur = conn.cursor()
        cur.execute(SOURCE_DDL)
        conn.commit()
        cur.execute(
            """SELECT DISTINCT ON (e.chat_id) e.chat_id, e.payload, e.created_at
                 FROM start_events e
                WHERE NOT EXISTS (SELECT 1 FROM user_source u WHERE u.chat_id = e.chat_id)
                ORDER BY e.chat_id, e.created_at ASC
                LIMIT %s""",
            (BACKFILL_LIMIT,),
        )
        rows = cur.fetchall()
        batch = []
        for chat_id, payload, at in rows:
            link = parse_start_payload(payload)
            batch.append((int(chat_id), link.raw or None, link.source_key, link.source_kind, link.route_key, at))
        if batch:
            psycopg2.extras.execute_values(
                cur,
                """INSERT INTO user_source (chat_id, first_payload, source_key, source_kind, route_key, first_seen_at)
                   VALUES %s ON CONFLICT (chat_id) DO NOTHING""",
                batch,
            )
        conn.commit()
        cur.close()
        if rows:
            print(f"[Source] backfilled first-touch for {len(rows)} chats from start_events")
        return True

    global _tables_ready
    ok = bool(_run("ensure_source_tables", _do, default=False))
    _tables_ready = ok
    print("[Source] tables OK" if ok else "[Source] tables FAILED (will retry on next ensure_tables)")
    return ok


def record_first_touch(chat_id: int, payload: Optional[str], lang_code: Optional[str] = None) -> str:
    """Remember the chat's first source (INSERT … DO NOTHING) and refresh its language.
    Returns the source_key of THIS /start (for the log line); the DB write is queued."""
    link = parse_start_payload(payload)
    lang = lang_from_code(lang_code)
    if DB_URL:
        def _do(conn):
            cur = conn.cursor()
            cur.execute(
                """INSERT INTO user_source (chat_id, first_payload, source_key, source_kind, route_key, lang)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (chat_id) DO UPDATE
                      SET lang = COALESCE(EXCLUDED.lang, user_source.lang)
                   RETURNING source_key""",
                (int(chat_id), (payload or None) and payload[:RAW_STORE_MAX], link.source_key,
                 link.source_kind, link.route_key, lang),
            )
            got = cur.fetchone()
            conn.commit()
            cur.close()
            if got:
                _remember(chat_id, got[0])   # first-touch key, for the [Funnel] log lines
            return True

        submit("record_first_touch", lambda: _run("record_first_touch", _do))
    return link.source_key


def get_user_source(chat_id: int) -> Optional[Dict]:
    """{'source_key','source_kind','first_payload','lang','ref_code'} or None (no row / no DB)."""
    if not DB_URL:
        return None

    def _do(conn):
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(
            "SELECT source_key, source_kind, first_payload, lang, ref_code FROM user_source WHERE chat_id = %s",
            (int(chat_id),),
        )
        row = cur.fetchone()
        cur.close()
        return dict(row) if row else None

    row = _run("get_user_source", _do, default=None)
    if row:
        _remember(chat_id, row["source_key"])
    return row


def attach_source(chat_id: int, data: Dict) -> Dict:
    """Copy the chat's FIRST-touch source into the order payload (before create_shipment).
    No row yet → derive it from the last /start text kept in data['ref'] (never fails the order)."""
    try:
        row = get_user_source(chat_id)
        if row:
            data["source_key"] = row["source_key"]
            data["source_kind"] = row["source_kind"]
            if row.get("first_payload"):
                data["source_payload"] = row["first_payload"]
        elif data.get("ref"):
            link = parse_start_payload(data.get("ref"))
            data["source_key"], data["source_kind"] = link.source_key, link.source_kind
    except Exception as e:
        print(f"[Source] attach_source skipped for chat {chat_id}: {e}")
    return data


def record_funnel_event(chat_id: int, event: str, detail: Optional[Dict] = None) -> None:
    """Queue one funnel_events row. Never raises."""
    if not DB_URL or not event:
        return

    def _do(conn):
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO funnel_events (chat_id, event, detail) VALUES (%s, %s, %s)",
            (int(chat_id), event[:40], psycopg2.extras.Json(detail) if detail else None),
        )
        conn.commit()
        cur.close()
        return True

    try:
        submit("record_funnel_event", lambda: _run("record_funnel_event", _do))
    except Exception as e:
        print(f"[Source] funnel event skipped: {e}")


def get_or_create_ref_code(chat_id: int) -> Optional[str]:
    """The client's personal opaque code for ref_<code> (not the Telegram id)."""
    if not DB_URL:
        return None

    def _do(conn):
        cur = conn.cursor()
        cur.execute("SELECT ref_code FROM user_source WHERE chat_id = %s", (int(chat_id),))
        row = cur.fetchone()
        if row and row[0]:
            cur.close()
            return row[0]
        for _ in range(8):
            code = "".join(secrets.choice(REF_ALPHABET) for _ in range(REF_LEN))
            try:
                cur.execute(
                    """INSERT INTO user_source (chat_id, source_key, source_kind, ref_code)
                       VALUES (%s, 'direct', 'direct', %s)
                       ON CONFLICT (chat_id) DO UPDATE SET ref_code = COALESCE(user_source.ref_code, EXCLUDED.ref_code)
                       RETURNING ref_code""",
                    (int(chat_id), code),
                )
                got = cur.fetchone()
                conn.commit()
                cur.close()
                return got[0] if got else code
            except psycopg2.IntegrityError:   # code collision (UNIQUE) — try another
                conn.rollback()
        cur.close()
        return None

    return _run("get_or_create_ref_code", _do, default=None)


def claim_referral_offer(ticket: str, chat_id: int, ref_code: Optional[str]) -> bool:
    """True only for the first caller per ticket (the offer is sent once)."""
    if not DB_URL:
        return False

    def _do(conn):
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO referral_offers (ticket, chat_id, ref_code) VALUES (%s, %s, %s)
               ON CONFLICT (ticket) DO NOTHING RETURNING ticket""",
            (ticket, int(chat_id), ref_code),
        )
        got = cur.fetchone()
        conn.commit()
        cur.close()
        return bool(got)

    return bool(_run("claim_referral_offer", _do, default=False, retry=False))


def release_referral_offer(ticket: str) -> None:
    """The message could not be sent: give the claim back so a later status press retries."""
    if not DB_URL:
        return

    def _do(conn):
        cur = conn.cursor()
        cur.execute("DELETE FROM referral_offers WHERE ticket = %s", (ticket,))
        conn.commit()
        cur.close()
        return True

    _run("release_referral_offer", _do)


def get_source_stats(days: int) -> Optional[List[Dict]]:
    """Per source_key over the last `days` days; attribution = the chat's first touch.
    None = no DB / DB error. Row: key, kind, starts, start_chats, offer_chats, quote_events,
    quote_chats, orders."""
    if not DB_URL:
        return None

    def _do(conn):
        cur = conn.cursor()
        since = "NOW() - (%s * INTERVAL '1 day')"
        d = int(days)
        out: Dict[str, Dict] = {}

        def row(key, kind):
            return out.setdefault(key, {"key": key, "kind": kind, "starts": 0, "start_chats": 0,
                                        "offer_chats": 0, "quote_events": 0, "quote_chats": 0, "orders": 0})

        cur.execute(
            f"""SELECT COALESCE(u.source_key, 'нет данных'), COALESCE(u.source_kind, 'nodata'),
                       COUNT(*), COUNT(DISTINCT e.chat_id)
                  FROM start_events e LEFT JOIN user_source u ON u.chat_id = e.chat_id
                 WHERE e.created_at >= {since} GROUP BY 1, 2""", (d,))
        for k, kind, n, chats in cur.fetchall():
            r = row(k, kind); r["starts"] += int(n); r["start_chats"] += int(chats)
        cur.execute(
            f"""SELECT COALESCE(u.source_key, 'нет данных'), COALESCE(u.source_kind, 'nodata'),
                       f.event, COUNT(*), COUNT(DISTINCT f.chat_id)
                  FROM funnel_events f LEFT JOIN user_source u ON u.chat_id = f.chat_id
                 WHERE f.created_at >= {since} AND f.event IN ('route_offer', 'quote_shown')
                 GROUP BY 1, 2, 3""", (d,))
        for k, kind, ev, n, chats in cur.fetchall():
            r = row(k, kind)
            if ev == "route_offer":
                r["offer_chats"] += int(chats)
            else:
                r["quote_events"] += int(n); r["quote_chats"] += int(chats)
        cur.execute(
            f"""SELECT COALESCE(s.payload->>'source_key', u.source_key, 'нет данных'),
                       COALESCE(s.payload->>'source_kind', u.source_kind, 'nodata'), COUNT(*)
                  FROM shipments s LEFT JOIN user_source u ON u.chat_id = s.chat_id
                 WHERE s.created_at >= {since} GROUP BY 1, 2""", (d,))
        for k, kind, n in cur.fetchall():
            row(k, kind)["orders"] += int(n)
        cur.close()
        return sorted(out.values(), key=lambda r: (-r["starts"], -r["orders"], r["key"]))

    return _run("get_source_stats", _do, default=None)
