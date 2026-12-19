# Ozon Cabinet: общий слой для браузерного моста DSH

Общие функции для работы с личным кабинетом Ozon Seller через браузерный мост
DSH (`site_inject` / `site_capture`). Используется навыками
`ozon-tax-monthly` и `ozon-price-percentiles`.

## Состав

| Файл | Назначение |
|---|---|
| `bridge_core.js` | Конфиг кабинета, заголовки, `fetchBytes` / `fetchJson`, список справочных отчётов о реализации, `ask → status → download` для self-reports, упаковка файлов и JSON в DOM. |
| `decode_batch.py` | Восстановление нескольких xlsx/pdf из DOM-снимка `site_capture`. |
| `decode_capture.py` | Восстановление одного файла из DOM-снимка. |
| `reference.md` | Общие эндпоинты, заголовки, грабли и диагностика. |
| `config.example.json` | Минимальный шаблон ID кабинета и организации. |

## Быстрое использование

1. На подключённой вкладке `seller.ozon.ru` задать:

```js
window.__OZON_CABINET_CONFIG = {
  companyId: '<ozon.company_id>',
  organisationId: '<ID организации в рекламном кабинете>', // нужен для performance-api
};
```

2. В `site_inject` выполнить `bridge_core.js`. Появится `window.__ozonCabinet`.

3. Использовать методы:

```js
// произвольный документ по URL из site_network / __MODULE_STATE__
const bytes = await __ozonCabinet.fetchBytes(url);

// self-report: ask → status → download
const report = await __ozonCabinet.downloadSelfReport({
  reportId: '1234567890',
  reportType: 'RealizationReportGeneralBillingByExternalId',
  filename: 'Отчет о реализации товара_YYYYMMDD.xlsx',
});

// список справочных позаказных отчётов
const ref = await __ozonCabinet.listRealizationReference('2025-01-01', '2025-12-31');

// положить файлы/JSON в DOM для site_capture
__ozonCabinet.dumpBytes({ 'file.xlsx': bytes });
__ozonCabinet.dumpJson({ ok: true }, 'promodump');
```

4. Забрать DOM-снимок через `site_capture` и восстановить файлы:

```powershell
python scripts\ozon_decode_batch.py "<dom.html>" "<папка>"
python scripts\ozon_decode_capture.py "<dom.html>" "<файл>" --id promodump
```

## Важно

- **Не нажимать кнопки «Скачать» в интерфейсе Ozon** — откроется системный
  диалог Chrome. Всё берётся через `fetch`/XHR и `site_capture`.
- `bridge_core.js` рассчитан на выполнение в контексте страницы Ozon через
  `site_inject`, а не в Node.js.
- Для `/download` self-reports нужны оба параметра: `filename` и `file_name`.
- `organisationId` нужен только для рекламной аналитики (`performance-api`).
  Для финансовых отчётов достаточно `companyId`.
- В файлах библиотеки нет ID конкретного кабинета и данных продаж.

## Синхронизация навыков

Общие файлы копируются в навыки командой из корня проекта:

```powershell
python scripts\sync_skills.py --install
```

Без `--install` обновляются только папки `skill/` в репозитории. С `--install`
дополнительно обновляются установленные копии в `~/.dsh/skills/`.

Дополнительно sync-скрипт собирает
`skill/ozon-price-percentiles/scripts/ozon_price_bridge.js` из
`bridge_core.js` и `ozon_price_extension.js`. Для навыка `ozon-tax-monthly`
он копирует `bridge_snippets.js` и общий слой в `scripts/`.
