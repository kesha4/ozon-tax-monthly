/*
 * JS-сниппеты для site_inject (мост к Chrome).
 *
 * Зачем: site_inject обрезает длинные ответы, а base64-строка XLSX/PDF
 * длиннее ~4 КБ. Поэтому байты складываются в window.__oz, затем base64
 * кладётся в DOM (<pre id="ozdump">), а site_capture сохраняет DOM в файл
 * на диске. После этого scripts/ozon_decode_capture.py восстанавливает файл.
 *
 * Важно:
 *   - site_inject выполняется в контексте страницы, поэтому fetch идёт с
 *     куками и заголовками страницы;
 *   - Ozon требует x-o3-company-id и x-app-type (см. ниже);
 *   - диалог сохранения Chrome можно отменять — мы не используем загрузку
 *     браузером, а забираем ответ через fetch.
 */

// 1. Забрать бинарный документ и положить в window.__oz
// URL и ключ подставьте свои. ID обычно виден в site_network после клика.
(async () => {
  const key = 'document'; // произвольный ключ
  const url = '/api/site/.../download'; // полный путь из site_network
  const headers = {
    accept: 'application/json, text/plain, */*',
    'x-app-type': 'sc',
    'x-o3-app-name': 'seller-ui',
    'x-o3-company-id': 'YOUR_COMPANY_ID', // значение из config.json → ozon.company_id
    'x-o3-language': 'ru',
    'x-o3-page-type': 'finances-other',
  };
  const r = await fetch(url, { credentials: 'include', headers });
  const b = await r.arrayBuffer();
  window.__oz = window.__oz || {};
  window.__oz[key] = new Uint8Array(b);
  return {
    key,
    status: r.status,
    size: b.byteLength,
    disposition: r.headers.get('content-disposition'),
    type: r.headers.get('content-type'),
  };
})();

// 2а. Подготовить DOM для site_capture (весь файл одним base64)
(() => {
  const key = 'document';
  const d = window.__oz[key];
  let bin = '';
  for (let i = 0; i < d.length; i += 0x8000) {
    bin += String.fromCharCode.apply(null, d.subarray(i, i + 0x8000));
  }
  const pre = document.getElementById('ozdump') || document.createElement('pre');
  pre.id = 'ozdump';
  pre.style.display = 'none';
  pre.textContent = btoa(bin);
  if (!pre.isConnected) document.body.appendChild(pre);
  return { key, base64Length: pre.textContent.length, size: d.length };
})();
// Затем: site_capture selector="#ozdump" maxNodes=5 settleMs=0 dir="ozdumpX"
// Затем: python scripts/ozon_decode_capture.py <dom.html> <output.xlsx>

// 2б. Если файл очень большой: вернуть часть base64 по смещению
// (полезно, если site_capture недоступен). 2000 байт = ~2668 символов.
(() => {
  const key = 'document';
  const offset = 0;
  const len = 2000;
  const d = window.__oz[key];
  const part = d.subarray(offset, offset + len);
  let bin = '';
  for (let i = 0; i < part.length; i += 0x8000) {
    bin += String.fromCharCode.apply(null, part.subarray(i, i + 0x8000));
  }
  return { offset, len: part.length, total: d.length, b64: btoa(bin) };
})();

// 3. Убрать временный элемент
(() => {
  document.getElementById('ozdump')?.remove();
  return 'cleaned';
})();

/*
 * Разведанные эндпоинты Ozon (ID меняются, ищите в site_network):
 *
 * Отчёт о реализации (через self-reports):
 *   GET /api/site/self-reports/api/reports/{id}/download?report_type=RealizationReportGeneralBillingByExternalId&language=ru&filename=...
 *
 * Выкупы маркетплейсом:
 *   GET /api/site/billing-buyout-reports/api/buyout/documents/v2/realization-report/{id}/download
 *   GET /api/site/billing-buyout-reports/api/buyout/documents/v2/cancellation-report/{id}/download
 *   GET /api/site/billing-buyout-reports/api/buyout/documents/v2/upd2/{id}/download
 *
 * Отчёт о взаиморасчётах (analyticalReports):
 *   GET /api/site/erpmp-reports/api/reports/{id}/download?file_name=...&language=ru&report_sys_name=DocumentRealizationReportCommissionMutualSettlement
 *
 * Отчёт по механикам лояльности партнёров (analyticalReports):
 *   GET /api/site/self-realization-report/api/reports/{companyId}/coinvestment/details/download?reportId={id}&type=CoinvestmentDetailsReportByExternalId&language=ru
 *
 * Проверка отсутствия/наличия "Акт о премии за расчёты баллами" и отчётов
 * о компенсациях: раздел Финансы → Документы → Компенсации и прочие начисления.
 */
