# -*- coding: utf-8 -*-
"""Site-form leads (is-logix.com) in the funnel: /sitelead, Postgres, Sheet outbox.

Leads are stored in site_leads (CREATE TABLE IF NOT EXISTS). Export uses the same
Google Sheet as shipments (first worksheet), ticket SITE-ddmmyy-имя, source
«site-form». A ticket already in column A (including rows typed in by hand) is
never appended again.
"""
import re
from datetime import date, datetime, timezone
from typing import Dict, List, Optional, Tuple

import psycopg2
import psycopg2.extras
from psycopg2 import errorcodes

from docubridge_config import DB_URL
from docubridge_db_pool_a import get_conn, return_conn, db_run
from docubridge_helpers import (
    is_valid_ticket_format,
    normalize_phone,
    valid_name,
    valid_phone,
)

SHEET_CLAIM_LEASE_MIN = 5
SOURCE = "site-form"
DEFAULT_STATUS = "лид с сайта"
STATUS_REJECTED = "отказ"
ROLE = "sender"

SITE_TICKET_RE = re.compile(r"^SITE-\d{6}-.+$", re.IGNORECASE)
DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y", "%d/%m/%Y", "%d/%m/%y")
SEMI_ORDER = (
    "lead_date", "name", "phone", "email",
    "from_place", "to_place", "doc_type", "pages_a4", "comment",
)
FIELD_ALIASES = {
    "дата": "lead_date", "date": "lead_date",
    "имя": "name", "name": "name", "фио": "name",
    "телефон": "phone", "phone": "phone", "тел": "phone",
    "email": "email", "e-mail": "email", "почта": "email", "mail": "email",
    "откуда": "from_place", "from": "from_place",
    "куда": "to_place", "to": "to_place",
    "документ": "doc_type", "тип": "doc_type", "тип документа": "doc_type",
    "document": "doc_type",
    "листов": "pages_a4", "листы": "pages_a4", "pages": "pages_a4", "листів": "pages_a4",
    "комментарий": "comment", "комментарій": "comment", "comment": "comment",
    "коммент": "comment",
}
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

SITELEAD_USAGE = (
    "Использование: /sitelead — добавить лид с формы сайта is-logix.com.\n"
    "Клиенту сообщение не отправляется.\n\n"
    "Вариант 1, поля через «;» (порядок фиксирован):\n"
    "/sitelead дата; имя; телефон; email; откуда; куда; документ; листов; комментарий\n\n"
    "Пример:\n"
    "/sitelead 23.11.2026; Сергей; 0993280929; sergey@example.com; "
    "Украина (Самар); Россия (Саратов); Заявление о принятии наследства; 25; "
    "ответа клиента нет\n\n"
    "Вариант 2, каждое поле с новой строки:\n"
    "/sitelead\n"
    "дата: 23.11.2026\n"
    "имя: Сергей\n"
    "телефон: 0993280929\n"
    "email: sergey@example.com\n"
    "откуда: Украина (Самар, Днепропетровская обл.)\n"
    "куда: Россия (Саратов)\n"
    "документ: Заявление о принятии наследства\n"
    "листов: 25\n"
    "комментарий: ответа клиента нет\n\n"
    "Обязательны: дата, имя, телефон. Дата: ДД.ММ.ГГГГ или ГГГГ-ММ-ДД.\n"
    "Email, откуда, куда, документ, листов и комментарий — по желанию.\n"
    "Если в тексте документа есть «;», используйте вариант 2.\n\n"
    "Сменить статус:\n"
    "/siteleadstatus SITE-231126-Сергей отказ\n"
    "/siteleadstatus SITE-231126-Сергей DB1234"
)

SITELEADSTATUS_USAGE = (
    "Использование:\n"
    "/siteleadstatus SITE-231126-Сергей отказ\n"
    "/siteleadstatus SITE-231126-Сергей DB1234\n"
    "/siteleadstatus SITE-231126-Сергей стал заявкой DB1234"
)

