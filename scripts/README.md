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
- `ozon.company_id` — ID кабинета (для браузерных сниппетов).

`config.json` и все отчёты/выгрузки/скриншоты добавлены в `.gitignore`.
Не коммитьте их.

## Скрипты

| Файл | Назначение |
|---|---|
| `ozon_config.py` | Загрузка и проверка `config.json`. |
| `ozon_analyze.py` | Месячный разбор: отчёт о реализации, выкупы, возвраты, лояльность партнёров, KCBRAIN и 1%. |
| `ozon_analyze_year.py` | Годовой разбор недостающих чеков по юрлицам (6%). |
| `ozon_price_bridge.js` | Браузерный мост: выгрузка позаказных отчётов о реализации и аналитики «Оплата за клик» через API, без кнопок скачивания. |
| `ozon_price_percentiles.py` | Медиана, 25/75/90-й процентили реальных цен, ДРР и XLSX на 12 месяцев + годовой лист. |
| `ozon_price_store_reports.py` | Раскладывает расшифрованные отчёты о реализации по папкам месяцев. |
| `ozon_decode_capture.py` | Восстановление одного файла из DOM-снимка `site_capture`. |
| `ozon_decode_batch.py` | Восстановление нескольких файлов из одного DOM-снимка. |
| `ozon_dump_xlsx.py` | Текстовый дамп всех листов XLSX. |
| `ozon_extract_pdf_text.py` | Извлечение текста из PDF (УПД/УКД). |
| `ozon_upload_server.py` | Локальный HTTP-приёмник (не работает на Ozon из-за CSP; оставлен как пример). |
| `bridge_snippets.js` | JS-сниппеты для браузерного моста DSH. |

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

## Анализ реальных цен и продвижения

```powershell
$env:PYTHONUTF8 = "1"
python scripts\ozon_price_percentiles.py `
  --start-month 2025-12 `
  --end-month 2026-11 `
  --reports-dir "Документы Ozon" `
  --promo-json "Анализ цен Ozon\data\ozon_promo_ppc_2025-12_2026-11.json" `
  --out "Анализ цен Ozon\Анализ цен Ozon 2025-12_2026-11.xlsx"
```

Скрипт читает позаказные отчёты о реализации (или помесячные «Отчет о реализации
товара»), считает медиану, 25/75/90-й процентили по каждой цене с учётом
количества, добавляет расход «Оплаты за клик» и ДРР. Подробная методика,
источники и команды повторной выгрузки — в навыке
`skill\ozon-price-percentiles\` (`README.md`, `methodology.md`, `reference.md`).

## Скачивание файлов Ozon

Автоматическое скачивание через браузерный мост DSH описано в `bridge_snippets.js`.
**Не нажимайте кнопки скачивания в интерфейсе** — Chrome открывает диалог
сохранения и блокирует работу. URL берите из `window.__MODULE_STATE__`,
`window.__INITIAL_STATE__` или `site_network`, файл забирайте через `fetch`
и сохраняйте через DOM-снимок (`site_capture` + `ozon_decode_batch.py`).

`x-o3-company-id` в сниппетах замените на `ozon.company_id` из `config.json`.
