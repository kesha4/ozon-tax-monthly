# Скрипты `ozon-price-percentiles`

| Файл | Назначение |
|---|---|
| `ozon_price_bridge.js` | Браузерный мост: выгрузка позаказных отчётов и аналитики «Оплата за клик» через API, без кнопок скачивания. |
| `ozon_price_percentiles.py` | Медиана, 25/75/90-й процентили, ДРР; XLSX с месяцами, годовым листом и памяткой. |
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
  --out "Анализ цен Ozon\Анализ цен Ozon 2025-12_2026-11.xlsx"
```

Скрипт печатает предупреждения при изменении формата. Проверяй их перед
передачей результата.

## Выгрузка через DSH

```js
window.__OZON_PRICE_CONFIG = {
  companyId: '<ozon.company_id>',
  organisationId: '<ID организации>',
};
```

Затем выполнить `ozon_price_bridge.js`, вызвать `downloadPerOrder`,
`fetchPpc`, `dumpBytes`, `dumpPromoJson` и забрать DOM-снимки через
`site_capture`.

## Расшифровка

```powershell
& $py scripts\ozon_decode_batch.py <dom.html> "Анализ цен Ozon\incoming"
& $py scripts\ozon_price_store_reports.py --source-dir "Анализ цен Ozon\incoming" --dest-root "Документы Ozon"
& $py scripts\ozon_decode_capture.py <dom.html> "Анализ цен Ozon\data\ozon_promo_ppc_2025-12_2026-11.json" --id promodump
```
