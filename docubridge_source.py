# -*- coding: utf-8 -*-
"""Traffic-source labels in the /start deep-link, partner/referral links and their texts.

Scheme (Telegram allows 1–64 chars of A-Za-z0-9_- in `start=`):

    start=<route>                 ua_ru | ua_by | ru_ua | by_ua       (as before, = «route» kind)
    start=<source>                tg_ads_<n> | tggroup_<name> | fb_<name> | site_<page>
                                  | seo_<slug> | partner_<code> | ref_<code>
    start=<route>__<source>       route and source in one parameter, e.g. ua_ru__seo_otpravka-dokumentov
    start=dokumenty               old site showcase link («showcase» kind)
    anything else                 saved as is («unknown» kind), the bot shows the menu

`__` (double underscore) separates route from source: single `_` and `-` occur inside
codes and slugs, so they cannot be separators. Everything is matched case-insensitively
and stored lower-case; the raw /start text is always kept untouched in `ref` /
`start_events.payload`.
"""
import re
from typing import Dict, List, NamedTuple, Optional, Tuple

BOT_LINK = "https://t.me/islogix_bot"
ROUTE_SEP = "__"
START_PARAM_MAX = 64
RAW_STORE_MAX = 256          # hand-typed «/start …» text is cut here when stored

# route keys live in docubridge_helpers.START_PAYLOAD_ROUTES; copied as a tuple to stay import-free
ROUTE_KEYS = ("ua_ru", "ua_by", "ru_ua", "by_ua")

# prefix -> kind (order matters only for readability: prefixes do not overlap)
SOURCE_PREFIXES: Dict[str, str] = {
    "tg_ads_": "tg_ads",
    "tggroup_": "tggroup",
    "fb_": "fb",
    "site_": "site",
    "seo_": "seo",
    "partner_": "partner",
    "ref_": "ref",
}
KIND_LABELS_RU = {
    "tg_ads": "Telegram Ads",
    "tggroup": "Telegram-группы",
    "fb": "Facebook",
    "site": "Сайт",
    "seo": "SEO-статьи",
    "partner": "Партнёры",
    "ref": "Рефералы",
    "route": "Ссылка маршрута без метки",
    "showcase": "Витрина (dokumenty)",
    "direct": "Без метки",
    "unknown": "Неизвестная метка",
    "nodata": "Нет данных (чат без учёта источника)",
}
KIND_ORDER = ["tg_ads", "tggroup", "fb", "site", "seo", "partner", "ref",
              "route", "showcase", "direct", "unknown", "nodata"]

_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_PARAM_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class StartLink(NamedTuple):
    raw: str                      # /start text as typed, trimmed, capped at RAW_STORE_MAX
    route_key: Optional[str]      # ua_ru … or None
    source_key: str               # lower-case source code, 'direct' if none
    source_kind: str              # see KIND_LABELS_RU


def parse_start_payload(payload: Optional[str]) -> StartLink:
    raw = (payload or "").strip()[:RAW_STORE_MAX]
    key = raw.lower()
    if not key:
        return StartLink("", None, "direct", "direct")
    route: Optional[str] = None
    src = key
    if ROUTE_SEP in key:
        left, right = key.split(ROUTE_SEP, 1)
        if left in ROUTE_KEYS and right:
            route, src = left, right
    if route is None and src in ROUTE_KEYS:
        return StartLink(raw, src, src, "route")
    if src == "dokumenty":
        return StartLink(raw, route, src, "showcase")
    for prefix, kind in SOURCE_PREFIXES.items():
        rest = src[len(prefix):]
        if src.startswith(prefix) and rest and _CODE_RE.match(rest) and len(src) <= START_PARAM_MAX:
            return StartLink(raw, route, src, kind)
    return StartLink(raw, route, src[:START_PARAM_MAX], "unknown")


def build_start_param(source_key: str, route_key: Optional[str] = None) -> str:
    """`ua_ru__partner_acme` / `partner_acme`; ValueError when it does not fit Telegram's limits."""
    param = f"{route_key}{ROUTE_SEP}{source_key}" if route_key else source_key
    if route_key and route_key not in ROUTE_KEYS:
        raise ValueError(f"unknown route: {route_key}")
    if len(param) > START_PARAM_MAX or not _PARAM_RE.match(param):
        raise ValueError("start parameter must be 1–64 chars of A-Za-z0-9_-")
    return param


