# Ozon: справочник по API, отчётам и выгрузке

Общие эндпоинты, заголовки и правила работы с self-reports — в
`reference-cabinet.md`. Ниже — специфика цен и «Оплаты за клик».

## Где в кабинете

| Что | Раздел Ozon Seller |
|---|---|
| Позаказные отчёты о реализации (Справочные) | Финансы → Документы → Отчёты о реализации → Справочные |
| Помесячные отчёты о реализации (Закрывающие) | Финансы → Документы → Отчёты о реализации → Закрывающие |
| Аналитика продвижения | Продвижение → Аналитика продвижения |
| Юнит-экономика | Финансы → Экономика магазина → Юнит-экономика |

Прямые адреса:

- `https://seller.ozon.ru/app/finances/documents?type=realizationReports&year=YYYY&tab=closingDocuments`
- `https://seller.ozon.ru/app/finances/documents?type=realizationReports&year=YYYY&tab=informationalDocuments`
- `https://seller.ozon.ru/app/advertisement/product/overview`

## ID кабинета и организации

- `companyId` — `ozon.company_id` из `config.json`; подставляется в заголовок
  `x-o3-company-id`.
- `organisationId` — ID организации в рекламном кабинете. Его видно в сетевых
  запросах на странице «Продвижение → Аналитика продвижения»:
  - заголовок `x-adv-current-organisation`;
  - путь `/performance-api/seller-api/adv-api/v1/organisation/{id}/access_type`;
  - запрос `/performance-api/seller-api/adv-api/v2/campaign/budget_limits`.
- ID организации может отличаться от ID компании. Не подставляй `companyId`
  в `x-adv-current-organisation`.

## Отчёты о реализации

### Список позаказных отчётов

```http
GET /api/site/self-gateway/finance/documents/realization/reference?from=YYYY-MM-DD&to=YYYY-MM-DD
```

Заголовки:

```json
{
  "accept": "application/json, text/plain, */*",
  "x-app-type": "sc",
  "x-o3-app-name": "seller-ui",
  "x-o3-company-id": "<companyId>",
  "x-o3-language": "ru",
  "x-o3-page-type": "finances-other"
}
```

Ответ содержит массив `documents`. У документа есть:

- `id` — ID отчёта;
- `date` — дата формирования (`YYYY-MM-DDT00:00:00`);
- `name` — «Позаказный отчет о реализации»;
- `file_name` — имя xlsx;
- `document_type.code` — например,
  `RealizationReportByPostingBillingByExternalId`.

Для периода 2025-12 — 2026-11 у всех месяцев был код
`RealizationReportByPostingBillingByExternalId`. В более старых месяцах
(например, 2025-01 — 2025-06) может встречаться
`RealizationReportByPostingBilling` — бери код из документа, а не из константы.

### Скачивание отчёта через self-reports API

Порядок:

1. `POST /api/site/self-reports/api/reports/ask`

```json
{
  "report_id": 12345678901234,
  "report_type": "RealizationReportByPostingBillingByExternalId",
  "language": "ru",
  "filename": "Позаказный отчет о реализации_20260131.xlsx"
}
```

2. Опрос статуса:

```http
GET /api/site/self-reports/api/reports/{id}/status?report_type=...&language=ru&filename=...
```

Ответ: `{"status":"Pending"}`, затем `{"status":"Ready"}` или
`{"status":"Failed"}`.

3. Скачивание:

```http
GET /api/site/self-reports/api/reports/{id}/download?report_type=...&language=ru&filename=...&file_name=...
```

**Важно:** в URL должны быть оба параметра — `filename` и `file_name` с одним
и тем же именем файла. Без `file_name` Ozon возвращает 400
`The request is invalid.` Если отчёт ещё не сгенерирован, с `file_name`
может вернуться 404.

Ответ — бинарный xlsx. Его не нужно отдавать браузеру как ссылку: сохрани
`ArrayBuffer` в памяти страницы, затем положи base64 в DOM и забери
`site_capture` (так делает `scripts/ozon_price_bridge.js`).

### Помесячный «Отчет о реализации товара»

Тот же self-reports API, но:

- `report_type`: `RealizationReportGeneralBillingByExternalId`;
- `filename`: `Отчет о реализации товара_YYYYMMDD.xlsx`;
- ID берётся из списка закрывающих документов (вкладка `closingDocuments`)
  или из `window.__MODULE_STATE__`/сетевых запросов. Для проверенных месяцев
  ID совпадал с ID позаказного отчёта из `reference`, но лучше сверяться
  со списком документов текущего месяца.

Данные помесячного и позаказного отчётов по ценам и количеству совпадают:
проверено для 2025-12 и 2026-07 (распределение цен с учётом количества и сумма
реализации одинаковы). Парсер `ozon_price_percentiles.py` поддерживает оба
формата и берёт позаказный отчёт, если в папке месяца есть оба.

## Структура отчёта о реализации

Верхняя часть листа:

