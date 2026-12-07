# -*- coding: utf-8 -*-
"""One reminder per chat for abandoned orders (Render free: 1 gunicorn worker,
kept awake by UptimeRobot → a daemon thread checking every few minutes is enough).

Env (optional):
  DOCUBRIDGE_REMINDERS=0          — disable
  DOCUBRIDGE_REMIND_AFTER_MIN=90  — idle minutes before the reminder

The reminder is a short message with «▶️ Продолжить» / «💬 Есть вопрос»; the step itself is sent
again only when «Продолжить» is pressed (docubridge_funnel.reminder_go_cb).
Quiet hours: a reminder that would go out 21:00–09:00 Europe/Kyiv waits until 10:00 Kyiv.
"""
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from docubridge_runtime import *  # noqa: F401,F403
from docubridge_funnel import REMIND_STATES, STEP_TITLES_RU
from docubridge_clang import get_lang as get_client_lang
from docubridge_helpers import _display_tz
from docubridge_quote_texts import reminder_text, BTN_REMIND_GO, BTN_REMIND_ASK, REMIND_CB_GO, REMIND_CB_ASK

REMIND_AFTER_MIN = int(os.getenv("DOCUBRIDGE_REMIND_AFTER_MIN", "90") or 90)
REMIND_MAX_AGE_H = 48  # older stuck chats (e.g. the old city-first funnel) are never pinged
CHECK_EVERY_S = 300
QUIET_FROM_H = 21     # Europe/Kyiv: no reminders from 21:00 …
QUIET_TO_H = 9        # … until 09:00; those that fell into the night go out at RESUME_H
RESUME_H = 10


def _now() -> datetime:
    return datetime.now(timezone.utc)


def in_quiet_hours(when: datetime) -> bool:
    h = when.astimezone(_display_tz()).hour
    return h >= QUIET_FROM_H or h < QUIET_TO_H


def reminder_send_time(due: datetime) -> datetime:
    """Earliest moment a reminder that became due at `due` may be sent (aware datetimes).
    Due in 21:00–09:00 Kyiv → 10:00 Kyiv (next morning when due after 21:00)."""
    tz = _display_tz()
    local = due.astimezone(tz)
    if local.hour >= QUIET_FROM_H:
        local = local + timedelta(days=1)
    elif local.hour >= QUIET_TO_H:
        return due
    return local.replace(hour=RESUME_H, minute=0, second=0, microsecond=0)


def is_due(row: dict, now: datetime) -> bool:
    """Idle long enough (the query guarantees it) and the quiet-hours rule allows sending now."""
    if in_quiet_hours(now):
        return False
    updated = row.get("updated_at")
    if updated is None or getattr(updated, "tzinfo", None) is None:
        return True
    return now >= reminder_send_time(updated + timedelta(minutes=REMIND_AFTER_MIN))


def reminder_keyboard(state: str, lang: str):
    from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
    lang = "uk" if lang == "uk" else "ru"
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton(BTN_REMIND_GO[lang], callback_data=REMIND_CB_GO + state),
           InlineKeyboardButton(BTN_REMIND_ASK[lang], callback_data=REMIND_CB_ASK + state))
    return kb


def send_reminder(chat_id: int, state: str) -> None:
    """Short text + two inline buttons. The step itself is NOT re-sent here."""
    lang = get_client_lang(chat_id, allow_db=True)
    text = reminder_text(state, lang, STEP_TITLES_RU)
    save_message(chat_id, None, text)
    bot.send_message(chat_id, text, reply_markup=reminder_keyboard(state, lang))


def reminders_enabled() -> bool:
    return os.getenv("DOCUBRIDGE_REMINDERS", "1").strip().lower() not in {"0", "false", "no", "off"}


def run_reminders_once(now: Optional[datetime] = None) -> int:
    """Send due reminders; returns how many were sent."""
    now = now or _now()
    if in_quiet_hours(now):
        return 0          # nothing is claimed: the chats stay candidates and go out at 10:00 Kyiv
    sent = 0
    for row in find_reminder_candidates(REMIND_STATES, REMIND_AFTER_MIN, REMIND_MAX_AGE_H):
        chat_id, state = int(row["chat_id"]), row["state"]
        if ADMIN_CHAT_ID and chat_id == int(ADMIN_CHAT_ID):
            continue
        if not is_due(row, now):
            continue
        if not claim_reminder(chat_id, state):
            continue
        try:
            send_reminder(chat_id, state)
            sent += 1
            print(f"[Remind] chat={chat_id} reminded on {state}")
        except Exception as e:  # user blocked the bot, etc. — already marked, never retried
            print(f"[Remind] chat={chat_id} send failed: {e}")
    return sent


_thread_lock = threading.Lock()
_thread = None
_thread_pid = None
_last_tick = 0.0          # heartbeat of the loop (time.time()), for /health


def _loop(initial_delay: float = 60.0):
    global _last_tick
    _last_tick = time.time()
    time.sleep(initial_delay)
    while True:
        _last_tick = time.time()
        try:
            run_reminders_once()
        except Exception as e:  # never let the thread die
            print(f"[Remind] loop error: {e}")
        _last_tick = time.time()
        time.sleep(CHECK_EVERY_S)


def start_reminder_thread():
    """Start the reminder loop — exactly one per process (lock + PID check).

    After a fork the parent's thread does not exist in the child, so a PID change
    always starts a fresh thread here. Double sends across processes are prevented
    in the DB by claim_reminder()."""
    global _thread, _thread_pid
    if not reminders_enabled():
        print("[Remind] disabled (DOCUBRIDGE_REMINDERS=0)")
        return None
    pid = os.getpid()
    with _thread_lock:
        if _thread is not None and _thread_pid == pid and _thread.is_alive():
            return _thread
        t = threading.Thread(target=_loop, name="docubridge-reminders", daemon=True)
        t.start()
        _thread, _thread_pid = t, pid
    print(f"[Remind] thread started (pid {pid}): after {REMIND_AFTER_MIN} min idle, "
          f"max age {REMIND_MAX_AGE_H} h, once per chat")
    return t


def reminder_health() -> str:
    """'disabled' | 'alive' | 'dead' (not started in this process, died, or hung)."""
    if not reminders_enabled():
        return "disabled"
    t = _thread
    if t is None or _thread_pid != os.getpid() or not t.is_alive():
        return "dead"
    if time.time() - _last_tick > CHECK_EVERY_S * 2 + 120:
        return "dead"
    return "alive"
