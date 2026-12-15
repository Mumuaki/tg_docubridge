# -*- coding: utf-8 -*-
"""Client Telegram profile (@username, first/last name) by chat id, for manager cards.

Remembered in memory from every incoming private update (same hook as the language,
docubridge_clang.note_user). After a restart the @username is looked up in start_events
(saved on /start); the name then falls back to the order data. No schema change.
"""
import threading
from typing import Dict, Optional

_mem: Dict[int, Dict[str, Optional[str]]] = {}
_MEM_MAX = 20000
_lock = threading.Lock()


def _s(v) -> Optional[str]:
    return v.strip() if isinstance(v, str) and v.strip() else None


def note_user(chat_id, user) -> None:
    """Remember the sender's profile. Never raises."""
    try:
        if chat_id is None or user is None:
            return
        cid = int(chat_id)
        prof = {
            "username": _s(getattr(user, "username", None)),
            "first_name": _s(getattr(user, "first_name", None)),
            "last_name": _s(getattr(user, "last_name", None)),
        }
        if not any(prof.values()):
            return
        with _lock:
            if len(_mem) >= _MEM_MAX and cid not in _mem:
                _mem.clear()
            _mem[cid] = prof
    except Exception as e:
        print(f"[Profile] note_user skipped: {e}")


def _db_username(chat_id: int) -> Optional[str]:
    try:
        from docubridge_db import db_run, get_conn, return_conn, DB_URL
        if not DB_URL:
            return None

        def _do(conn):
            cur = conn.cursor()
            cur.execute(
                "SELECT username FROM start_events WHERE chat_id = %s AND username IS NOT NULL "
                "ORDER BY id DESC LIMIT 1",
                (int(chat_id),),
            )
            row = cur.fetchone()
            cur.close()
            return row[0] if row else None

        return db_run("profile_username", _do, None, True,
                      getconn=lambda: get_conn(), putconn=lambda c: return_conn(c))
    except Exception as e:
        print(f"[Profile] username lookup failed: {e}")
        return None


def client_label(chat_id: int, user=None, fallback_name: Optional[str] = None,
                 allow_db: bool = True) -> str:
    """«@username Имя Фамилия» / «@username» / «Имя Фамилия» / fallback / «—»."""
    username = first = last = None
    if user is not None:
        username = _s(getattr(user, "username", None))
        first = _s(getattr(user, "first_name", None))
        last = _s(getattr(user, "last_name", None))
    if not (username or first or last):
        with _lock:
            prof = dict(_mem.get(int(chat_id)) or {})
        username, first, last = prof.get("username"), prof.get("first_name"), prof.get("last_name")
    if not username and allow_db:
        username = _s(_db_username(chat_id))
    name = " ".join(p for p in (first, last) if p) or _s(fallback_name)
    parts = [f"@{username}" if username else "", name or ""]
    return " ".join(p for p in parts if p) or "—"


def reply_hint(chat_id: int) -> str:
    return f"Ответить клиенту: /reply {chat_id} "
