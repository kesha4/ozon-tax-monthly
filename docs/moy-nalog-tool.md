# Автоматическая выдача чеков «Мой налог»

Инструмент `scripts/moy_nalog_tool.py` создаёт чеки НПД по заранее
подготовленному плану: ФЛ — по ставке 4%, ЮЛ/ИП — по ставке 6%.
Он рассчитан на ручное подтверждение и защиту от повторной выдачи.

Инструмент не является официальным клиентом ФНС. API «Мой налог» неофициальный
и может измениться; окончательную проверку чеков делайте в личном кабинете.
Налоговые расчёты и решение о датах/типах оплаты остаются за пользователем.

Навык DSH для работы с инструментом — `skill/moy-nalog-receipts`. Он содержит
правила безопасного сценария: подтверждение перед выдачей, SMS/CAPTCHA только
пользователь, остановка при неразрешённом результате.

## Установка

```powershell
python -m pip install -r requirements.txt
```

Для сохранения чеков в PNG и входа через браузер (`auth browser`) нужен
Playwright:

```powershell
python -m pip install -r requirements-moy-nalog-images.txt
python -m playwright install chromium
```

PyMuPDF используется для PDF-печатной формы, Playwright — для HTML и входа
через официальный сайт (если установлен Chrome, он тоже подойдёт).
Если API вернул печатную форму сразу готовым PNG, рендерер не нужен:
PNG сохраняется как есть. Если рендерер не установлен, чек всё равно
создаётся, а печатная форма PDF/HTML сохраняется как `.pdf`/`.html`; статус
станет `created_artifact_pending`, повторный чек не создаётся. Позже можно
выполнить `fetch`.

## Конфигурация

В `config.json` (не коммитится) добавьте секцию:

```json
{
  "moy_nalog": {
    "phone": "+79000000000",
    "expected_inn": "000000000000",
    "timezone": "Europe/Moscow",
    "session_file": ".secrets/moy-nalog-session.json",
    "journal_db": ".secrets/moy-nalog-journal.sqlite3",
    "receipts_dir": "receipts",
    "plans_dir": "plans",
    "lock_file": ".secrets/moy-nalog.lock",
    "timeout": 30,
    "max_retries": 3,
    "strict_api_errors": true,
    "print": {
      "save_raw": true,
      "image_format": "png",
      "pdf_renderer": "pymupdf",
      "html_renderer": "playwright",
      "dpi": 150
    }
  }
}
```

- `expected_inn` — ИНН самозанятого; если не задан, берётся `seller.inn`.
- `phone` можно не указывать — тогда телефон запросится при входе.
- `plans/`, `receipts/`, `.secrets/`, `config.json` исключены из git.
- План и журнал содержат персональные и финансовые данные; не пересылайте их
  в публичные места.

## Авторизация

С 18 декабря 2026 API запроса SMS требует Yandex SmartCaptcha. Поэтому основной
рабочий способ входа — через официальный сайт в браузере:

```powershell
python scripts/moy_nalog_tool.py auth browser
```

Откроется отдельное окно Chrome с `https://lknpd.nalog.ru/auth/login`.
Войдите в кабинет сами: телефон/SMS, ИНН/пароль или Госуслуги. После входа
инструмент заберёт токены из localStorage/sessionStorage и сохранит сессию.
CAPTCHA и SMS-код остаются в браузере. Для этой команды нужен Playwright:
`python -m pip install playwright` (он же входит в
`requirements-moy-nalog-images.txt`).

Для проверки старого API-входа по SMS:

```powershell
python scripts/moy_nalog_tool.py auth login
```