SITE_LEADS_DDL = """
CREATE TABLE IF NOT EXISTS site_leads (
    ticket          TEXT PRIMARY KEY,
    lead_date       DATE NOT NULL,
    name            TEXT NOT NULL,
    phone           TEXT NOT NULL,
    phone_norm      TEXT NOT NULL,
    email           TEXT,
    from_place      TEXT,
    to_place        TEXT,
    doc_type        TEXT,
    pages_a4        TEXT,
    comment         TEXT,
    status          TEXT NOT NULL DEFAULT 'лид с сайта',
    shipment_ticket TEXT,
    source          TEXT NOT NULL DEFAULT 'site-form',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    sheet_synced_at TIMESTAMPTZ,
    sheet_claimed_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS site_leads_phone_date_idx
    ON site_leads (phone_norm, lead_date);
CREATE INDEX IF NOT EXISTS site_leads_created_idx
    ON site_leads (created_at);
"""


def _run(label, fn, default=None, retry=True):
    return db_run(label, fn, default, retry, getconn=lambda: get_conn(), putconn=lambda c: return_conn(c))


def ensure_site_leads_tables() -> bool:
    """Idempotent CREATE TABLE IF NOT EXISTS site_leads. False if no DATABASE_URL / error."""
    if not DB_URL:
        return False

    def _do(conn):
        cur = conn.cursor()
        cur.execute(SITE_LEADS_DDL)
        conn.commit()
        cur.close()
        return True

    return bool(_run("ensure_site_leads_tables", _do, default=False))


# ------------ parse ------------

def parse_lead_date(raw: str) -> Optional[date]:
    s = (raw or "").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def ticket_name_slug(name: str) -> str:
    """Last word of the name, letters/digits/hyphen only (Cyrillic kept)."""
    parts = (name or "").strip().split()
    token = parts[-1] if parts else "лид"
    token = re.sub(r"[^\w\-]", "", token, flags=re.UNICODE).replace("_", "")
    return (token or "лид")[:40]


def make_site_ticket(lead_date: date, name: str, taken=()) -> str:
    base = f"SITE-{lead_date.strftime('%d%m%y')}-{ticket_name_slug(name)}"
    taken_u = {str(t).strip() for t in taken}
    if base not in taken_u:
        return base
    n = 2
    while f"{base}-{n}" in taken_u:
        n += 1
    return f"{base}-{n}"


def is_site_ticket(ticket: str) -> bool:
    return bool(SITE_TICKET_RE.match((ticket or "").strip()))


def sheet_comment(lead: Dict) -> str:
    parts = []
    email = (lead.get("email") or "").strip()
    comment = (lead.get("comment") or "").strip()
    if email:
        parts.append(f"email {email}")
    if comment:
        parts.append(comment)
    return "; ".join(parts)


def build_site_lead_sheet_row(lead: Dict) -> list:
    """17 columns of SHEET_HEADER; price / weight / urgency / chat id stay empty."""
    phone = (lead.get("phone") or "").strip()
    lead_date = lead.get("lead_date")
    if hasattr(lead_date, "strftime"):
        date_s = lead_date.strftime("%Y-%m-%d")
    else:
        date_s = str(lead_date or "")
    pages = lead.get("pages_a4")
    pages = "" if pages is None else str(pages)
    return [
        lead.get("ticket") or "",
        date_s,
        "",
        ROLE,
        lead.get("from_place") or "",
        lead.get("to_place") or "",
        lead.get("doc_type") or "",
        pages,
        "",
        "",
        "",
        lead.get("name") or "",
        ("'" + phone) if phone else "",
        lead.get("source") or SOURCE,
        lead.get("status") or DEFAULT_STATUS,
        "",
        sheet_comment(lead),
    ]


def _looks_kv(body: str) -> bool:
    for line in (body or "").splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        key = line.split(":", 1)[0].strip().lower()
        if key in FIELD_ALIASES:
            return True
    return False