def deep_link(source_key: str, route_key: Optional[str] = None) -> str:
    return f"{BOT_LINK}?start={build_start_param(source_key, route_key)}"


def clean_code(code: Optional[str]) -> Optional[str]:
    """Partner/source code as typed by a manager → lower-case [a-z0-9_-], or None if unusable."""
    c = (code or "").strip().lower()
    return c if c and _CODE_RE.match(c) else None


def partner_link(code: str, route_key: Optional[str] = None) -> str:
    c = clean_code(code)
    if not c:
        raise ValueError("code: latin letters, digits, _ and - only")
    return deep_link("partner_" + c, route_key)


def ref_link(ref_code: str) -> str:
    return deep_link("ref_" + ref_code)


# ------------ client texts (RU / UA), neutral: no bonuses or discounts ------------

REFERRAL_TEXT = {
    "ru": (
        "Отправление {ticket} доставлено. Спасибо, что выбрали DocuBridge.\n\n"
        "Если кому-то из ваших знакомых тоже нужно отправить документы по нашим маршрутам, "
        "вы можете переслать им личную ссылку на бота:\n{link}"
    ),
    "uk": (
        "Відправлення {ticket} доставлено. Дякуємо, що обрали DocuBridge.\n\n"
        "Якщо комусь із ваших знайомих також потрібно надіслати документи за нашими маршрутами, "
        "ви можете переслати їм особисте посилання на бота:\n{link}"
    ),
}


def norm_lang(lang: Optional[str]) -> str:
    return "uk" if (lang or "").lower().startswith("uk") else "ru"


def lang_from_code(code: Optional[str]) -> Optional[str]:
    """Telegram language_code → 'uk' / 'ru'; None when Telegram sent none."""
    c = (code or "").strip().lower()
    if not c:
        return None
    return "uk" if c.startswith("uk") else "ru"


def referral_text(ticket: str, link: str, lang: Optional[str]) -> str:
    return REFERRAL_TEXT[norm_lang(lang)].format(ticket=ticket, link=link)


# ------------ stats formatting (pure) ------------

def _fmt_row(r: Dict) -> str:
    return (f"старт {r['starts']} ({r['start_chats']} чат.) · оффер {r['offer_chats']} · "
            f"расчёт {r['quote_events']} ({r['quote_chats']} чат.) · заявок {r['orders']}")


def group_by_kind(rows: List[Dict]) -> List[Dict]:
    acc: Dict[str, Dict] = {}
    for r in rows:
        a = acc.setdefault(r["kind"], {"kind": r["kind"], "starts": 0, "start_chats": 0, "offer_chats": 0,
                                       "quote_events": 0, "quote_chats": 0, "orders": 0})
        for f in ("starts", "start_chats", "offer_chats", "quote_events", "quote_chats", "orders"):
            a[f] += r[f]
    return sorted(acc.values(), key=lambda a: (KIND_ORDER.index(a["kind"]) if a["kind"] in KIND_ORDER else 99))


def format_source_lines(rows: List[Dict], days: int, detail: bool = True, top: int = 15) -> List[str]:
    """Lines for /stats (detail=True) and the daily digest (detail=False).
    rows: get_source_stats() result; attribution = the chat's FIRST touch."""
    if not rows:
        return []
    out = [f"Источники — первое касание чата ({days} дн.):"]
    for a in group_by_kind(rows):
        out.append(f"• {KIND_LABELS_RU.get(a['kind'], a['kind'])}: {_fmt_row(a)}")
    if detail:
        keyed = [r for r in rows if r["kind"] != "ref"]
        keyed.sort(key=lambda r: (-r["starts"], -r["orders"], r["key"]))
        if keyed:
            out += ["", f"По меткам (топ {min(top, len(keyed))} из {len(keyed)}):"]
            out += [f"• {r['key']}: {_fmt_row(r)}" for r in keyed[:top]]
        if any(r["kind"] == "ref" for r in rows):
            out.append("(ref_* свёрнуты в строку «Рефералы»)")
    return out