- строка с номером и датой отчёта: «Отчет о реализации № … от …»;
- период: «Реализация товаров за период с ДД.ММ.ГГГГ по ДД.ММ.ГГГГ»;
- строка с «Артикул», «SKU», «Название товара»;
- следующая строка — реальные названия колонок:
  `Реализовано на сумму, руб.`, `Кол-во`, `Цена реализации, руб.`,
  `Возвращено на сумму, руб.` и т. д.;
- ниже — строка нумерации колонок (`1`, `2`, `3`, …), затем данные.

Колонки, которые нужны анализу:

- `Артикул` — артикул продавца;
- `SKU` — Ozon SKU;
- `Название товара`;
- `Реализовано на сумму, руб.`;
- первая `Кол-во` — проданное количество;
- первая `Цена реализации, руб.` — цена реализации;
- `Возвращено на сумму, руб.`;
- вторая `Кол-во` и вторая `Цена реализации, руб.` — возвраты.

Строки данных начинаются с числового `№ п/п`. После данных идут итоговые
строки («Итого», «Всего», «М.П.») — на них парсер останавливается.

### Изменение формата

- декабрь 2025 — июнь 2026: 25 колонок, есть `Баллы за скидки`,
  `Цена до скидок по поручению продавца`, `Вознаграждение за продажу`
  и другие справочные колонки;
- июль 2026 — ноябрь 2026: 17 колонок, часть справочных колонок исчезла.

Поэтому нельзя привязываться к номерам колонок. `ozon_price_percentiles.py`
ищет колонки по названиям в строках заголовка, а не по индексам.

## Аналитика «Оплата за клик»

### Запрос

```http
POST /performance-api/seller-api/adv-performance-adrev/adrev/v1/stats
```

Заголовки:

```json
{
  "accept": "application/json, text/plain, */*",
  "content-type": "application/json",
  "x-adv-current-organisation": "<organisationId>",
  "x-o3-app-name": "performance-sc",
  "x-o3-company-id": "<companyId>",
  "x-o3-language": "ru"
}
```

Тело:

```json
{
  "filters": {
    "promotionTypes": ["PROMOTION_TYPE_COST_PER_CLICK"],
    "dateBoundsFormatted": {
      "from": "2025-12-01T00:00:00+03:00",
      "to": "2025-12-31T23:59:59+03:00"
    },
    "platform": ["OZON", "OZON_SELECT"]
  },
  "groupBy": "GROUP_BY_SKU",
  "page": "1",
  "pageSize": "100",
  "sortBy": { "sortBy": "SORT_BY_INVALID", "desc": true },
  "disableModelAttribution": false,
  "enableAutopilotGrouping": false
}
```

Ответ:

```json
{
  "objects": [
    {
      "name": "Итого",
      "metrics": { "expenses": 1234.56, "sales": 10000, "clicks": 100, "views": 5000, "orders": 5 }
    },
    {
      "name": "Название товара",
      "subname": "1234567890",
      "metrics": {
        "expenses": 123.45,
        "sales": 1000,
        "clicks": 10,
        "views": 500,
        "orders": 1,
        "drr": 12.345
      }
    }
  ],
  "total": "1"
}
```

- `subname` — SKU, по нему агрегируем;
- `name` — название товара;
- `metrics.expenses` — расход, ₽;
- `metrics.sales` — «Продажи в продвижении», ₽;
- `metrics.clicks`, `metrics.views`, `metrics.orders`, `metrics.drr`;
- объект с `name: "Итого"` нужно отбрасывать при агрегации по SKU;
- `total` — количество SKU-строк (без «Итого»);
- `pageSize` — не больше 100. При `1000` Ozon вернул 400
  «Передано некорректное значение».

### Типы продвижения

| Код | Название в интерфейсе |
|---|---|
| `PROMOTION_TYPE_COST_PER_CLICK` | Оплата за клик (весь инструмент) |
| `PROMOTION_TYPE_TOP_PROMOTION` | Оплата за клик: поиск |
| `PROMOTION_TYPE_STENCILS` | Оплата за клик: поиск и рекомендации |
| `PROMOTION_TYPE_SEARCH_PROMO`, `PROMOTION_TYPE_SEARCH_PROMO_ALL_SKU`, `PROMOTION_TYPE_OVERTOP` | другие инструменты/размещения, в этот отчёт не входят |

`PROMOTION_TYPE_COST_PER_CLICK` — агрегат «Оплата за клик: поиск» +
«Оплата за клик: поиск и рекомендации». Проверено: сумма расходов по
`TOP_PROMOTION` и `STENCILS` совпадает с расходом по `COST_PER_CLICK`.
Не запрашивай `COST_PER_CLICK` вместе с подтипами — будет ошибка или двойной счёт.

### Атрибуция продаж

