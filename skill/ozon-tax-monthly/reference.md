# Ozon: справочник по документам и расчёту НПД

Общие заголовки, self-reports и грабли — в `reference-cabinet.md`;
общий слой — `scripts\bridge_core.js`.

## Эндпоинты

ID документов меняются; их бери из `window.__MODULE_STATE__`
(списки документов), `window.__INITIAL_STATE__` или `site_network`.
**Кнопки скачивания не нажимать** — только `fetch` и сохранение через DOM-снимок.

| Что | URL |
|---|---|
| Отчёт о реализации | `GET /api/site/self-reports/api/reports/{id}/download?report_type=RealizationReportGeneralBillingByExternalId&language=ru&filename=...` |
| Детализация по выкупам | `GET /api/site/billing-buyout-reports/api/buyout/documents/v2/realization-report/{id}/download` |
| Отчёт о возвращённых товарах | `GET /api/site/billing-buyout-reports/api/buyout/documents/v2/cancellation-report/{id}/download` |
| УПД-2 по выкупам | `GET /api/site/billing-buyout-reports/api/buyout/documents/v2/upd2/{id}/download` |
| Отчёт о взаиморасчётах | `GET /api/site/erpmp-reports/api/reports/{id}/download?file_name=...&language=ru&report_sys_name=DocumentRealizationReportCommissionMutualSettlement` |
| Отчёт по механикам лояльности | `GET /api/site/self-realization-report/api/reports/{companyId}/coinvestment/details/download?reportId={id}&type=CoinvestmentDetailsReportByExternalId&language=ru` |
| Отчёт о компенсациях | `GET /api/site/compensation/api/reports/{companyId}/{id}/download` |
| Отчёт о декомпенсациях | `GET /api/site/decompensation/api/reports/{companyId}/{id}/download` |

Заголовки для `fetch`:

```js
{
  'accept': 'application/json, text/plain, */*',
  'x-app-type': 'sc',
  'x-o3-app-name': 'seller-ui',
  'x-o3-company-id': '<ozon.company_id из config.json>',
  'x-o3-language': 'ru',
  'x-o3-page-type': 'finances-other'
}
```

## Какие документы за месяц

| Документ | Где | Что важно |
|---|---|---|
| Отчёт о реализации | `type=realizationReports` | Берётся последний день месяца. В шапке номер и период. |
| BuyoutDetails_*.xlsx | `type=marketplaceBuyout`, колонка «Отчёт» | Обычно один файл на полумесяц. |
| ReturnsReport_*.xlsx | `type=marketplaceBuyout`, строка УКД-2, колонка «Отчёт» | Возврат выкупленного товара. |
| UPD-2_*.pdf | `type=marketplaceBuyout`, колонка «УПД / УКД» | В PDF указан номер счёта-фактуры и дата; номер из списка может отличаться. |
| Акт о премии за расчёты баллами | `type=compensationsAndOtherCharges` | Если за месяц документа нет — чека нет. |
| Отчёт о компенсациях/декомпенсациях | `type=compensationsAndOtherCharges` | Если за месяц документа нет — чека нет. |
| Отчёт о взаиморасчётах | `type=analyticalReports` | Строка «Выкуп товара у селлера» — прошлый УПД, оплаченный в этом месяце. |
| Отчёт по механикам лояльности партнёров | `type=analyticalReports` | Плательщики — банки-партнёры, отдельный чек на каждого. |
| Финансовая отчётность | `type=financialReports` | Сверка: сумма доходов должна сойтись с расчётом. |

## Формулы

- Реализация, 4%: `Реализовано на сумму` − `Возвращено на сумму`.
- Выкупы, 6%: сумма `BuyoutDetails` − сумма `ReturnsReport`.
- Прошлый УПД, оплаченный в месяце, 6%: сумма строки `Выкуп товара у селлера`.
- Партнёры, 6%: сумма по каждому банку из расшифровки.
- Компенсации, 6%: сумма отчёта о компенсациях минус декомпенсации.
- 1% автору: `KCBRAIN` розница (нетто) + `KCBRAIN` выкупы (нетто), 1%,
  округление вверх до рублей.

## Сроки и штрафы

- Чеки — до 9-го числа следующего месяца.
- Налог — до 28-го числа следующего месяца.
- Просрочка чека: формально штраф по ст. 129.13 НК РФ, но чек всё равно нужно
  сформировать.

## Если формат изменился

Признаки:

- не найдена итоговая строка отчёта о реализации;
- сумма расчёта не равна итогу отчёта;
- не найдены колонки `Код товара продавца` / `Артикул`, `Кол-во`, `Номер`, `Дата`;
- не найдена шапка `Партнерская программа лояльности`;
- в последней колонке нет `Итого к начислению` / `Возвращено на сумму`;
- изменился заголовок `Детализация по выкупленным товарам` или `Отчёт о возвращенных товарах`;
- не сошёлся итог дохода со сверкой по финансовой отчётности.

Действия: остановиться, показать пользователю конкретный файл/лист/колонку,
не выдавать итог как окончательный, обновить скрипт и перепроверить вручную.

## Известные варианты формата

- В части месяцев Ozon может формировать вместо `BuyoutDetails` файл
  `RealizationReportCIS` с заголовком «Отчёт о выкупленных товарах № ...».
  Это тот же доход по выкупу, но с номером отчёта в заголовке; скрипт
  распознаёт его и пишет предупреждение о другом формате.
- В отчёте по лояльности могут появляться партнёры с нулевой суммой:
  чек на 0 ₽ не нужен.
