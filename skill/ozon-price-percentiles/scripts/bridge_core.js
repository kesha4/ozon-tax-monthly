/*
 * Ozon Seller: общий слой для работы через браузерный мост DSH.
 *
 * Что здесь:
 *   - конфиг кабинета и заголовки запросов;
 *   - fetchBytes / fetchJson с cookie страницы;
 *   - список справочных отчётов о реализации;
 *   - ask → status → download для self-reports;
 *   - упаковка байтов/JSON в DOM для site_capture.
 *
 * Перед запуском:
 *   window.__OZON_CABINET_CONFIG = {
 *     companyId: '<ozon.company_id>',
 *     organisationId: '<ID организации в рекламном кабинете>',
 *   };
 *
 * organisationId нужен только для рекламной аналитики (performance-api).
 * Для работы с финансами достаточно companyId.
 *
 * Важно: не нажимать кнопки «Скачать» в интерфейсе Ozon — Chrome откроет
 * системный диалог сохранения. Всё забирается через fetch/XHR, а байты
 * складываются в DOM и забираются через site_capture.
 */
(() => {
  const raw =
    window.__OZON_CABINET_CONFIG ||
    window.__OZON_PRICE_CONFIG ||
    {};
  const nested = raw.ozon || {};

  const companyId = String(
    raw.companyId ?? raw.company_id ?? nested.company_id ?? '',
  ).trim();
  const organisationId = String(
    raw.organisationId ?? raw.organisation_id ?? nested.organisation_id ?? '',
  ).trim();

  if (!/^\d+$/.test(companyId)) {
    throw new Error(
      'Задайте window.__OZON_CABINET_CONFIG = {companyId, organisationId?}. ' +
        'companyId — из config.json (ozon.company_id). ' +
        'organisationId нужен для аналитики продвижения.',
    );
  }

  const financeHeaders = {
    accept: 'application/json, text/plain, */*',
    'x-app-type': 'sc',
    'x-o3-app-name': 'seller-ui',
    'x-o3-company-id': companyId,
    'x-o3-language': 'ru',
    'x-o3-page-type': 'finances-other',
  };

  const performanceHeaders = {
    accept: 'application/json, text/plain, */*',
    'content-type': 'application/json',
    'x-o3-app-name': 'performance-sc',
    'x-o3-company-id': companyId,
    'x-o3-language': 'ru',
  };
  if (organisationId) {
    performanceHeaders['x-adv-current-organisation'] = organisationId;
  }

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  // YYYY-MM → первое и последнее число месяца
  const monthBounds = (month) => {
    const [y, m] = month.split('-').map(Number);
    const first = `${y}-${String(m).padStart(2, '0')}-01`;
    const lastObj = new Date(Date.UTC(y, m, 0));
    const last = `${lastObj.getUTCFullYear()}-${String(
      lastObj.getUTCMonth() + 1,
    ).padStart(2, '0')}-${String(lastObj.getUTCDate()).padStart(2, '0')}`;
    return { first, last };
  };

  const bytesToBase64 = (arr) => {
    let bin = '';
    for (let i = 0; i < arr.length; i += 0x8000) {
      bin += String.fromCharCode.apply(null, arr.subarray(i, i + 0x8000));
    }
    return btoa(bin);
  };

  const putPre = (id, text) => {
    const pre = document.getElementById(id) || document.createElement('pre');
    pre.id = id;
    pre.style.display = 'none';
    pre.textContent = text;
    if (!pre.isConnected) document.body.appendChild(pre);
  };

  const fetchWithHeaders = async (url, opts = {}) => {
    const headers = { ...financeHeaders, ...(opts.headers || {}) };
    const r = await fetch(url, {
      credentials: opts.credentials || 'include',
      ...opts,
      headers,
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}: ${url}`);
    return r;
  };

  const fetchBytes = async (url, opts = {}) => {
    const r = await fetchWithHeaders(url, opts);
    return new Uint8Array(await r.arrayBuffer());
  };

  const fetchJson = async (url, opts = {}) => {
    const r = await fetchWithHeaders(url, opts);
    return await r.json();
  };

  const listRealizationReference = async (from, to) => {
    const url =
      '/api/site/self-gateway/finance/documents/realization/reference?from=' +
      encodeURIComponent(from) +
      '&to=' +
      encodeURIComponent(to);
    return await fetchJson(url);
  };

  /**
   * Скачивает документ через self-reports API: ask → status → download.
   * Возвращает Uint8Array.
   *
   * opts: {reportId, reportType, filename, language?, pollIntervalMs?, pollAttempts?}
   */
  const downloadSelfReport = async (opts) => {
    const reportId = String(opts.reportId);
    const reportType = opts.reportType;
    const filename = opts.filename;
    const language = opts.language || 'ru';
    const pollIntervalMs = opts.pollIntervalMs || 700;
    const pollAttempts = opts.pollAttempts || 60;
    if (!reportId || !reportType || !filename) {
      throw new Error(
        'downloadSelfReport: нужны reportId, reportType и filename',
      );
    }

    const query =
      'report_type=' +
      encodeURIComponent(reportType) +
      '&language=' +
      encodeURIComponent(language) +
      '&filename=' +
      encodeURIComponent(filename);

    const ask = await fetch(
      '/api/site/self-reports/api/reports/ask',
      {
        method: 'POST',
        credentials: 'include',
        headers: { ...financeHeaders, 'content-type': 'application/json' },
        body: JSON.stringify({
          report_id: Number(reportId),
          report_type: reportType,
          language,
          filename,
        }),
      },
    );
    if (!ask.ok) throw new Error(`ask: HTTP ${ask.status}`);

    let status = '';
    for (let i = 0; i < pollAttempts; i++) {
      await sleep(pollIntervalMs);
      const sr = await fetch(
        `/api/site/self-reports/api/reports/${reportId}/status?${query}`,
        { credentials: 'include', headers: financeHeaders },
      );
      const sj = await sr.json();
      status = sj.status;
      if (status === 'Ready' || status === 'Failed') break;
    }
    if (status !== 'Ready') {
      throw new Error(`отчёт не готов: status=${status || 'unknown'}`);
    }

    // Важно: Ozon ждёт и filename, и file_name.
    const dr = await fetch(
      `/api/site/self-reports/api/reports/${reportId}/download?${query}&file_name=` +
        encodeURIComponent(filename),
      { credentials: 'include', headers: financeHeaders },
    );
    if (!dr.ok) throw new Error(`download: HTTP ${dr.status}`);
    return new Uint8Array(await dr.arrayBuffer());
  };

  /**
   * Складывает файлы в <pre id="ozdump"> с маркерами @@@FILE:имя@@@.
   *
   * files:
   *   { "имя1.xlsx": Uint8Array, "имя2.pdf": Uint8Array }
   *   или [{ name, bytes }, ...]
   */
  const dumpBytes = (files, elementId = 'ozdump') => {
    let combined = '';
    let count = 0;
    const entries = Array.isArray(files)
      ? files
      : Object.entries(files || {}).map(([name, bytes]) => ({ name, bytes }));
    for (const entry of entries) {
      if (!entry || !entry.name || !entry.bytes) continue;
      combined +=
        `@@@FILE:${entry.name}@@@\n` +
        `${bytesToBase64(entry.bytes)}\n`;
      count += 1;
    }
    putPre(elementId, combined);
    return { files: count, base64Length: combined.length };
  };

  /**
   * Складывает JSON в <pre> в base64.
   */
  const dumpJson = (payload, elementId = 'promodump') => {
    const bytes = new TextEncoder().encode(JSON.stringify(payload));
    putPre(elementId, bytesToBase64(bytes));
    return {
      jsonBytes: bytes.length,
      base64Length: getPreLength(elementId),
    };
  };

  const getPreLength = (id) => {
    const pre = document.getElementById(id);
    return pre && pre.textContent ? pre.textContent.length : 0;
  };

  window.__ozonCabinet = {
    ready: true,
    config: { companyId, organisationId },
    companyId,
    organisationId,
    financeHeaders,
    performanceHeaders,
    sleep,
    monthBounds,
    firstLastDay: monthBounds,
    fetchBytes,
    fetchJson,
    fetchWithHeaders,
    listRealizationReference,
    downloadSelfReport,
    dumpBytes,
    dumpJson,
    putPre,
    bytesToBase64,
  };

  return 'window.__ozonCabinet готов';
})();
