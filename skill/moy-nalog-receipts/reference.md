# Справочник: выдача чеков «Мой налог»

## План

План — JSON без данных продавца. Пример — `plans.example.json` в корне проекта.
Минимальная схема:

```json
{
  "schema_version": 1,
  "plan_id": "example-2025",
  "currency": "RUB",
  "receipts": [
    {
      "id": "ul-001",
      "operation_time": "2025-12-31T12:00:00+03:00",
      "payment_type": "WIRE",
      "client": {
        "income_type": "FROM_LEGAL_ENTITY",
        "inn": "7700000000",
        "display_name": "ООО «Ромашка»"
      },
      "items": [
        {"name": "Реализация товаров", "amount": "1000.00", "quantity": 1}
      ]
    }
  ]
}
```

Правила:

- `operation_time` — фактическая дата дохода с часовым поясом, не в будущем;
- ЮЛ: `income_type=FROM_LEGAL_ENTITY`, обязательны `inn` (10 или 12 цифр) и
  `display_name`;
- ФЛ: `income_type=FROM_INDIVIDUAL`, `inn` и `display_name` необязательны;
- `payment_type` обязателен: `CASH` или `WIRE`;
- `amount` больше нуля, не более двух знаков после запятой;
- `name` позиции — не длиннее 255 символов (жёсткий лимит; более длинное
  наименование отклоняется при проверке плана);
- `id` уникален и не содержит ФИО/ИНН/суммы: он попадает в имена файлов;
- после начала работы с планом его изменение с тем же `plan_id` запрещено.

## План за один месяц

```powershell
python scripts\moy_nalog_plan_from_month.py `
  --analysis "Документы Ozon\2026-11\ozon_analysis.json" `
  --month-dir "Документы Ozon\2026-11" `
  --config config.json `
  --output "plans\2026-11.json"
```

Что попадает в план:

- реализация физлицам (`realization_4pct_base`) — один чек ФЛ;
- выкупы (`buyout_net_6pct`) — один чек ЮЛ;
- УПД, оплаченный в месяце (`additional_buyout_upd_6pct`) — один чек ЮЛ;
- выплаты партнёрам (`loyalty.by_partner`) — отдельный чек на банк;
- компенсации/декомпенсации — один чек ЮЛ, если отчёты есть в папке месяца.

Дата УПД ищется по платёжному поручению в отчёте о взаиморасчётах. Если платёж
не найден, скрипт использует дату отчёта и пишет предупреждение. Акт о премии
за баллы автоматически не разбирается.

## Команды

```powershell
python scripts\moy_nalog_tool.py auth browser
python scripts\moy_nalog_tool.py auth status
python scripts\moy_nalog_tool.py plan validate --plan "plans\plan.json"
python scripts\moy_nalog_tool.py plan show --plan "plans\plan.json"
python scripts\moy_nalog_tool.py issue --plan "plans\plan.json" --limit 1 --confirm
python scripts\moy_nalog_tool.py issue --plan "plans\plan.json" --confirm
python scripts\moy_nalog_tool.py status --plan "plans\plan.json"
python scripts\moy_nalog_tool.py reconcile --plan "plans\plan.json"
python scripts\moy_nalog_tool.py resolve --plan "plans\plan.json" --receipt-id ID --uuid UUID --confirm
python scripts\moy_nalog_tool.py fetch --plan "plans\plan.json" --receipt-id ID
python scripts\moy_nalog_tool.py export --year 2026 --output "receipts\export-2026"
```

`auth browser` — основной способ входа: официальный сайт сам обрабатывает
Yandex SmartCaptcha. Старый `auth login` по SMS API может вернуть
`sms_captcha_required`.

## Выгрузка за период

`export --year YYYY` или `export --from YYYY-MM-DD --to YYYY-MM-DD`.
Команда не требует плана: она листает `/incomes` по 50, фильтрует по
локальной дате, сохраняет `<дата>__<uuid>.png` и `.json`, пишет
`receipts.csv` и `README.md`. Аннулированные чеки включаются с пометкой.
Повторный запуск не перекачивает существующие файлы; `--force` перекачивает,
`--delay` задаёт паузу (по умолчанию 1 с). Код 6 — не все PNG/JSON сохранены.

## Статусы

| Статус | Значение |
|---|---|
| `pending` | можно выдавать |
| `sending` | запрос отправлен; после сбоя нужна сверка |
| `created` | чек создан, файлы сохранены |
| `created_artifact_pending` | чек создан, нужен `fetch` |
| `unresolved` | результат неизвестен или дубликат |
| `failed_validation` | ошибка до создания |

## Защита от дублей

- `issue` не создаёт чек для позиций в статусах `created` и `unresolved`.
- При `DuplicateReceiptError`/`ReceiptCreationUnknownError` позиция становится
  `unresolved`, пакет останавливается.
- `reconcile` ищет кандидатов через `find_receipt_candidates`, но не меняет
  статус.
- `resolve` проверяет сумму, дату, состав и оплату и только потом привязывает
  UUID.
- `reset --force` — только после ручной проверки; он может привести к повторной
  выдаче, если чек всё же был создан.
- Пустой список кандидатов не доказывает, что чека нет.

## Файлы

- `receipts/<plan_id>/<receipt_id>__<uuid>.pdf|html` — печатная форма;
- `receipts/<plan_id>/<receipt_id>__<uuid>.png` — изображение (а если API
  вернул готовый PNG, то одновременно и исходная печатная форма);
- `receipts/<plan_id>/<receipt_id>__<uuid>.json` — JSON чека, если получен;
- `receipts/export-.../<дата>__<uuid>.png|json`, `receipts.csv`, `README.md` —
  выгрузка `export`;
- `.secrets/moy-nalog-session.json` — сессия;
- `.secrets/moy-nalog-journal.sqlite3` — журнал.

Всё перечисленное, а также `plans/` и `config.json`, не коммитится.

## Зависимости

- `moy-nalog-api` (SMS, чеки, поиск кандидатов, печатная форма);
- `pymupdf` или `pdftoppm` для PDF→PNG;
- `playwright` + Chromium для HTML→PNG.

Подробнее — `docs\moy-nalog-tool.md`.
