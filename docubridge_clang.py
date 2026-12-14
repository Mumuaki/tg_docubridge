# -*- coding: utf-8 -*-
"""Client language for messages sent from a chat id alone (quote, reminders): 'ru' or 'uk'.

Order of precedence:
  1. the language module of PR #16 (docubridge_lang: text detection → language_code), if present;
  2. Telegram language_code seen on the chat's latest update (uk… → 'uk', anything else → 'ru');
  3. the same value saved in table chat_lang (reminders run without an update, after restarts);
  4. 'ru'.
note_user() is called for every incoming update; the DB write happens only when a chat's language
is new or changed (background writer, never blocks the reply).
"""
import threading
from types import SimpleNamespace
from typing import Optional

from docubridge_config import DB_URL
from docubridge_db_pool_a import get_conn, return_conn, db_run
from docubridge_db_writer import submit

LANGS = ("ru", "uk")
_mem = {}
_MEM_MAX = 20000
_lock = threading.Lock()
_table_ready = False

DDL = """CREATE TABLE IF NOT EXISTS chat_lang (
    chat_id    BIGINT PRIMARY KEY,
    lang       TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)"""


def _run(label, fn, default=None, retry=True):
    return db_run(label, fn, default, retry, getconn=lambda: get_conn(), putconn=lambda c: return_conn(c))


def lang_from_code(code: Optional[str]) -> Optional[str]:
    c = (code or "").strip().lower()
    if not c:
        return None
    return "uk" if c.startswith("uk") else "ru"


def _ensure_table(conn) -> None:
    global _table_ready
    if _table_ready:
        return
    cur = conn.cursor()
    cur.execute(DDL)
    conn.commit()
    cur.close()
    _table_ready = True


def _save(chat_id: int, lang: str) -> None:
    def _do(conn):
        _ensure_table(conn)
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO chat_lang (chat_id, lang) VALUES (%s, %s)
               ON CONFLICT (chat_id) DO UPDATE SET lang = EXCLUDED.lang, updated_at = NOW()""",
            (int(chat_id), lang),
        )
        conn.commit()
        cur.close()
        return True

    submit("chat_lang", lambda: _run("chat_lang", _do))


def note_user(chat_id, user) -> Optional[str]:
    """Remember the chat's language from update.from_user. Never raises."""
    try:
        lang = lang_from_code(getattr(user, "language_code", None))
        if not lang or chat_id is None:
            return None
        cid = int(chat_id)
        with _lock:
            if _mem.get(cid) == lang:
                return lang
            if len(_mem) >= _MEM_MAX:
                _mem.clear()
            _mem[cid] = lang
        if DB_URL:
            _save(cid, lang)
        return lang
    except Exception as e:
        print(f"[Lang] note_user skipped: {e}")
        return None


def _db_lang(chat_id: int) -> Optional[str]:
    if not DB_URL:
        return None

    def _do(conn):
        _ensure_table(conn)
        cur = conn.cursor()
        cur.execute("SELECT lang FROM chat_lang WHERE chat_id = %s", (int(chat_id),))
        row = cur.fetchone()
        cur.close()
        return row[0] if row else None

    got = _run("chat_lang_get", _do, default=None)
    return got if got in LANGS else None


def get_lang(chat_id, allow_db: bool = False) -> str:
    """'ru' | 'uk'. allow_db=True only for code without an incoming update (reminders)."""
    base = None
    try:
        base = _mem.get(int(chat_id))
        if base is None and allow_db:
            base = _db_lang(int(chat_id))
            if base:
                with _lock:
                    _mem[int(chat_id)] = base
    except Exception as e:
        print(f"[Lang] lookup failed: {e}")
    try:
        import docubridge_lang as pr16      # present once PR #16 is merged
        stub = SimpleNamespace(language_code=base) if base else None
        got = pr16.get_lang(int(chat_id), user=stub)
        return got if got in LANGS else (base or "ru")
    except ImportError:
        return base or "ru"
    except Exception as e:
        print(f"[Lang] PR16 language module failed: {e}")
        return base or "ru"