def _parse_kv(body: str) -> Dict[str, str]:
    fields: Dict[str, str] = {}
    pending = None
    for raw_line in (body or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if ":" in line:
            key_raw, val = line.split(":", 1)
            key = FIELD_ALIASES.get(key_raw.strip().lower())
            if key:
                fields[key] = val.strip()
                pending = key
                continue
        if pending and line:
            fields[pending] = (fields[pending] + " " + line).strip()
    return fields


def _clean_optional(val: Optional[str]) -> Optional[str]:
    s = (val or "").strip()
    return s or None


def parse_sitelead(text: str) -> Tuple[Optional[Dict], Optional[str]]:
    """Parse /sitelead text. Returns (fields, error). error is a short reason or None."""
    raw = (text or "").strip()
    raw = re.sub(r"^/sitelead(?:@\w+)?\s*", "", raw, flags=re.IGNORECASE).strip()
    if not raw:
        return None, "укажите данные лида"

    if _looks_kv(raw):
        fields = _parse_kv(raw)
    else:
        parts = [p.strip() for p in raw.split(";")]
        if len(parts) == 1 and not parts[0]:
            return None, "укажите данные лида"
        if len(parts) < 3:
            return None, "в варианте через «;» нужны минимум дата, имя и телефон"
        fields = {}
        for i, key in enumerate(SEMI_ORDER):
            if i < len(parts) and parts[i].strip():
                fields[key] = parts[i].strip()

    missing = [label for key, label in (
        ("lead_date", "дата"), ("name", "имя"), ("phone", "телефон"),
    ) if not (fields.get(key) or "").strip()]
    if missing:
        return None, "не хватает полей: " + ", ".join(missing)

    lead_date = parse_lead_date(fields["lead_date"])
    if not lead_date:
        return None, "непонятная дата (нужны ДД.ММ.ГГГГ или ГГГГ-ММ-ДД)"

    name = fields["name"].strip()
    if not valid_name(name):
        return None, "непонятное имя (буквы, пробел, дефис; минимум 2 буквы)"

    phone_raw = fields["phone"].strip()
    if not valid_phone(phone_raw):
        return None, "непонятный телефон (пример: +380501112233, 0993280929, +79883678523)"

    email = _clean_optional(fields.get("email"))
    if email and not _EMAIL_RE.match(email):
        return None, "непонятный email"

    pages = _clean_optional(fields.get("pages_a4"))
    if pages and not re.fullmatch(r"\d{1,4}", pages):
        return None, "число листов должно быть целым (например 25)"

    return {
        "lead_date": lead_date,
        "name": name,
        "phone": phone_raw,
        "phone_norm": normalize_phone(phone_raw),
        "email": email,
        "from_place": _clean_optional(fields.get("from_place")),
        "to_place": _clean_optional(fields.get("to_place")),
        "doc_type": _clean_optional(fields.get("doc_type")),
        "pages_a4": pages,
        "comment": _clean_optional(fields.get("comment")),
        "status": DEFAULT_STATUS,
        "source": SOURCE,
    }, None


def parse_siteleadstatus(text: str) -> Tuple[Optional[Dict], Optional[str]]:
    """Returns ({ticket, status, shipment_ticket}, error)."""
    raw = (text or "").strip()
    raw = re.sub(r"^/siteleadstatus(?:@\w+)?\s*", "", raw, flags=re.IGNORECASE).strip()
    parts = raw.split(maxsplit=1)
    if len(parts) < 2:
        return None, "укажите номер лида и статус"
    ticket, rest = parts[0].strip(), parts[1].strip()
    if not is_site_ticket(ticket):
        return None, "неверный номер лида (формат SITE-ддммгг-имя)"
    ticket = ticket.strip()
    low = rest.lower()
    if low in {"отказ", "отказался", "отказалась", "отклонить", "cancelled", "canceled", "reject"}:
        return {"ticket": ticket, "status": STATUS_REJECTED, "shipment_ticket": None}, None
    m = re.search(r"(DB\d{4,})", rest, re.IGNORECASE)
    if m or low.startswith("стал"):
        db = (m.group(1) if m else "").upper()
        if not is_valid_ticket_format(db):
            return None, "неверный номер заявки (формат DB1234)"
        return {"ticket": ticket, "status": f"стал заявкой {db}", "shipment_ticket": db}, None
    return None, "статус: «отказ» или номер заявки DBxxxx"


# ------------ db ------------

def _row_from_db(r) -> Dict:
    return dict(r)


def get_site_lead(ticket: str) -> Optional[Dict]:
    if not DB_URL or not ticket:
        return None

    def _do(conn):
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SELECT * FROM site_leads WHERE ticket = %s", (ticket,))
        row = cur.fetchone()
        cur.close()
        return _row_from_db(row) if row else None

    return _run("get_site_lead", _do, default=None)


def find_site_lead_by_phone_date(phone_norm: str, lead_date: date) -> Optional[Dict]:
    if not DB_URL:
        return None

    def _do(conn):
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(
            "SELECT * FROM site_leads WHERE phone_norm = %s AND lead_date = %s",
            (phone_norm, lead_date),
        )
        row = cur.fetchone()
        cur.close()
        return _row_from_db(row) if row else None

    return _run("find_site_lead_by_phone_date", _do, default=None)


def _taken_tickets(cur, lead_date: date, slug: str) -> List[str]:
    prefix = f"SITE-{lead_date.strftime('%d%m%y')}-{slug}"
    cur.execute(
        "SELECT ticket FROM site_leads WHERE ticket = %s OR ticket LIKE %s",
        (prefix, prefix + "-%"),
    )
    return [r[0] for r in cur.fetchall()]


def insert_site_lead(fields: Dict) -> Dict:
    """Insert a lead. Duplicate (phone_norm, lead_date) returns the existing ticket.

    Returns {ok, ticket, created, reason?, lead?}.
    """
    if not DB_URL:
        return {"ok": False, "reason": "db_unavailable"}

    def _do(conn):
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        existing = None
        cur.execute(
            "SELECT * FROM site_leads WHERE phone_norm = %s AND lead_date = %s",
            (fields["phone_norm"], fields["lead_date"]),
        )
        existing = cur.fetchone()
        if existing:
            cur.close()
            return {"ok": True, "created": False, "reason": "duplicate_phone_date",
                    "ticket": existing["ticket"], "lead": _row_from_db(existing)}

        slug = ticket_name_slug(fields["name"])
        taken = _taken_tickets(cur, fields["lead_date"], slug)
        last_err = None
        for _ in range(8):
            ticket = make_site_ticket(fields["lead_date"], fields["name"], taken)
            try:
                cur.execute(
                    """
                    INSERT INTO site_leads (
                        ticket, lead_date, name, phone, phone_norm, email,
                        from_place, to_place, doc_type, pages_a4, comment, status, source
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    RETURNING *
                    """,
                    (ticket, fields["lead_date"], fields["name"], fields["phone"],
                     fields["phone_norm"], fields.get("email"), fields.get("from_place"),
                     fields.get("to_place"), fields.get("doc_type"), fields.get("pages_a4"),
                     fields.get("comment"), fields.get("status") or DEFAULT_STATUS, SOURCE),
                )
                row = cur.fetchone()
                conn.commit()
                cur.close()
                return {"ok": True, "created": True, "ticket": row["ticket"], "lead": _row_from_db(row)}
            except psycopg2.Error as e:
                conn.rollback()
                last_err = e
                if getattr(e, "pgcode", None) == errorcodes.UNIQUE_VIOLATION:
                    taken.append(ticket)
                    existing = None
                    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
                    cur.execute(
                        "SELECT * FROM site_leads WHERE phone_norm = %s AND lead_date = %s",
                        (fields["phone_norm"], fields["lead_date"]),
                    )
                    existing = cur.fetchone()
                    if existing:
                        cur.close()
                        return {"ok": True, "created": False, "reason": "duplicate_phone_date",
                                "ticket": existing["ticket"], "lead": _row_from_db(existing)}
                    continue
                raise
        cur.close()
        raise last_err or RuntimeError("insert_site_lead failed")

    res = _run("insert_site_lead", _do, default=None, retry=False)
    if res is None:
        return {"ok": False, "reason": "db_error"}
    return res


def update_site_lead_status(ticket: str, status: str, shipment_ticket: Optional[str] = None) -> Optional[Dict]:
    if not DB_URL:
        return None

    def _do(conn):
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(
            """
            UPDATE site_leads
               SET status = %s,
                   shipment_ticket = %s,
                   updated_at = NOW()
             WHERE ticket = %s
         RETURNING *
            """,
            (status, shipment_ticket, ticket),
        )
        row = cur.fetchone()
        conn.commit()
        cur.close()
        return _row_from_db(row) if row else None

    return _run("update_site_lead_status", _do, default=None)


def count_site_leads(days: int) -> Optional[int]:
    """Leads recorded in the last `days` days (by created_at). None if DB down."""
    if not DB_URL:
        return None

    def _do(conn):
        cur = conn.cursor()
        cur.execute(
            "SELECT COUNT(*) FROM site_leads WHERE created_at >= NOW() - (%s * INTERVAL '1 day')",
            (int(days),),
        )
        n = cur.fetchone()[0]
        cur.close()
        return int(n or 0)

    return _run("count_site_leads", _do, default=None)


def list_site_leads_since(hours: int = 24, limit: int = 100) -> Optional[List[Dict]]:
    """Site leads created in the last `hours`. None if DB down, [] if none."""
    if not DB_URL:
        return None

    def _do(conn):
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(
            """
            SELECT * FROM site_leads
             WHERE created_at >= NOW() - (%s * INTERVAL '1 hour')
             ORDER BY created_at ASC
             LIMIT %s
            """,
            (int(hours), int(limit)),
        )
        rows = [_row_from_db(r) for r in cur.fetchall()]
        cur.close()
        return rows

    return _run("list_site_leads_since", _do, default=None)


# ------------ sheet outbox ------------

def claim_site_lead_sync(ticket: str) -> bool:
    if not DB_URL:
        return True

    def _do(conn):
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE site_leads SET sheet_claimed_at = NOW()
             WHERE ticket = %s
               AND sheet_synced_at IS NULL
               AND (sheet_claimed_at IS NULL
                    OR sheet_claimed_at < NOW() - (%s * INTERVAL '1 minute'))
            RETURNING ticket
            """,
            (ticket, SHEET_CLAIM_LEASE_MIN),
        )
        ok = cur.fetchone() is not None
        conn.commit()
        cur.close()
        return ok

    return bool(_run("claim_site_lead_sync", _do, default=False, retry=False))


def mark_site_lead_synced(ticket: str) -> bool:
    if not DB_URL:
        return True

    def _do(conn):
        cur = conn.cursor()
        cur.execute(
            "UPDATE site_leads SET sheet_synced_at = NOW(), sheet_claimed_at = NULL WHERE ticket = %s",
            (ticket,),
        )
        conn.commit()
        cur.close()
        return True

    return bool(_run("mark_site_lead_synced", _do, default=False))


def release_site_lead_claim(ticket: str) -> None:
    if not DB_URL:
        return

    def _do(conn):
        cur = conn.cursor()
        cur.execute(
            "UPDATE site_leads SET sheet_claimed_at = NULL WHERE ticket = %s AND sheet_synced_at IS NULL",
            (ticket,),
        )
        conn.commit()
        cur.close()
        return True

    _run("release_site_lead_claim", _do)


def list_unsynced_site_leads(limit: int = 50) -> List[Dict]:
    if not DB_URL:
        return []

    def _do(conn):
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(
            """
            SELECT * FROM site_leads
             WHERE sheet_synced_at IS NULL
               AND (sheet_claimed_at IS NULL
                    OR sheet_claimed_at < NOW() - (%s * INTERVAL '1 minute'))
             ORDER BY created_at ASC
             LIMIT %s
            """,
            (SHEET_CLAIM_LEASE_MIN, int(limit)),
        )
        rows = [_row_from_db(r) for r in cur.fetchall()]
        cur.close()
        return rows

    return _run("list_unsynced_site_leads", _do, default=[]) or []


def sync_site_lead(lead: Dict) -> bool:
    """Export one site lead. True if the ticket is in the sheet now (appended or already there)."""
    import docubridge_sheets as sh
    ticket = lead.get("ticket")
    if not ticket or not sh.sheets_enabled():
        return False
    if not claim_site_lead_sync(ticket):
        return False
    try:
        res = sh.export_row_if_missing(build_site_lead_sheet_row(lead))
    except Exception as e:
        release_site_lead_claim(ticket)
        print(f"[Sheets] {ticket} site-lead export failed (will retry): {sh._short(e)}")
        return False
    mark_site_lead_synced(ticket)
    print(f"[Sheets] {ticket} {'appended' if res == 'appended' else 'already in sheet'}")
    return True


def sync_pending_site_leads(limit: int = 50) -> int:
    import docubridge_sheets as sh
    if not sh.sheets_enabled():
        return 0
    done = 0
    for lead in list_unsynced_site_leads(limit):
        if sync_site_lead(lead):
            done += 1
        elif sh.sheets_health() == "error":
            break
    return done


def export_site_lead_async(lead: Dict):
    import docubridge_sheets as sh
    if not sh.sheets_enabled():
        print("[Sheets] site-lead export skipped (no Google env) — outbox will retry when enabled")
        return None
    try:
        return sh._spawn(sync_site_lead, dict(lead))
    except Exception as e:
        print(f"[Sheets] site-lead export skipped: {e}")
        return None


def refresh_site_lead_sheet(lead: Dict) -> None:
    """Update status of an existing ticket row, or append if the row is missing."""
    import docubridge_sheets as sh
    if not sh.sheets_enabled():
        return
    ticket = lead.get("ticket")
    if not ticket:
        return
    try:
        found = sh.update_existing_status(ticket, lead.get("status") or DEFAULT_STATUS, sheet_comment(lead))
        if not found:
            export_site_lead_async(lead)
    except Exception as e:
        print(f"[Sheets] site-lead status skipped: {e}")


def format_site_lead_card(lead: Dict) -> str:
    pages = lead.get("pages_a4") or "—"
    email = lead.get("email") or "—"
    route = " → ".join(p for p in (lead.get("from_place") or "—", lead.get("to_place") or "—"))
    lines = [
        f"Лид {lead.get('ticket')}",
        f"Дата: {lead.get('lead_date')}",
        f"Имя: {lead.get('name')}",
        f"Телефон: {lead.get('phone')}",
        f"Email: {email}",
        f"Маршрут: {route}",
        f"Документ: {lead.get('doc_type') or '—'}",
        f"Листов: {pages}",
        f"Источник: {lead.get('source') or SOURCE}",
        f"Статус: {lead.get('status') or DEFAULT_STATUS}",
    ]
    if lead.get("comment"):
        lines.append(f"Комментарий: {lead['comment']}")
    return "\n".join(lines)


def digest_site_lead_line(lead: Dict) -> str:
    parts = [str(lead.get("ticket") or "")]
    ld = lead.get("lead_date")
    if hasattr(ld, "strftime"):
        parts.append(ld.strftime("%d.%m"))
    elif ld:
        parts.append(str(ld))
    parts.append(lead.get("name") or "—")
    parts.append(lead.get("phone") or "—")
    fr, to = lead.get("from_place") or "", lead.get("to_place") or ""
    if fr or to:
        parts.append(f"{fr or '—'} → {to or '—'}")
    return " · ".join(parts)


# ------------ telegram commands (admin / managers, incl. the leads group) ------------

def _can_sitelead(message) -> bool:
    from docubridge_notify import can_manage
    return can_manage(getattr(getattr(message, "from_user", None), "id", None))


def _handle_sitelead(message):
    from docubridge_runtime import bot
    text = message.text or ""
    fields, err = parse_sitelead(text)
    if err:
        bot.send_message(message.chat.id, f"⚠️ {err.capitalize()}.\n\n{SITELEAD_USAGE}")
        return
    res = insert_site_lead(fields)
    if not res.get("ok"):
        reason = "нет подключения к БД" if res.get("reason") == "db_unavailable" else "ошибка БД"
        bot.send_message(message.chat.id, f"Не удалось сохранить лид: {reason}.")
        return
    lead = res.get("lead") or get_site_lead(res["ticket"]) or {**fields, "ticket": res["ticket"]}
    export_site_lead_async(lead)
    if res.get("created"):
        bot.send_message(message.chat.id, "✅ Лид сохранён.\n\n" + format_site_lead_card(lead))
    else:
        bot.send_message(
            message.chat.id,
            f"ℹ️ Такой лид уже есть ({res['ticket']}, тот же телефон и дата).\n\n"
            + format_site_lead_card(lead),
        )


def _handle_siteleadstatus(message):
    from docubridge_runtime import bot
    parsed, err = parse_siteleadstatus(message.text or "")
    if err:
        bot.send_message(message.chat.id, f"⚠️ {err.capitalize()}.\n\n{SITELEADSTATUS_USAGE}")
        return
    row = update_site_lead_status(parsed["ticket"], parsed["status"], parsed.get("shipment_ticket"))
    if not row:
        if not DB_URL:
            bot.send_message(message.chat.id, "Не удалось обновить лид: нет подключения к БД.")
        else:
            bot.send_message(message.chat.id, f"Лид {parsed['ticket']} не найден.")
        return
    try:
        refresh_site_lead_sheet(row)
    except Exception as e:
        print(f"[Sheets] site-lead status hook error: {e}")
    bot.send_message(message.chat.id, f"✅ {row['ticket']}: «{row['status']}».\n\n" + format_site_lead_card(row))


def register_handlers(bot=None):
    """Register /sitelead and /siteleadstatus. Imported from handlers before the catch-all."""
    from docubridge_runtime import bot as _bot
    b = bot or _bot
    b.message_handler(commands=["sitelead"], func=_can_sitelead)(_handle_sitelead)
    b.message_handler(commands=["siteleadstatus"], func=_can_sitelead)(_handle_siteleadstatus)


register_handlers()
