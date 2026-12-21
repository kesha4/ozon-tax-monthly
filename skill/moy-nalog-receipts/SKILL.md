---
name: moy-nalog-receipts
description: Автоматизированная выдача чеков «Мой налог» (НПД) по телефону и SMS — план для ФЛ и ЮЛ, журнал, защита от повторной выдачи, сохранение печатных форм и PNG, вход через официальный сайт при CAPTCHA. Использовать при запросах «выдай чеки», «сформируй чеки в Мой налог», «чеки за прошлый месяц», «не удается авторизация в Мой налог», «автоматическая выдача чеков», «чеки ФЛ и ЮЛ», «НПД чеки по плану».
argument-hint: "путь к плану или 'подготовь план'"
---

# Выдача чеков «Мой налог»

## Когда применять

- Пользователь просит выдать чеки НПД по готовому плану.
- Нужно сформировать план чеков из годового разбора Ozon или за один месяц.
- Нужно проверить статус выдачи, докачать печатные формы или разобрать
  неразрешённый чек.
- Нужно выгрузить все сформированные чеки за период (год, месяц).
- План может содержать и ФЛ (`FROM_INDIVIDUAL`, 4%), и ЮЛ/ИП
  (`FROM_LEGAL_ENTITY`, 6%).

Инструмент работает в корне проекта `ozon-tax-monthly`. CLI —
`scripts\moy_nalog_tool.py`, адаптеры плана — `scripts\moy_nalog_plan_from_ozon.py`
(годовой разбор) и `scripts\moy_nalog_plan_from_month.py` (один месяц).
Подробная документация — `docs\moy-nalog-tool.md`.

## Главные правила

1. **Это реальные чеки в ФНС.** Никогда не запускай `issue` без явного
   подтверждения пользователя.
2. SMS-код и CAPTCHA вводит только пользователь (в браузере или локальном
   терминале). Не проси код в чат, не передавай его параметром `--code`
   и не сохраняй в файлах.
3. Перед выдачей покажи пользователю сводку плана: количество чеков, сумму,
   ФЛ/ЮЛ, даты и `payment_type`. Дождись явного подтверждения.
4. Первый чек после настройки — только с `--limit 1`. После проверки в личном
   кабинете можно выдавать остальные.
5. При коде возврата 4, статусе `unresolved` или `sending`:
   - остановись;
   - не создавай замену;
   - покажи результат `reconcile`;
   - не выбирай кандидата и не запускай `resolve`/`reset` без решения
     пользователя.
6. Не коммить `config.json`, `.secrets/`, `plans/`, `receipts/` и журнал.
7. В ответе пользователю указывай UUID и пути к файлам, но не токены, не
   SMS-код и не лишние персональные данные.

## Порядок работы

### 1. Проверка окружения

Убедись, что команды выполняются из корня проекта и установлены зависимости:

```powershell
python -m pip install -r requirements.txt
```

Для PNG и входа через браузер (`auth browser`) дополнительно:

```powershell
python -m pip install -r requirements-moy-nalog-images.txt
python -m playwright install chromium
```

### 2. План

Если план уже есть, используй его.

**Только за один месяц** (без годового разбора):

```powershell
python scripts\moy_nalog_plan_from_month.py `
  --analysis "Документы Ozon\YYYY-MM\ozon_analysis.json" `
  --month-dir "Документы Ozon\YYYY-MM" `
  --config config.json `
  --output "plans\plan.json"
```

Скрипт берёт реализацию ФЛ, выкупы, УПД, выплаты партнёрам и компенсации из
месячных отчётов. Проверь даты (особенно дату оплаты УПД по кассовому методу)
и `payment_type`. Акт о премии за баллы автоматически не разбирается — если файл
есть, будет предупреждение.

**Из годового разбора** (если есть JSON с `year`/`rows`):

```powershell
python scripts\moy_nalog_plan_from_ozon.py `
  --input "plans\annual-source.json" `
  --output "plans\plan.json" `
  --plan-id "ozon-annual"
