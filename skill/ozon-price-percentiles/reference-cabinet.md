# Ozon Cabinet: общие эндпоинты и правила

## Конфиг

```js
window.__OZON_CABINET_CONFIG = {
  companyId: '<ozon.company_id>',
  organisationId: '<ID организации в рекламном кабинете>',
};
```

- `companyId` — `ozon.company_id` из `config.json`; подставляется в
  `x-o3-company-id`.
- `organisationId` — ID организации в рекламном кабинете. Виден в `site_network`
  на странице «Продвижение → Аналитика продвижения»: заголовок
  `x-adv-current-organisation` или путь
  `/performance-api/seller-api/adv-api/v1/organisation/{id}/access_type`.
- Для финансовых отчётов достаточно `companyId`; для `performance-api` нужен
  ещё `organisationId`.
- Старое имя `window.__OZON_PRICE_CONFIG` поддерживается для совместимости.

## Заголовки финансовых запросов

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

## Заголовки рекламной аналитики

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

## Список справочных отчётов о реализации

```http
GET /api/site/self-gateway/finance/documents/realization/reference?from=YYYY-MM-DD&to=YYYY-MM-DD
```

Ответ: `documents[]` с полями `id`, `date`, `name`, `file_name`,
`document_type.code`.

Типы отчётов:

- `RealizationReportByPostingBillingByExternalId` — позаказный отчёт
  (Справочные). В 2025-12 — 2026-11 использовался именно он.
- `RealizationReportGeneralBillingByExternalId` — помесячный «Отчет о реализации
  товара» (Закрывающие). Его ID обычно берут из списка закрывающих документов.
- В старых месяцах может встречаться версия без `ByExternalId` — бери код
  из документа, а не из константы.

## Скачивание self-report

1. `POST /api/site/self-reports/api/reports/ask`

```json
{
  "report_id": 12345678901234,
  "report_type": "RealizationReportGeneralBillingByExternalId",
  "language": "ru",
  "filename": "Отчет о реализации товара_20260131.xlsx"
}
```

2. `GET /api/site/self-reports/api/reports/{id}/status?report_type=...&language=ru&filename=...`

Статусы: `Pending`, `Ready`, `Failed`.

3. `GET /api/site/self-reports/api/reports/{id}/download?report_type=...&language=ru&filename=...&file_name=...`

**Важно:** в URL скачивания должны быть оба параметра — `filename` и
`file_name`. Без `file_name` Ozon возвращает 400
`The request is invalid.`; если отчёт ещё не готов, возможен 404.

## Произвольные документы

Выкупы, возвраты, компенсации, взаиморасчёты и лояльность партнёров качаются
по своим URL из `site_network` / `window.__MODULE_STATE__` /
`window.__INITIAL_STATE__`. Для них удобно использовать
`window.__ozonCabinet.fetchBytes(url)` — он добавит финансовые заголовки
и cookie страницы.

## DOM-снимок

- Один файл: `site_capture` с `selector="#ozdump"`, затем
  `ozon_decode_capture.py`.
- Несколько файлов: в `<pre id="ozdump">` складываются блоки
  `@@@FILE:имя@@@` + base64, затем `ozon_decode_batch.py`.
- JSON: `dumpJson(payload, 'promodump')`, затем
  `ozon_decode_capture.py ... --id promodump`.

## Общие грабли

- **Никогда не нажимать кнопки «Скачать» в интерфейсе Ozon.**
- Не использовать `pageSize > 100` в `/adrev/v1/stats`.
- Не смешивать `PROMOTION_TYPE_COST_PER_CLICK` с его подтипами
  `TOP_PROMOTION` и `STENCILS` в одном запросе.
- Формат отчётов Ozon меняется; парсеры должны искать колонки по заголовкам.
- После перезагрузки вкладки или перехода объекты `window.__ozonCabinet` /
  `window.__ozonPrice` теряются — загрузите core/расширение заново.
- Суммы по SKU могут отличаться от итогов Ozon на 1–2 копейки из-за округления.
