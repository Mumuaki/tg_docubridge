# -*- coding: utf-8 -*-
"""/reply — a manager answers a client through the bot.

  /reply <chat_id> <text>     text = everything after chat_id (multi-line allowed), sent as written
  /reply <text>               as a Telegram reply to a manager card that shows «Chat ID: …»:
                              the chat id is taken from that card

Who may use it: the admin and LEADS_MANAGER_IDS (can_manage, by from_user.id) — in the private
chat with the bot and in the leads group (GROUP_COMMANDS in docubridge_notify). Anyone else is
ignored. The text goes to the client without prefix and without parse_mode.
Imported from docubridge_handlers before the catch-all handler.
"""
import re
from typing import Optional, Tuple

from docubridge_runtime import *  # noqa: F401,F403
from docubridge_helpers import KNOWN_COMMANDS
from docubridge_notify import can_manage

KNOWN_COMMANDS.add("reply")

TEXT_LIMIT = 4096
USAGE = (
    "Использование: /reply <chat_id> <текст>\n"
    "Текст — всё после chat_id, можно в несколько строк; клиент получит его как есть.\n"
    "Пример: /reply 123456789 Здравствуйте! Отвечаем на ваш вопрос.\n"
    "Или ответьте (reply) на карточку с «Chat ID: …» командой /reply <текст>."
)
_CMD_RE = re.compile(r"^/reply(?:@\w+)?(?:\s+(.*))?$", re.S | re.I)
_ID_RE = re.compile(r"^(-?\d+)(?:\s+(.*))?$", re.S)
_CARD_ID_RE = re.compile(r"Chat ID:\s*(-?\d+)")


def _card_chat_id(message) -> Optional[int]:
    rt = getattr(message, "reply_to_message", None)
    if rt is None:
        return None
    for field in ("text", "caption"):
        m = _CARD_ID_RE.search(getattr(rt, field, None) or "")
        if m:
            return int(m.group(1))
    return None


def parse_reply(message) -> Tuple[Optional[int], Optional[str], Optional[str]]:
    """Returns (chat_id, text, error). error is a hint for the manager."""
    m = _CMD_RE.match((getattr(message, "text", None) or "").strip())
    rest = (m.group(1) or "") if m else ""
    if not rest.strip():
        cid = _card_chat_id(message)
        return (cid, None, "Нет текста ответа.") if cid else (None, None, "Не указан chat_id и текст.")
    idm = _ID_RE.match(rest)
    if idm:
        cid = int(idm.group(1))
        body = idm.group(2) or ""
        if not body.strip():
            return cid, None, "Нет текста ответа."
        return cid, body, None
    cid = _card_chat_id(message)
    if cid is not None:
        return cid, rest, None
    return None, None, "Первым после /reply должен быть числовой chat_id клиента."


def _error_text(e) -> str:
    desc = str(getattr(e, "description", None) or e)
    low = desc.lower()
    if "blocked" in low:
        why = "клиент заблокировал бота"
    elif "chat not found" in low:
        why = "чат не найден (клиент не запускал бота или неверный chat_id)"
    elif "deactivated" in low:
        why = "аккаунт клиента удалён"
    elif "bot can't initiate" in low or "can't initiate" in low:
        why = "бот не может первым написать этому пользователю"
    else:
        why = desc[:200]
    return f"❌ Не отправлено: {why}."


def send_reply(chat_id: int, text: str) -> Tuple[bool, str]:
    if chat_id == 0:
        return False, "❌ Не отправлено: неверный chat_id."
    if len(text) > TEXT_LIMIT:
        return False, f"❌ Не отправлено: текст длиннее {TEXT_LIMIT} символов ({len(text)})."
    try:
        bot.send_message(chat_id, text)
    except Exception as e:
        return False, _error_text(e)
    try:
        save_message(chat_id, None, text)
    except Exception as e:
        print(f"[Reply] save_message failed for chat {chat_id}: {e}")
    return True, f"✅ Отправлено в {chat_id}"


@bot.message_handler(commands=["reply"],
                     func=lambda m: can_manage(getattr(m.from_user, "id", None)))
def reply_cmd(message):
    by = getattr(message.from_user, "id", None)
    chat_id, text, err = parse_reply(message)
    if err:
        print(f"[Reply] chat={chat_id if chat_id is not None else '-'} by={by} bad_args")
        bot.send_message(message.chat.id, f"{err}\n\n{USAGE}")
        return
    ok, msg = send_reply(chat_id, text)
    print(f"[Reply] chat={chat_id} by={by} {'ok' if ok else 'err'}")
    bot.send_message(message.chat.id, msg)
