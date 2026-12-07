# -*- coding: utf-8 -*-
"""RU / UA texts for the quote message, its inline buttons and the abandoned-order reminders.

Language keys: 'ru', 'uk'. Numbers (price, envelope limit) are NEVER written here: they come from
docubridge_helpers.PRICE_ORDINARY_EUR / ENVELOPE_MAX_G at format time.
"""
from typing import Dict

from docubridge_helpers import PRICE_ORDINARY_EUR, ENVELOPE_MAX_G

# ---------- callback data ----------
QUOTE_CB_APPLY = "quote_apply"
QUOTE_CB_MANAGER = "quote_manager"
QUOTE_CB_BACK = "quote_back"
QUOTE_CB_MENU = "quote_menu"
QUOTE_CALLBACKS = (QUOTE_CB_APPLY, QUOTE_CB_MANAGER, QUOTE_CB_BACK, QUOTE_CB_MENU)
REMIND_CB_GO = "rem:go:"      # + state
REMIND_CB_ASK = "rem:ask:"    # + state

# ---------- quote message ----------
# First sentence of the closing paragraph is a separate constant: the owner may change it
# (the tariff is flat today; whether the price depends on anything else is being clarified).
QUOTE_PRICE_BASIS = {
    "ru": "Цена зависит от веса конверта.",
    "uk": "Ціна залежить від ваги конверта.",
}
QUOTE_CLOSING = {
    "ru": "Чтобы оформить, нажмите кнопку ниже: спросим города, имя и телефон, это около минуты.",
    "uk": "Щоб оформити, натисніть кнопку нижче: запитаємо міста, ім'я та телефон, це близько хвилини.",
}

QUOTE_PRICE_LINE = {
    "ru": "Стоимость: {price} евро за конверт до {max_g} г, независимо от количества листов.",
    "uk": "Вартість: {price} євро за конверт до {max_g} г, незалежно від кількості аркушів.",
}
QUOTE_PRICE_OVER = {            # > 0,5 кг: unchanged RU branch, UA mirror of it
    "ru": "Ориентировочная стоимость: по согласованию",
    "uk": "Орієнтовна вартість: за домовленістю",
}

QUOTE_LABELS: Dict[str, Dict[str, str]] = {
    "ru": {"title": "📋 Предварительный расчёт", "role": "Роль", "route": "Маршрут", "doc": "Тип документа",
           "vol": "Объём", "pages": "л. A4", "g": "г", "eta": "Срок: ориентировочно {n} рабочих дней",
           "eta_none": "Срок: требует подтверждения маршрута", "note": "Примечание"},
    "uk": {"title": "📋 Попередній розрахунок", "role": "Роль", "route": "Маршрут", "doc": "Тип документа",
           "vol": "Обсяг", "pages": "арк. A4", "g": "г", "eta": "Термін: орієнтовно {n} робочих днів",
           "eta_none": "Термін: потребує підтвердження маршруту", "note": "Примітка"},
}
ROLE_UK = {"отправитель": "відправник", "получатель": "отримувач"}
COUNTRY_UK = {"Украина": "Україна", "Россия": "Росія", "Беларусь": "Білорусь"}
NOTE_UK = {
    "укажите вес или число листов": "вкажіть вагу або кількість аркушів",
    "вес > 0,5 кг — стоимость по согласованию": "вага > 0,5 кг — вартість за домовленістю",
}

BTN_QUOTE_APPLY = {"ru": "✅ Оформить заявку", "uk": "✅ Оформити заявку"}
BTN_QUOTE_MANAGER = {"ru": "💬 Спросить менеджера", "uk": "💬 Запитати менеджера"}
BTN_QUOTE_BACK = {"ru": "← Назад", "uk": "← Назад"}
BTN_QUOTE_MENU = {"ru": "В меню", "uk": "У меню"}

MANAGER_PREFIX_UK = ("Менеджер: {manager} — напишіть у будь-який момент.\n"
                     "Оформлення збережено, можна продовжити тут.")
STALE_BUTTON = {"ru": "Эта кнопка уже неактуальна.", "uk": "Ця кнопка вже неактуальна."}


def quote_closing(lang: str) -> str:
    return f"{QUOTE_PRICE_BASIS[lang]} {QUOTE_CLOSING[lang]}"


def quote_price_line(price: int, lang: str) -> str:
    return QUOTE_PRICE_LINE[lang].format(price=price, max_g=ENVELOPE_MAX_G)


# ---------- reminders ----------
BTN_REMIND_GO = {"ru": "▶️ Продолжить", "uk": "▶️ Продовжити"}
BTN_REMIND_ASK = {"ru": "💬 Есть вопрос", "uk": "💬 Є питання"}

REMINDER_GENERAL = {
    "ru": ("👋 Вы начали оформление доставки документов, но не закончили "
           "(остановились на шаге «{step}»).\n"
           "Всё сохранено — продолжим с того же места?"),
    "uk": ("👋 Ви почали оформлення доставки документів, але не завершили "
           "(зупинилися на кроці «{step}»).\n"
           "Усе збережено — продовжимо з того самого місця?"),
}
REMINDER_QUOTE = {
    "ru": ("Расчёт сохранён: {price} евро за конверт до {max_g} г. "
           "Оформить заявку можно за минуту. "
           "Если что-то непонятно, нажмите «Есть вопрос» — ответим в течение дня."),
    "uk": ("Розрахунок збережено: {price} євро за конверт до {max_g} г. "
           "Оформити заявку можна за хвилину. "
           "Якщо щось незрозуміло, натисніть «Є питання» — відповімо протягом дня."),
}
STEP_TITLES_UK = {
    "route_offer": "пропозиція",
    "ask_doc_type": "тип документа",
    "ask_volume": "вага",
    "quote_shown": "розрахунок ціни",
    "ask_from_city": "місто відправлення",
    "ask_to_city": "місто доставки",
    "ask_name": "ім'я",
    "ask_phone": "телефон",
    "confirm": "підтвердження",
}


def reminder_text(state: str, lang: str, step_titles_ru: Dict[str, str]) -> str:
    if state == "quote_shown":
        return REMINDER_QUOTE[lang].format(price=PRICE_ORDINARY_EUR, max_g=ENVELOPE_MAX_G)
    titles = STEP_TITLES_UK if lang == "uk" else step_titles_ru
    return REMINDER_GENERAL[lang].format(step=titles.get(state, state))