Ozon может вернуть строку по SKU только с `orders`/`sales` без показов, кликов
и расхода. Это атрибутированные продажи: строка в отчёте есть, но фактического
списания за клики в этом месяце нет. В файле такой товар помечается «Да» (он
присутствует в отчёте), при этом расход = 0 ₽. Это не ошибка.

## Юнит-экономика (выручка для ДРР)

Ozon считает ДРР от выручки по **предельной цене**, а не от «Цены реализации»
(суммы, которую платит покупатель). В юнит-экономике эта выручка — поле
`total_sales_amount`: «Продажи» с бонусами и соинвестированием. У «Предельной
цены» в личном кабинете есть отдельная колонка, но это текущая настройка,
а не историческая база за период.

Эндпоинт:

```http
POST /api/site/self-unit-economics-gateway/items/page
```

Тело:

```json
{
  "period_begin": "2026-11-01",
  "period_end": "2026-11-30",
  "sorting": { "type": "ByGeneralProfit", "direction": "Desc" },
  "pagination": { "page_number": 1, "page_size": 1000 },
  "expenses_type": "General"
}
```

Ответ: `items[]` и `total_items_count`. Для каждого товара:

- `item_id.value` — SKU;
- `item.article`, `item.name`;
- `sales.total_sales_amount.amount` — выручка Ozon по предельной цене (база ДРР);
- `sales.revenue.amount` — выручка продавца;
- `sales.bonus` — баллы/бонусы Ozon;
- `sales.coinvestment.amount` — соинвестирование партнёров;
- `delivered_items_quantity.quantity` — доставлено, шт;
- `orders_quantity` — заказов, шт;
- `advertising.pay_per_click.amount` — расход на «Оплату за клик» (отрицательный).

Проверено на 2025-12 — 2026-11: по TRALA15 за ноябрь 2026
`advertising.pay_per_click.amount / sales.total_sales_amount.amount` даёт
8.87%, что совпадает с долей «Оплаты за клик» в «Юнит-экономике» Ozon.
Расчёт по выручке нетто даёт другую цифру — это подтверждает, что для ДРР
по методике Ozon нужна предельная цена.

`current_price` в ответе — текущая предельная цена, она может не совпадать
с ценой на момент продажи. Для исторического периода используй
`total_sales_amount`, а не `current_price × количество`.

Официальные материалы Ozon:

- [«Что такое ДРР на Ozon и как её считать»](https://seller.ozon.ru/media/boost/chto-takoe-drr-na-ozon/) — «ДРР в продвижении» и «ДРР (общий)».
- [«Аналитика продвижения»](https://seller-edu.ozon.ru/how-to-sell-effectively/advertising-of-goods/analitika-prodvizheniya) — «Для расчёта берём предельную цену».

## Что не использовать

- **Кнопки «Скачать» в интерфейсе Ozon** — открывают системный диалог Chrome.
  Вся выгрузка идёт через `fetch`/XHR и `site_capture`.
- `pageSize > 100` в `/adrev/v1/stats`.
- Одновременную передачу `PROMOTION_TYPE_COST_PER_CLICK` и его подтипов.
- Фиксированные индексы колонок отчёта о реализации.
- «Цену реализации» / выручку нетто как знаменатель ДРР по методике Ozon:
  она считается от предельной цены.

## Диагностика

| Симптом | Что проверить |
|---|---|
| `400 The request is invalid.` при скачивании | В URL скачивания есть `file_name`? |
| `404` при скачивании | Отчёт сгенерирован? Статус `Ready`? Совпадает `report_type`? |
| `reference` возвращает пустой список | Год/период, вкладка «Справочные», вкладка `seller.ozon.ru` под правильным кабинетом |
| `site_inject` вернул `null` после bridge | Это нормально: проверь `window.__ozonPrice` |
| `window.__ozonPrice` исчез | Вкладку перезагрузили или перешли; загрузи bridge заново |
| `stats` вернул 400 «Передано некорректное значение» | `pageSize` > 100 или неверная комбинация `promotionTypes` |
| `stats` возвращает 0 строк | Проверь `organisationId`, период и `promotionTypes` |
| Процентили пустые | В месяце не было реализованных продаж по SKU; проверь отчёт и возвраты |
| Сумма расходов по SKU не сходится с итогом Ozon на копейки | Округление в API; это нормально |

## Где взять отчёты, если нет DSH

Можно скачать вручную:

- «Справочные» → «Позаказный отчет о реализации» за нужные месяцы;
- или «Закрывающие» → «Отчет о реализации товара».

Положи файлы в `Документы Ozon/YYYY-MM/` или `Документы Ozon/YYYY/MM/`
и запусти `scripts/ozon_price_percentiles.py`. Аналитику «Оплата за клик» без
браузерного моста можно выгрузить из интерфейса Ozon в JSON/CSV и привести
к формату `ozon_promo_ppc_<start>_<end>.json` с ключами
`months -> <YYYY-MM> -> rows[]`, где у каждой строки есть `sku`, `name`,
`expenses`, `clicks`, `views`, `orders`, `sales`.
