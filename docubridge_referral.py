# -*- coding: utf-8 -*-
"""Referral link offer: once per ticket, when the shipment reaches the final status «delivered».

The link carries a personal opaque code (ref_<code>), not the Telegram id. No bonuses or
discounts are promised anywhere in the text. Language: order payload 'lang' (set by the
language module when present) → Telegram language_code saved at /start → Russian.
"""
from typing import Dict, Optional

from docubridge_runtime import *  # noqa: F401,F403
from docubridge_source import ref_link, referral_text, norm_lang

FINAL_STATUS = "delivered"


def pick_lang(payload: Optional[Dict], chat_id: int) -> str:
    lang = (payload or {}).get("lang")
    if lang:
        return norm_lang(lang)
    row = get_user_source(chat_id) or {}
    return norm_lang(row.get("lang"))


def maybe_offer_referral(row: Dict) -> bool:
    """row = shipment row after the status update. True if the message was sent now."""
    ticket, chat_id = row.get("ticket"), row.get("chat_id")
    if not ticket or not chat_id:
        return False
    code = get_or_create_ref_code(int(chat_id))
    if not code:
        print(f"[Referral] {ticket}: no ref code (DB) — offer skipped")
        return False
    if not claim_referral_offer(ticket, int(chat_id), code):
        return False   # already offered (or DB unavailable) — never twice
    text = referral_text(ticket, ref_link(code), pick_lang(row.get("payload"), int(chat_id)))
    try:
        bot.send_message(int(chat_id), text, disable_web_page_preview=True)
    except Exception as e:
        print(f"[Referral] {ticket}: send failed ({e}) — claim released")
        release_referral_offer(ticket)
        return False
    try:
        save_message(int(chat_id), None, text)
    except Exception:
        pass
    print(f"[Referral] {ticket}: offer sent to chat {chat_id}")
    return True