```

Скрипты не обращаются к API и не создают чеки. Строки с `rate=4` считаются ФЛ,
с `rate=6` — ЮЛ; текущий годовой разбор Ozon может содержать только ЮЛ.

### 3. Валидация и показ

```powershell
python scripts\moy_nalog_tool.py plan validate --plan "plans\plan.json"
python scripts\moy_nalog_tool.py plan show --plan "plans\plan.json"
```

Покажи пользователю сводку и запроси подтверждение. Без `--confirm` команда
`issue` ничего не отправит.

### 4. Авторизация

```powershell
python scripts\moy_nalog_tool.py auth status
```

Если сессии нет, основной путь — вход через официальный сайт в браузере:

```powershell
python scripts\moy_nalog_tool.py auth browser
```

Откроется окно Chrome с `lknpd.nalog.ru/auth/login`. Пользователь входит сам
(телефон/SMS, ИНН/пароль или Госуслуги), после чего сессия импортируется.
SMS-код и CAPTCHA остаются в браузере, агенту их передавать не нужно.

`auth login` (SMS через API) с 18.12.2026 может вернуть
`sms_captcha_required`: ФНС требует Yandex SmartCaptcha. В этом случае
используй `auth browser`. После входа проверь `auth status`.

### 5. Первый чек

```powershell
python scripts\moy_nalog_tool.py issue --plan "plans\plan.json" --limit 1 --confirm
```

После создания попроси пользователя проверить чек в личном кабинете.

### 6. Остальные чеки

```powershell
python scripts\moy_nalog_tool.py issue --plan "plans\plan.json" --confirm
python scripts\moy_nalog_tool.py status --plan "plans\plan.json"
```

### 7. Если чек не подтверждён

```powershell
python scripts\moy_nalog_tool.py reconcile --plan "plans\plan.json"
```

Покажи кандидатов. Только после явного решения пользователя:

```powershell
python scripts\moy_nalog_tool.py resolve `
  --plan "plans\plan.json" `
  --receipt-id "ID" `
  --uuid "UUID" `
  --confirm
```

`resolve` не создаёт новый чек, а привязывает существующий после проверки.

### 8. Выгрузка всех чеков за период

Если нужно получить из «Моего налога» все сформированные чеки за год или
другой период (включая созданные вне инструмента):

```powershell
python scripts\moy_nalog_tool.py export --year 2026 --output "receipts\export-2026"
```

Или за произвольный период:

```powershell
python scripts\moy_nalog_tool.py export `
  --from 2026-01-01 --to 2026-12-31 `
  --output "receipts\export-2026"
```

Команда листает `/incomes` по 50, скачивает PNG и JSON по каждому UUID, пишет
`receipts.csv` и `README.md`. Аннулированные чеки включаются с пометкой.
Повторный запуск не перекачивает уже существующие файлы; `--force` —
перекачать заново, `--delay` — пауза между запросами (по умолчанию 1 с).
Если не все PNG/JSON сохранены, код возврата 6.

## Коды возврата

| Код | Значение |
|---|---|
| 0 | Успех / нечего делать |
| 2 | Ошибка плана или конфигурации |
| 3 | Нет авторизации, неверный ИНН или сессия |
| 4 | Неразрешённый чек / дубликат / нужна сверка |
| 5 | Ошибка API, сети или блокировка |
| 6 | Файлы/PNG не сохранены (в `export` — не все PNG/JSON получены) |
| 10 | Не передан `--confirm` |

## Файлы

- `scripts\moy_nalog_tool.py` — CLI.
- `scripts\moy_nalog_plan_from_ozon.py` — план из годового разбора.
- `scripts\moy_nalog_plan_from_month.py` — план за один месяц.
- `scripts\moy_nalog_receipts\browser_auth.py` — вход через официальный сайт и импорт сессии.
- `scripts\moy_nalog_receipts\export.py` — выгрузка всех чеков за период.
- `scripts\moy_nalog_receipts\` — пакет инструмента.
- `docs\moy-nalog-tool.md` — подробная инструкция.
- `reference.md` — схема плана, статусы и правила сверки.
- `plans\`, `receipts\`, `.secrets\` — локальные данные, не коммитить.
