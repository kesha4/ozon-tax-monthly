# Скрипты `ozon-price-percentiles`

| Файл | Назначение |
|---|---|
| `bridge_core.js` | Общий слой Ozon Cabinet: конфиг, заголовки, self-reports, dump в DOM. |
| `ozon_price_extension.js` | Расширение для цен и «Оплаты за клик» (без общего кода). |
| `ozon_price_bridge.js` | Готовая сборка `bridge_core.js` + `ozon_price_extension.js`; собрана `sync_skills.py`. |
| `ozon_price_percentiles.py` | 25/75/90-й процентили и медиана по цене реализации и предельной цене, «Соинвест по медиане», ДРР; XLSX с месяцами, годовым листом и памяткой. |
| `ozon_price_report_html.py` | Превращает XLSX в автономный HTML-отчёт: годовая страница с графиками по месяцам, месячные таблицы и «Памятка». |
| `ozon_price_report_template.html` | Шаблон HTML-отчёта: разметка, CSS и JavaScript с графиками. |
| `ozon_price_store_reports.py` | Раскладывает расшифрованные отчёты по папкам `YYYY-MM` или `YYYY/MM`. |
| `ozon_decode_batch.py` | Восстанавливает несколько xlsx/pdf из DOM-снимка `site_capture`. |
| `ozon_decode_capture.py` | Восстанавливает один файл из DOM-снимка. |

## Зависимости

Из корня навыка:

```powershell
python -m pip install -r requirements.txt
```

## Быстрый запуск

```powershell
$py = "python"   # или путь к вашему Python
& $py scripts\ozon_price_percentiles.py `
  --start-month 2025-12 --end-month 2026-11 `
  --reports-dir "Документы Ozon" `
  --promo-json "Анализ цен Ozon\data\ozon_promo_ppc_2025-12_2026-11.json" `
  --unit-econ-json "Анализ цен Ozon\data\ozon_unit_economics_2025-12_2026-11.json" `
  --accruals-dir "Анализ цен Ozon\data\accruals" `
  --out "Анализ цен Ozon\Анализ цен Ozon 2025-12_2026-11.xlsx"
```

Скрипт печатает предупреждения при изменении формата. Проверяй их перед
передачей результата.

## HTML-отчёт

```powershell
& $py scripts\ozon_price_report_html.py `
  --xlsx "Анализ цен Ozon\Анализ цен Ozon 2025-12_2026-11.xlsx" `
  --out "Анализ цен Ozon\Анализ цен Ozon 2025-12_2026-11.html"
```

Отчёт самодостаточен: CSS, JavaScript и данные встроены в HTML. Внешние
библиотеки и сеть не нужны. На годовой странице графики по умолчанию
показывают все артикулы; точные процентили — после выбора артикула.

## Выгрузка через DSH

```js
window.__OZON_CABINET_CONFIG = {
  companyId: '<ozon.company_id>',
  organisationId: '<ID организации>',
};
```

Затем выполнить `ozon_price_bridge.js` (готовую сборку), вызвать
`downloadPerOrder`, `fetchPpc`, `fetchUnitEconomics`, `fetchAccruals`,
`dumpBytes`, `dumpPromoJson`, `dumpUnitEconomicsJson`, `dumpAccruals`
и забрать DOM-снимки через `site_capture`. Старое имя
`window.__OZON_PRICE_CONFIG` поддерживается для совместимости.

## Расшифровка

```powershell
& $py scripts\ozon_decode_batch.py <dom.html> "Анализ цен Ozon\incoming"
& $py scripts\ozon_price_store_reports.py --source-dir "Анализ цен Ozon\incoming" --dest-root "Документы Ozon"
& $py scripts\ozon_decode_capture.py <dom.html> "Анализ цен Ozon\data\ozon_promo_ppc_2025-12_2026-11.json" --id promodump
& $py scripts\ozon_decode_capture.py <dom.html> "Анализ цен Ozon\data\ozon_unit_economics_2025-12_2026-11.json" --id uedump
& $py scripts\ozon_decode_batch.py <dom.html> "Анализ цен Ozon\data\accruals" --id accrualsdump
```
