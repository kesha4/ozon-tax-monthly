/*
 * Ozon Seller: примеры JS для site_inject (общие функции — bridge_core.js).
 *
 * Перед использованием:
 *   1. window.__OZON_CABINET_CONFIG = {
 *        companyId: '<ozon.company_id из config.json>',
 *      };
 *   2. В site_inject выполнить shared/ozon-cabinet/bridge_core.js
 *      (или scripts/bridge_core.js рядом с навыком).
 *   3. Выполнять нужные сниппеты ниже.
 *
 * Никаких кнопок «Скачать» в интерфейсе Ozon: только fetch/XHR и
 * site_capture. Подробности — reference.md и reference-cabinet.md.
 */

// 1. Скачать self-report по ID (отчёт о реализации, выкуп и т. п.)
//    ID и report_type бери из window.__MODULE_STATE__ / __INITIAL_STATE__
//    или из site_network.
(async () => {
  const bytes = await window.__ozonCabinet.downloadSelfReport({
    reportId: '1234567890',
    reportType: 'RealizationReportGeneralBillingByExternalId',
    filename: 'Отчет о реализации товара_YYYYMMDD.xlsx',
  });
  window.__oz = window.__oz || {};
  window.__oz['realization'] = bytes;
  return {
    key: 'realization',
    size: bytes.length,
  };
})();

// 2. Скачать произвольный документ по URL из site_network / __MODULE_STATE__
//    (выкупы, компенсации, взаиморасчёты, лояльность партнёров и т. д.)
(async () => {
  const key = 'document';
  const url = '/api/site/.../download'; // подставь полный путь
  const bytes = await window.__ozonCabinet.fetchBytes(url);
  window.__oz = window.__oz || {};
  window.__oz[key] = bytes;
  return { key, size: bytes.length };
})();

// 3. Подготовить несколько файлов к site_capture:
//    байты -> base64 с маркерами @@@FILE:имя@@@ в <pre id="ozdump">
(() => {
  const names = {
    realization: 'Отчет о реализации товара_YYYYMMDD.xlsx',
  };
  const files = {};
  for (const [key, name] of Object.entries(names)) {
    const bytes = window.__oz && window.__oz[key];
    if (bytes) files[name] = bytes;
  }
  return window.__ozonCabinet.dumpBytes(files, 'ozdump');
})();

// 4. Положить JSON в <pre id="promodump"> (для отладки/выгрузки)
(() => {
  const payload = { note: 'пример', data: window.__oz || {} };
  return window.__ozonCabinet.dumpJson(payload, 'promodump');
})();

// 5. Список справочных отчётов о реализации за год
(async () => {
  const j = await window.__ozonCabinet.listRealizationReference(
    '2025-01-01',
    '2025-12-31',
  );
  return (j.documents || []).map((d) => ({
    id: d.id,
    date: d.date,
    name: d.name,
    fileName: d.file_name,
    type: d.document_type && d.document_type.code,
  }));
})();

// 6. Убрать временный элемент из DOM
(() => {
  document.getElementById('ozdump')?.remove();
  document.getElementById('promodump')?.remove();
  return 'cleaned';
})();
