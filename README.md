# Ozon Tax Monthly

Набор скриптов и инструкций для самозанятых на НПД, которые продают на Ozon:
разбор закрывающих документов, расчёт чеков 4% для физлиц и 6% для юрлиц,
выкупы, выплаты партнёров, компенсации и годовой разбор недостающих чеков.

Проект не связан с Ozon. Это не налоговая консультация: перед подачей данных
в «Мой налог» проверьте расчёт и при необходимости обратитесь к бухгалтеру.

## Что умеет

- **Месячный разбор** отчёта о реализации, `BuyoutDetails`, `ReturnsReport`,
  отчёта о взаиморасчётах и отчёта по механикам лояльности партнёров.
- **Годовой разбор** недостающих чеков по юрлицам (6%): выплаты партнёров,
  выкупы и компенсации.
- **Предупреждения об изменении формата** отчётов Ozon: скрипты проверяют
  заголовки и итоги и пишут предупреждения в `warnings`.
- **Сниппеты для браузерного моста DSH** (опционально): скачивание файлов через
  `fetch` и DOM-снимок, без диалога сохранения Chrome.
- **Анализ реальных цен и продвижения**: медиана, 25/75/90-й процентили, IQR,
  отметка «Оплата за клик» и ДРР по артикулам; XLSX по месяцам и за год.
- **HTML-отчёт**: автономный файл с годовой страницей графиков по месяцам,
  месячными таблицами и памяткой.
- **Общий слой Ozon Cabinet** (`shared/ozon-cabinet/`): конфиг, заголовки,
  self-reports, декодеры и общие грабли; синхронизируется в оба навыка.
- **Автоматическая выдача чеков в «Мой налог»** по телефону и SMS: план для ФЛ
  и ЮЛ, журнал, защита от повторной выдачи, печатная форма и PNG.
- **Навыки DSH** `ozon-tax-monthly`, `ozon-price-percentiles` и
  `moy-nalog-receipts` в папке `skill/`.

## Требования

- Python 3.10+
- Зависимости:

```powershell
python -m pip install -r requirements.txt
```

Для сохранения чеков в PNG и входа через официальный сайт (`auth browser`)
дополнительно:

```powershell
python -m pip install -r requirements-moy-nalog-images.txt
python -m playwright install chromium
```

## Установка

```powershell
git clone https://github.com/kesha4/ozon-tax-monthly.git
cd ozon-tax-monthly
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item config.example.json config.json
```

Заполните `config.json` своими данными. Он в `.gitignore`, как и все отчёты,
выгрузки, скриншоты и локальные заметки.

### Поля конфига

| Поле | Что указать |
|---|---|
| `seller.name` | ФИО самозанятого |
| `seller.inn` | ИНН самозанятого |
| `contract.title` | Название договора в форме после «по», например `Договору оферты для Продавцов на Платформе OZON` |
| `contract.number`, `contract.date` | Номер и дата договора |
| `ozon.legal_entity`, `ozon.legal_entity_inn` | Юрлицо Ozon и его ИНН |
| `ozon.company_id` | ID кабинета продавца для браузерных сниппетов |
| `ozon.organisation_id` | ID организации в рекламном кабинете (для аналитики «Оплата за клик»; виден в `performance-api`) |
| `moy_nalog.phone` | Телефон для SMS-входа; можно не указывать и ввести при `auth login` |
| `moy_nalog.expected_inn` | Ожидаемый ИНН самозанятого; если пусто — берётся `seller.inn` |
| `moy_nalog.session_file`, `journal_db`, `lock_file` | Локальные файлы сессии, журнала и блокировки; не коммитить |
| `moy_nalog.receipts_dir`, `plans_dir` | Каталоги чеков и планов; не коммитить |
| `moy_nalog.print` | Настройки сохранения PDF/HTML и PNG |

Пример:

```json
{
  "seller": { "name": "Иван Иванов", "inn": "000000000000" },
  "contract": {
    "title": "Договору оферты для Продавцов на Платформе OZON",
    "number": "ИР-000000/00",
    "date": "01.01.2025"
  },
  "ozon": {
    "legal_entity": "ООО «Интернет Решения»",
    "legal_entity_inn": "7704217370",
    "company_id": "0000000",
    "organisation_id": "0000000"
  }
}
```

Секция `moy_nalog` со всеми путями и настройками печати — в
`config.example.json`.

## Какие документы скачать из Ozon Seller

Скрипты работают с уже скачанными файлами. В личном кабинете Ozon Seller
нужны разделы `Финансы → Документы`:

| Раздел | Что взять |
|---|---|
| Отчёты о реализации | «Отчет о реализации товара» за последний день месяца |
| Выкупы маркетплейсом | `BuyoutDetails_*.xlsx`, `ReturnsReport_*.xlsx`; при необходимости PDF `УПД-2`/`УКД-2` |
| Компенсации и прочие начисления | «Отчет о компенсациях», «Отчет о декомпенсациях», «Акт о премии за расчёты баллами» — если они есть за месяц |
| Аналитические отчёты | «Отчет о взаиморасчетах» и «Отчёт по механикам лояльности партнёров» |

Имена файлов могут меняться. Если скрипт не распознал файл или выдал
предупреждение, посмотрите `warnings` в результате: формат Ozon мог измениться.

## Месячный разбор

Положите документы месяца в `Документы Ozon\YYYY-MM` и запустите:

```powershell
python scripts\ozon_analyze.py --dir "Документы Ozon\2026-11"
```

Результат: `ozon_analysis.json` в папке месяца. В нём:

- итоги отчёта о реализации и выплат партнёров;
- выкупы и возвраты;
- разрез `KCBRAIN` и 1% (если нужно);
- `warnings` — предупреждения о формате и расхождениях.

## Годовой разбор недостающих чеков

```powershell
python scripts\ozon_analyze_year.py `
  --year-dir "Документы Ozon\2026" `
  --months 1-10 `
  --exclude-period 16.10.2026-31.10.2026 `
  --config config.json `
  --json-out "missing-receipts.json" `
  --md-out "missing-receipts.md" `
  --csv-out "missing-receipts.csv"
```

Скрипт формирует чеки 6% по юрлицам:

- выплаты партнёров — отдельный чек на каждого плательщика-банка;
- выкупы;
- компенсации нетто с учётом декомпенсаций.

`--months` ограничивает месяцы, `--exclude-period` исключает уже закрытые
периоды (например, если месяц уже проводился отдельным чеком).

## Выдача чеков в «Мой налог»

Инструмент `scripts/moy_nalog_tool.py` создаёт чеки по плану для ФЛ (4%) и
ЮЛ/ИП (6%) через `moy-nalog-api`. Вход — через официальный сайт в браузере
(`auth browser`); старый SMS API теперь требует Yandex SmartCaptcha. Чеки не
выдаются без `--confirm`, а при дубликате или неизвестном ответе выдача
останавливается и требует ручной сверки. `moy-nalog-api` — неофициальный
клиент; после выдачи проверяйте чеки в личном кабинете.

План за один месяц собирается из месячного разбора Ozon:

```powershell
python scripts\moy_nalog_plan_from_month.py `
  --analysis "Документы Ozon\YYYY-MM\ozon_analysis.json" `
  --month-dir "Документы Ozon\YYYY-MM" `
  --output "plans\YYYY-MM.json"
```

Для годового списка нужен JSON с `year`/`rows`:

```powershell
python scripts\moy_nalog_plan_from_ozon.py `
  --input "annual-source.json" `
  --output "plans\ozon-annual.json"
```

Затем:

```powershell
python scripts\moy_nalog_tool.py auth browser
python scripts\moy_nalog_tool.py plan validate --plan "plans\YYYY-MM.json"
python scripts\moy_nalog_tool.py issue --plan "plans\YYYY-MM.json" --limit 1 --confirm
python scripts\moy_nalog_tool.py issue --plan "plans\YYYY-MM.json" --confirm
python scripts\moy_nalog_tool.py status --plan "plans\YYYY-MM.json"
```

Выгрузить все уже сформированные чеки за год (включая созданные вне
инструмента) можно командой:

```powershell
python scripts\moy_nalog_tool.py export --year 2026 --output "receipts\export-2026"
```

Она сохраняет PNG и JSON по каждому чеку, а также `receipts.csv` и `README.md`.
Повторный запуск не перекачивает существующие файлы; `--force` перекачивает,
`--delay` задаёт паузу между запросами.

Печатные формы и PNG сохраняются в `receipts/<plan_id>/`. Планы, чеки, журнал и
сессия исключены из git. Навык DSH для выдачи — `skill/moy-nalog-receipts`;
подробности, коды возврата и сценарий ручной сверки — в
[docs/moy-nalog-tool.md](docs/moy-nalog-tool.md).

## Анализ реальных цен и «Оплата за клик»

```powershell
python scripts\ozon_price_percentiles.py `
  --start-month 2025-12 `
  --end-month 2026-11 `
  --reports-dir "Документы Ozon" `
  --promo-json "Анализ цен Ozon\data\ozon_promo_ppc_2025-12_2026-11.json" `
  --unit-econ-json "Анализ цен Ozon\data\ozon_unit_economics_2025-12_2026-11.json" `
  --accruals-dir "Анализ цен Ozon\data\accruals" `
  --out "Анализ цен Ozon\Анализ цен Ozon 2025-12_2026-11.xlsx"
```

Скрипт читает позаказные отчёты о реализации (или помесячные «Отчет о реализации
товара»), считает медиану, 25/75/90-й процентили по двум базам: «Цена
реализации» (что платит покупатель) и «Предельная цена» (цена продавца) из
месячных «Отчетов по начислениям», а также «Соинвест по медиане» (медиана
покупателя / медиана продавца, в процентах). Также добавляет расход «Оплаты за клик» и ДРР.
ДРР считается по методике Ozon — от выручки по предельной цене из юнит-экономики
(`total_sales_amount`), а не от выручки нетто. Результат — XLSX с 12 месячными
листами, годовым листом и листом «Памятка». Подробная методика, источники и
команды выгрузки — в навыке `skill\ozon-price-percentiles\` (`README.md`,
`methodology.md`, `reference.md`).

Готовый XLSX можно превратить в автономный HTML-отчёт:

```powershell
python scripts\ozon_price_report_html.py `
  --xlsx "Анализ цен Ozon\Анализ цен Ozon 2025-12_2026-11.xlsx" `
  --out "Анализ цен Ozon\Анализ цен Ozon 2025-12_2026-11.html"