Если API отвечает `captcha.check.empty` или `sms_captcha_required`, это
ожидаемое ограничение ФНС, а не ошибка номера. Используйте `auth browser`.
Причина описана в [issue #2](https://github.com/inache-su/moy-nalog-api/issues/2):
API требует `captchaToken` и `deviceData` (Yandex SmartCaptcha). В форке
[kesha4/moy-nalog-api](https://github.com/kesha4/moy-nalog-api/tree/captcha-support)
добавлена передача этих полей, но токен CAPTCHA всё равно нужно получить
через браузер.

```powershell
python scripts/moy_nalog_tool.py auth status
python scripts/moy_nalog_tool.py auth logout
```

`auth status` не выводит токены и полный телефон.

## План чеков

План — JSON-файл, не содержащий данных продавца. Пример — `plans.example.json`.
Поддерживаются оба типа клиента:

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
        {"name": "Реализация товаров по договору", "amount": "1000.00", "quantity": 1}
      ]
    },
    {
      "id": "fl-001",
      "operation_time": "2025-12-31T13:00:00+03:00",
      "payment_type": "CASH",
      "client": {"income_type": "FROM_INDIVIDUAL"},
      "items": [
        {"name": "Реализация товаров физическому лицу", "amount": "500.50", "quantity": 2}
      ]
    }
  ]
}
```

Правила:

- `operation_time` — фактическая дата дохода с часовым поясом, не в будущем;
- для ЮЛ обязательны `inn` (10 или 12 цифр) и `display_name`;
- для ФЛ `inn` и `display_name` необязательны;
- `payment_type` обязателен: `CASH` или `WIRE`;
- `amount` — больше нуля, не более двух знаков после запятой;
- наименование позиции (`name`) — не длиннее 255 символов; это жёсткий лимит
  инструмента: план с более длинным наименованием не проходит валидацию, а
  месячный адаптер обрезает описание до 255 символов;
- `id` уникален в пределах плана; не включайте в него ФИО, ИНН и суммы —
  идентификатор попадает в имена файлов чеков;
- после начала работы изменение плана с тем же `plan_id` запрещено: создайте
  новый `plan_id`.

### План за один месяц

Если нужны чеки только за прошлый месяц, годовой разбор не требуется:

```powershell
python scripts\moy_nalog_plan_from_month.py `
  --analysis "Документы Ozon\YYYY-MM\ozon_analysis.json" `
  --month-dir "Документы Ozon\YYYY-MM" `
  --config config.json `
  --output "plans\YYYY-MM.json"
```

Скрипт берёт из месячного анализа:

- реализацию физлицам (`realization_4pct_base`) — один чек ФЛ;
- выкупы (`buyout_net_6pct`) — один чек ЮЛ;
- УПД, оплаченный в месяце (`additional_buyout_upd_6pct`) — один чек ЮЛ;
- выплаты партнёрам (`loyalty.by_partner`) — отдельный чек на каждого банка;
- компенсации/декомпенсации из папки месяца — один чек ЮЛ.

Дата оплаты УПД ищется по платёжному поручению в отчёте о взаиморасчётах;
если платёж не найден, используется дата отчёта и выводится предупреждение.
Акт о премии за баллы автоматически не разбирается — при наличии файла будет
предупреждение. Проверьте даты и `payment_type` перед выдачей.

### План из годового разбора Ozon

Если есть JSON годового разбора с `year`/`rows`:

```powershell
python scripts/moy_nalog_plan_from_ozon.py `
  --input "annual-source.json" `
  --output "plans/ozon-annual.json" `
  --plan-id "ozon-annual"
```

Скрипт только формирует план, не обращается к API и не создаёт чеки. Строки с
`rate=4` считаются ФЛ, с `rate=6` — ЮЛ; текущий годовой разбор может содержать
только ЮЛ. Даты операций берутся из описаний отчётов: для выкупов — конец
периода, для партнёрских выплат и компенсаций — дата отчёта. Проверьте даты и
`payment_type` перед выдачей; при необходимости отредактируйте план.

## Проверка и выдача

```powershell
python scripts/moy_nalog_tool.py plan validate --plan plans/plan.json
python scripts/moy_nalog_tool.py plan show --plan plans/plan.json
```

Перед первым массовым прогоном сделайте один тестовый чек:

```powershell
python scripts/moy_nalog_tool.py issue --plan plans/plan.json --limit 1 --confirm
```

Затем, после проверки в личном кабинете:

```powershell
python scripts/moy_nalog_tool.py issue --plan plans/plan.json --confirm
```

Без `--confirm` команда ничего не отправляет и завершается с кодом 10.
Между запросами на создание чеков инструмент делает обязательную паузу
3 секунды.

## Защита от повторной выдачи

Журнал (`journal_db`) хранит статус каждой позиции:

- `pending` — можно выдавать;
- `sending` — запрос отправлен; после сбоя считается неразрешённой;
- `created` — чек создан и файлы сохранены;
- `created_artifact_pending` — чек создан, но нужен `fetch`;
- `unresolved` — результат неизвестен или ФНС сообщила о дубликате;
- `failed_validation` — ошибка до создания.

Правила:

1. Повторный запуск `issue` не создаёт чек для уже созданной позиции.
2. При `DuplicateReceiptError`/`ReceiptCreationUnknownError` выдача
   останавливается, позиция получает статус `unresolved`.
3. Следующий `issue` по этому плану блокируется до ручной сверки.
4. Найти кандидатов:

```powershell
python scripts/moy_nalog_tool.py reconcile --plan plans/plan.json
```

5. Подтвердить существующий чек можно только вручную, после проверки:

```powershell
python scripts/moy_nalog_tool.py resolve `
  --plan plans/plan.json `
  --receipt-id "ul-001" `
  --uuid "<UUID из личного кабинета>" `
  --confirm
```

