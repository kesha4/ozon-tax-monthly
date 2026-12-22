# Скрипты `ozon-tax-monthly`

Скрипты разбирают уже скачанные документы Ozon Seller и формируют данные для чеков
самозанятого на НПД. Они не обращаются к Ozon API и не заменяют налоговую
консультацию.

## Требования

- Python 3.10+
- Зависимости из корня проекта:

```powershell
python -m pip install -r requirements.txt
```

## Конфиг

Скопируйте `config.example.json` в `config.json` в корне проекта и заполните:

- `seller.name`, `seller.inn` — данные самозанятого;
- `contract.title` — название договора в форме после предлога «по»
  (например, `Договору оферты для Продавцов на Платформе OZON`);
- `contract.number`, `contract.date` — номер и дата договора;
- `ozon.legal_entity`, `ozon.legal_entity_inn` — юрлицо Ozon;
- `ozon.company_id` — ID кабинета (для браузерных сниппетов);
- `moy_nalog.*` — телефон/ИНН, пути сессии, журнала, планов и чеков, настройки
  сохранения PDF/HTML/PNG (см. `docs/moy-nalog-tool.md`).

`config.json`, `.secrets/`, `plans/`, `receipts/` и все отчёты/выгрузки/скриншоты
добавлены в `.gitignore`. Не коммитьте их.

## Скрипты

| Файл | Назначение |
|---|---|
| `ozon_config.py` | Загрузка и проверка `config.json`. |
| `ozon_analyze.py` | Месячный разбор: отчёт о реализации, выкупы, возвраты, лояльность партнёров, KCBRAIN и 1%. |
| `ozon_analyze_year.py` | Годовой разбор недостающих чеков по юрлицам (6%). |
| `moy_nalog_plan_from_ozon.py` | Собирает JSON-план для «Моего налога» из годового разбора Ozon; поддерживает ФЛ и ЮЛ. |
| `moy_nalog_plan_from_month.py` | Собирает план за один месяц из `ozon_analysis.json` и компенсационных отчётов. |
| `moy_nalog_tool.py` | Выдача чеков через `moy-nalog-api`: SMS, план, журнал, защита от дублей, печатная форма и PNG. |
| `sync_skills.py` | Синхронизация общего слоя `shared/ozon-cabinet/` и расчётных скриптов в навык цен, установка `moy-nalog-receipts` и сборка `ozon_price_bridge.js`. |
| `bridge_core.js` | Копия общего слоя Ozon Cabinet из `shared/ozon-cabinet/`. |
| `ozon_price_bridge.js` | Сгенерированный браузерный мост: `bridge_core.js` + `ozon_price_extension.js`. Не редактировать вручную. |
| `ozon_price_percentiles.py` | 25/75/90-й процентили и медиана по цене реализации (покупатель) и предельной цене (продавец), «Соинвест по медиане», ДРР по выручке Ozon и XLSX: 12 месяцев + годовой лист + «Памятка». |
| `ozon_price_report_html.py` | Превращает XLSX в автономный HTML-отчёт: годовая страница с графиками по месяцам, месячные таблицы и «Памятка». |
| `ozon_price_report_template.html` | Шаблон HTML-отчёта: разметка, стили и графики. |
| `ozon_price_store_reports.py` | Раскладывает расшифрованные отчёты о реализации по папкам месяцев. |
| `ozon_decode_capture.py` | Восстановление одного файла из DOM-снимка `site_capture` (копия из shared). |
| `ozon_decode_batch.py` | Восстановление нескольких файлов из одного DOM-снимка (копия из shared). |
| `ozon_dump_xlsx.py` | Текстовый дамп всех листов XLSX. |
| `ozon_extract_pdf_text.py` | Извлечение текста из PDF (УПД/УКД). |
| `ozon_upload_server.py` | Локальный HTTP-приёмник (не работает на Ozon из-за CSP; оставлен как пример). |
| `bridge_snippets.js` | Примеры JS-сниппетов для Ozon Cabinet (используют `bridge_core.js`). |

## Месячный разбор

```powershell
python scripts\ozon_analyze.py --dir "Документы Ozon\2026-11"
```

Скрипт сам находит файлы по именам:

