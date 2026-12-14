# Метки источников в ссылках на @islogix_bot

Формат `https://t.me/islogix_bot?start=<параметр>`; Telegram: 1–64 символа `A-Za-z0-9_-`.

| Что | Параметр | Пример |
|---|---|---|
| Маршрут (как раньше) | `ua_ru` `ua_by` `ru_ua` `by_ua` | `?start=ua_ru` |
| Telegram Ads, номер объявления | `tg_ads_<n>` | `?start=tg_ads_3` |
| Telegram-группа/чат | `tggroup_<имя>` | `?start=tggroup_ukr-sk` |
| Facebook-группа/пост | `fb_<имя>` | `?start=fb_ukr-bratislava` |
| Страница сайта | `site_<страница>` | `?start=site_main` |
| SEO-статья | `seo_<slug>` | `?start=seo_otpravka-dokumentov-v-rf` |
| Партнёр | `partner_<код>` (`/partnerlink <код>`) | `?start=partner_acme-notary` |
| Реферал клиента | `ref_<код>` (бот выдаёт после доставки) | `?start=ref_k3m9x2ab` |
| Маршрут + источник | `<маршрут>__<источник>` (два подчёркивания) | `?start=ua_ru__seo_otpravka-dokumentov-v-rf` |

Имена: латиница в нижнем регистре, цифры, `_` и `-`. Регистр не важен (хранится в нижнем).
Источник = первое касание чата; последняя ссылка остаётся в `ref`. Неизвестный параметр сохраняется как есть
(`start_events.payload`, `ref`), в статистике идёт как «Неизвестная метка».