`resolve` не создаёт чек, а только сверяет сумму, дату, состав и оплату
с планом и привязывает UUID.

Если нужно вернуть неразрешённую позицию в `pending` после ручной проверки:

```powershell
python scripts/moy_nalog_tool.py reset `
  --plan plans/plan.json `
  --receipt-id "ul-001" `
  --reason "Проверено вручную, чек не найден" `
  --force `
  --confirm
```

`reset --force` — административная операция; она может привести к повторной
выдаче, если чек всё же был создан. Используйте только после проверки.

## Печатная форма и PNG

```powershell
python scripts/moy_nalog_tool.py fetch --plan plans/plan.json --receipt-id "ul-001"
python scripts/moy_nalog_tool.py status --plan plans/plan.json
```

Файлы сохраняются в `receipts/<plan_id>/`:

- `<id>__<uuid>.pdf` или `.html` — исходная печатная форма;
- `<id>__<uuid>.png` — изображение; если API вернул готовый PNG, этот файл
  одновременно является исходной печатной формой и изображением;
- `<id>__<uuid>.json` — JSON чека для аудита, если получен.

Каталог `receipts/` исключён из git. Имена файлов не содержат ФИО/ИНН/суммы.

## Выгрузка всех чеков за период

Команда получает из «Моего налога» все сформированные чеки за год или другой
период — включая чеки, созданные вне инструмента:

```powershell
python scripts\moy_nalog_tool.py export --year 2026 --output "receipts\export-2026"
```

Или произвольный период:

```powershell
python scripts\moy_nalog_tool.py export `
  --from 2026-01-01 --to 2026-12-31 `
  --output "receipts\export-2026"
```

Команда не требует плана или журнала. Она постранично читает список доходов
`GET /incomes` (по 50 записей), фильтрует чеки по локальной дате из
`config.json` и сохраняет:

- `<дата>__<uuid>.png` — печатную форму (готовый PNG или PDF/HTML через
  рендерер);
- `<дата>__<uuid>.json` — JSON чека;
- `receipts.csv` — таблицу для Excel;
- `README.md` — сводку и ссылки на файлы.

Аннулированные чеки включаются и помечаются. Повторный запуск не перекачивает
уже существующие PNG/JSON; `--force` перекачивает их заново. `--delay` задаёт
паузу между запросами (по умолчанию 1 секунда). Та же команда `issue`
по-прежнему делает обязательную паузу 3 секунды между запросами на создание.

Библиотека `moy-nalog-api` передаёт границы `/incomes` как UTC-даты, поэтому
инструмент берёт UTC-диапазон с запасом и затем проверяет дату операции по
часовому поясу из `config.json`. Если по какому-то чеку не удалось сохранить
PNG или JSON, команда возвращает код 6 и перечисляет UUID в `missing_png` /
`missing_json`.

## Коды возврата

| Код | Значение |
|---|---|
| 0 | Успех / нечего делать |
| 2 | Ошибка валидации плана или конфигурации |
| 3 | Нет авторизации, сессия недействительна, неверный ИНН |
| 4 | Неразрешённый чек / дубликат / требуется ручная сверка |
| 5 | Ошибка API, сети или блокировка |
| 6 | Файлы/PNG не сохранены (в `export` — не все PNG/JSON получены) |
| 10 | Не передан `--confirm` |

## Агентский сценарий

Агент может вызывать CLI через терминал, но:

1. SMS-код и CAPTCHA вводит только пользователь (в браузере или локальном
   терминале).
2. Перед `issue` агент показывает сводку плана и ждёт явного подтверждения.
3. При коде 4 агент показывает неразрешённые позиции и кандидатов, но не
   выбирает чек автоматически.
4. `resolve`, `reset`, `issue` без явного решения пользователя не запускаются.
5. В ответе пользователю — UUID и пути к файлам, без токенов и SMS-кода.

## Тесты

```powershell
python -m unittest discover -s tests -v
```

Тесты используют заглушки и не обращаются к `lknpd.nalog.ru`.

## Ограничения

- Печатная форма может быть HTML, PDF или готовым PNG; проверьте формат на
  одном чеке.
- Значение `WIRE`/`ACCOUNT` для безналичной оплаты может отличаться в разных
  клиентах API; проверьте на тестовом чеке.
- SMS-код живёт ограниченное время; запросы кода ограничены по частоте.
- С 18.12.2026 SMS API требует Yandex SmartCaptcha; используйте `auth browser`.
- Сессия привязана к `device_id` и IP; не меняйте их без необходимости.
- При просрочке чека возможен штраф; даты операций должны соответствовать
  фактическим доходам.