```

На годовой странице — KPI, выбор артикула и графики по месяцам для всех
месячных показателей. По умолчанию выбран режим «Все артикулы»: цены и соинвест
там средневзвешенные по проданным единицам, ДРР — по суммарным расходам
и выручке; для точных процентилей выберите артикул. CSS, JavaScript и данные
встроены в HTML, внешние библиотеки не нужны.

## Общий слой Ozon Cabinet

Общий код работы с личным кабинетом через браузерный мост лежит в
`shared/ozon-cabinet/`:

- `bridge_core.js` — конфиг, заголовки, self-reports, упаковка в DOM;
- `decode_batch.py`, `decode_capture.py` — декодеры DOM-снимков;
- `reference.md` — общие эндпоинты и грабли;
- `config.example.json` — минимальный шаблон ID.

Общий слой копируется в оба Ozon-навыка и в рабочие `scripts/` проекта, а расчётные
скрипты и HTML-шаблон — в навык цен, командой (она же устанавливает отдельный навык
`moy-nalog-receipts`):

```powershell
python scripts\sync_skills.py
python scripts\sync_skills.py --install   # ещё и в ~/.dsh/skills/
```

## Формат ответа для «Мой налог»

Таблица чеков:

| Месяц | Плательщик / покупатель | ИНН | Сумма, ₽ | Ставка | Описание |
|---|---|---|---:|---:|---|
| ... | ... | ... | ... | 6% | ... |

- суммы — с точкой в копейках;
- НПД-налог считается по номинальным ставкам 4%/6% без учёта вычета;
- чеки — до 9-го числа следующего месяца, налог — до 28-го;
- при просрочке чека формально возможен штраф по ст. 129.13 НК РФ.

## Скачивание без диалога сохранения

Если используется браузерный мост DSH, не нажимайте кнопки скачивания:
Chrome открывает диалог сохранения. URL берите из `window.__MODULE_STATE__`,
`window.__INITIAL_STATE__` или `site_network`, файл забирайте через `fetch`
и сохраняйте через DOM-снимок. Общий слой — `shared/ozon-cabinet/`
(`bridge_core.js`), примеры — в `scripts/bridge_snippets.js`, инструкция —
в `scripts/README.md`. ID кабинета подставляйте из
`config.json → ozon.company_id`.

## Структура

```text
.
├── config.example.json
├── plans.example.json
├── requirements.txt
├── requirements-moy-nalog-images.txt
├── docs/
│   └── moy-nalog-tool.md
├── scripts/
│   ├── sync_skills.py
│   ├── bridge_core.js
│   ├── ozon_config.py
│   ├── ozon_analyze.py
│   ├── ozon_analyze_year.py
│   ├── moy_nalog_plan_from_ozon.py
│   ├── moy_nalog_plan_from_month.py
│   ├── moy_nalog_tool.py
│   ├── moy_nalog_receipts/
│   ├── ozon_price_percentiles.py
│   ├── ozon_price_report_html.py
│   ├── ozon_price_report_template.html
│   ├── ozon_price_bridge.js
│   ├── ozon_price_store_reports.py
│   ├── ozon_decode_capture.py
│   ├── ozon_decode_batch.py
│   ├── ozon_dump_xlsx.py
│   ├── ozon_extract_pdf_text.py
│   ├── ozon_upload_server.py
│   ├── bridge_snippets.js
│   └── README.md
├── tests/
├── shared/
│   └── ozon-cabinet/
│       ├── bridge_core.js
│       ├── decode_batch.py
│       ├── decode_capture.py
│       ├── reference.md
│       ├── config.example.json
│       └── README.md
├── skill/
│   ├── ozon-tax-monthly/
│   │   ├── SKILL.md
│   │   ├── reference.md
│   │   ├── reference-cabinet.md
│   │   ├── methodology.md
│   │   └── scripts/
│   ├── ozon-price-percentiles/
│   │   ├── SKILL.md
│   │   ├── README.md
│   │   ├── reference.md
│   │   ├── reference-cabinet.md
│   │   ├── methodology.md
│   │   ├── config.example.json
│   │   ├── requirements.txt
│   │   ├── LICENSE
│   │   └── scripts/
│   └── moy-nalog-receipts/
│       ├── SKILL.md
│       └── reference.md
└── README.md
```

## Безопасность

В репозиторий не попадают:

- `config.json` и любые `.env`/секреты;
- `.secrets/`, сессии, журнал и lock-файлы «Моего налога»;
- `plans/`, `receipts/`;
- `Документы Ozon/`, `captures/`, отчёты, таблицы, HTML-отчёты, PDF и изображения;
- локальные README и заметки с данными магазина.

Перед коммитом проверьте:

```powershell
git status --short
git grep -n -E "ваш_ИНН|ваш_номер_договора|ваш_company_id"
```

## Лицензия

MIT. Подробнее — в `LICENSE`.