- `*реализац*.xlsx` — отчёт о реализации;
- `BuyoutDetails*.xlsx`, `RealizationReportCIS*.xlsx` — выкупы;
- `ReturnsReport*.xlsx` — возвраты по выкупам;
- `*взаиморасчет*.xlsx` — отчёт о взаиморасчётах;
- `*лояльност*.xlsx` — отчёт по механикам лояльности партнёров.

Результат — `ozon_analysis.json` в папке месяца.
Поле `warnings` обязательно проверяйте: там предупреждения об изменении формата
и расхождениях.

## Годовой разбор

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

Скрипт формирует чеки 6% по:

- выплатам партнёров (отдельный чек на каждого банка);
- выкупам;
- компенсациям (нетто с учётом декомпенсаций).

`--months` ограничивает месяцы, `--exclude-period` исключает уже закрытые
периоды. Если период не исключён, он попадёт в таблицу.

## Выдача чеков в «Мой налог»

```powershell
python scripts\moy_nalog_tool.py auth browser
python scripts\moy_nalog_tool.py plan validate --plan "plans\plan.json"
python scripts\moy_nalog_tool.py issue --plan "plans\plan.json" --confirm
```

План за один месяц:

```powershell
python scripts\moy_nalog_plan_from_month.py `
  --analysis "Документы Ozon\YYYY-MM\ozon_analysis.json" `
  --month-dir "Документы Ozon\YYYY-MM" `
  --output "plans\YYYY-MM.json"
```

План из годового разбора (если есть JSON с `year`/`rows`):

```powershell
python scripts\moy_nalog_plan_from_ozon.py `
  --input "annual-source.json" `
  --output "plans\ozon-annual.json"
```

Вход через `auth browser` (официальный сайт) или `auth login` (SMS API; с
18.12.2026 может требовать Yandex SmartCaptcha). SMS-код и CAPTCHA вводит
только пользователь; агент не должен их получать.
Без `--confirm` чеки не создаются. При неизвестном результате или дубликате
`issue` останавливается, а позиция получает статус `unresolved`; для разбора
используются `reconcile` и ручной `resolve`. Подробно — в
`docs\moy-nalog-tool.md`.

## Анализ реальных цен и продвижения

```powershell
$env:PYTHONUTF8 = "1"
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
товара»), считает медиану, 25/75/90-й процентили по каждой цене с учётом
количества, добавляет расход «Оплаты за клик» и ДРР. Цены считаются по двум
базам: «Цена реализации» (покупатель) и «Предельная цена» (продавец) из
месячных «Отчетов по начислениям». Для ДРР по методике Ozon используется
выручка по предельной цене (`total_sales_amount` из юнит-экономики), а не
выручка нетто по цене реализации. Подробная методика, источники и команды
повторной выгрузки — в навыке `skill\ozon-price-percentiles\` (`README.md`,
`methodology.md`, `reference.md`).

Готовый XLSX можно превратить в автономный HTML-отчёт:

```powershell
python scripts\ozon_price_report_html.py `
  --xlsx "Анализ цен Ozon\Анализ цен Ozon 2025-12_2026-11.xlsx" `
  --out "Анализ цен Ozon\Анализ цен Ozon 2025-12_2026-11.html"
```

На годовой странице — KPI, выбор артикула и графики по месяцам для всех
месячных показателей. В режиме «Все артикулы» цены и соинвест средневзвешенные
по проданным единицам, ДРР — по суммарным расходам и выручке. Для точных
процентилей выберите артикул. Внешние библиотеки и сеть не нужны.

## Скачивание файлов Ozon

Общий слой для работы через браузерный мост DSH лежит в
`shared/ozon-cabinet/bridge_core.js`. Перед сниппетами задайте конфиг и
загрузите core в `site_inject`:

```js
window.__OZON_CABINET_CONFIG = {
  companyId: '<ozon.company_id из config.json>',
  organisationId: '<ID организации в рекламном кабинете>', // для performance-api
};
```

Готовые примеры — в `bridge_snippets.js`. **Не нажимайте кнопки скачивания
в интерфейсе** — Chrome открывает диалог сохранения и блокирует работу.
Файл забирайте через `fetch` и сохраняйте через DOM-снимок
(`site_capture` + `ozon_decode_batch.py`).

Общий слой копируется в оба навыка командой:

```powershell
python scripts\sync_skills.py --install
```
