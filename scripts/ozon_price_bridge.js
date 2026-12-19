/*
 * ВНИМАНИЕ: файл сгенерирован scripts/sync_skills.py.
 * Не редактируйте его вручную.
 * Исходники: shared/ozon-cabinet/bridge_core.js
 * и skill/ozon-price-percentiles/scripts/ozon_price_extension.js.
 */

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

/*
 * Ozon Seller → аналитика цен: расширение к общему слою ozon-cabinet.
 *
 * Перед запуском должны быть выполнены:
 *   1. window.__OZON_CABINET_CONFIG = { companyId, organisationId };
 *   2. scripts/bridge_core.js (создаёт window.__ozonCabinet).
 *
 * Файл scripts/ozon_price_bridge.js — это склейка bridge_core.js и этого
 * расширения; его можно выполнить одним site_inject.
 */
(() => {
  const cab = window.__ozonCabinet;
  if (!cab) {
    throw new Error(
      'Сначала загрузите shared/ozon-cabinet/bridge_core.js ' +
        '(создаёт window.__ozonCabinet)',
    );
  }

  window.__ozonPrice = {
    ready: true,
    OZON: {
      companyId: cab.companyId,
      organisationId: cab.organisationId,
      financeHeaders: cab.financeHeaders,
      performanceHeaders: cab.performanceHeaders,
    },

    async listRealizationReference(from, to) {
      return await cab.listRealizationReference(from, to);
    },

    /**
     * Скачивает позаказные отчёты о реализации за месяцы YYYY-MM.
     * Результат: window.__oz[месяц] = Uint8Array,
     * window.__ozNames[месяц] = имя файла.
     */
    async downloadPerOrder(months, opts = {}) {
      const reportType =
        opts.reportType || 'RealizationReportByPostingBillingByExternalId';
      const results = [];
      window.__oz = window.__oz || {};
      window.__ozNames = window.__ozNames || {};

      const docsByMonth = {};
      const years = [...new Set(months.map((m) => m.slice(0, 4)))];
      for (const year of years) {
        const j = await cab.listRealizationReference(
          `${year}-01-01`,
          `${year}-12-31`,
        );
        for (const d of j.documents || []) {
          const date = (d.date || '').slice(0, 10);
          const month = date.slice(0, 7);
          if (!months.includes(month)) continue;
          if (docsByMonth[month]) continue;
          if (
            d.document_type &&
            d.document_type.code &&
            d.document_type.code !== reportType
          ) {
            continue;
          }
          docsByMonth[month] = d;
        }
      }

      for (const month of months) {
        const doc = docsByMonth[month];
        if (!doc) {
          results.push({ month, error: 'документ не найден в reference' });
          continue;
        }
        try {
          const fileName = doc.file_name;
          const bytes = await cab.downloadSelfReport({
            reportId: doc.id,
            reportType,
            filename: fileName,
            pollIntervalMs: opts.pollIntervalMs,
            pollAttempts: opts.pollAttempts,
          });
          window.__oz[month] = bytes;
          window.__ozNames[month] = fileName;
          results.push({
            month,
            status: 200,
            size: bytes.length,
            fileName,
          });
        } catch (e) {
          results.push({ month, error: String(e) });
        }
      }
      return results;
    },

    /**
     * Аналитика «Оплата за клик» по SKU за каждый месяц.
     * Результат: window.__promo[месяц] = { month, rows, total }.
     */
    async fetchPpc(months, opts = {}) {
      if (!cab.organisationId) {
        throw new Error(
          'Для аналитики нужен organisationId в window.__OZON_CABINET_CONFIG',
        );
      }
      const pageSize = opts.pageSize || 100;
      const promotionType = 'PROMOTION_TYPE_COST_PER_CLICK';
      window.__promo = window.__promo || {};
      const results = [];

      for (const month of months) {
        const { first, last } = cab.monthBounds(month);
        const all = [];
        try {
          let page = 1;
          let total = 0;
          while (page <= 100) {
            const body = {
              filters: {
                promotionTypes: [promotionType],
                dateBoundsFormatted: {
                  from: `${first}T00:00:00+03:00`,
                  to: `${last}T23:59:59+03:00`,
                },
                platform: ['OZON', 'OZON_SELECT'],
              },
              groupBy: 'GROUP_BY_SKU',
              page: String(page),
              pageSize: String(pageSize),
              sortBy: { sortBy: 'SORT_BY_INVALID', desc: true },
              disableModelAttribution: false,
              enableAutopilotGrouping: false,
            };
            const r = await fetch(
              '/performance-api/seller-api/adv-performance-adrev/adrev/v1/stats',
              {
                method: 'POST',
                credentials: 'include',
                headers: cab.performanceHeaders,
                body: JSON.stringify(body),
              },
            );
            const j = await r.json();
            if (!r.ok || j.error) {
              throw new Error(`stats: HTTP ${r.status} ${j.error || ''}`);
            }
            total = Number(j.total || 0);
            for (const o of j.objects || []) {
              if (o.name === 'Итого') continue;
              all.push(o);
            }
            if (page * pageSize >= total) break;
            page += 1;
          }

          const bySku = {};
          for (const o of all) {
            const sku = o.subname;
            if (!sku) continue;
            const mt = o.metrics || {};
            const cur = (bySku[sku] = bySku[sku] || {
              sku,
              name: o.name || '',
              expenses: 0,
              clicks: 0,
              views: 0,
              orders: 0,
              sales: 0,
            });
            if (o.name) cur.name = o.name;
            cur.expenses += Number(mt.expenses || 0);
            cur.clicks += Number(mt.clicks || 0);
            cur.views += Number(mt.views || 0);
            cur.orders += Number(mt.orders || 0);
            cur.sales += Number(mt.sales || 0);
          }
          const rows = Object.values(bySku);
          for (const row of rows) {
            row.drr =
              row.sales > 0 ? (row.expenses / row.sales) * 100 : null;
          }
          window.__promo[month] = { month, rows, total };
          results.push({
            month,
            rows: rows.length,
            total,
            expenses:
              Math.round(
                rows.reduce((a, b) => a + b.expenses, 0) * 100,
              ) / 100,
          });
        } catch (e) {
          results.push({ month, error: String(e) });
        }
      }
      return results;
    },

    /**
     * Юнит-экономика Ozon по SKU за месяцы. Нужна для ДРР по методике Ozon:
     * total_sales_amount — «Продажи» по предельной цене (с бонусами и
     * соинвестированием), а не цена, которую платит покупатель.
     * Результат: window.__unitEcon[месяц] = { month, items, total_items_count }.
     */
    async fetchUnitEconomics(months, opts = {}) {
      const pageSize = opts.pageSize || 1000;
      const results = [];
      window.__unitEcon = window.__unitEcon || {};

      for (const month of months) {
        const { first, last } = cab.monthBounds(month);
        const all = [];
        try {
          let page = 1;
          let totalCount = 0;
          while (page <= 100) {
            const body = {
              period_begin: first,
              period_end: last,
              sorting: { type: 'ByGeneralProfit', direction: 'Desc' },
              pagination: { page_number: page, page_size: pageSize },
              expenses_type: 'General',
            };
            const r = await fetch(
              '/api/site/self-unit-economics-gateway/items/page',
              {
                method: 'POST',
                credentials: 'include',
                headers: {
                  ...cab.financeHeaders,
                  'content-type': 'application/json',
                },
                body: JSON.stringify(body),
              },
            );
            const j = await r.json();
            if (!r.ok || j.error) {
              throw new Error(
                `unit-economics: HTTP ${r.status} ${j.error || ''}`,
              );
            }
            totalCount = Number(j.total_items_count || 0);
            const batch = j.items || [];
            all.push(...batch);
            if (page * pageSize >= totalCount || batch.length === 0) break;
            page += 1;
          }

          const rows = all.map((x) => ({
            sku: String(x.item_id?.value ?? ''),
            article: x.item?.article || '',
            name: x.item?.name || '',
            current_price: x.current_price?.amount ?? null,
            orders_qty: x.orders_quantity ?? 0,
            delivered_qty: x.delivered_items_quantity?.quantity ?? 0,
            returned_qty: x.returned_items_quantity?.quantity ?? 0,
            revenue: x.sales?.revenue?.amount ?? 0,
            bonus: x.sales?.bonus ?? 0,
            coinvestment: x.sales?.coinvestment?.amount ?? 0,
            total_sales_amount: x.sales?.total_sales_amount?.amount ?? 0,
            pay_per_click: x.advertising?.pay_per_click?.amount ?? 0,
            advertising_total: x.advertising?.total?.amount ?? 0,
            item_profit: x.item_profit?.amount ?? 0,
          }));
          window.__unitEcon[month] = {
            month,
            items: rows,
            total_items_count: totalCount,
          };
          results.push({
            month,
            items: rows.length,
            total_items_count: totalCount,
            total_sales_amount:
              Math.round(
                rows.reduce((a, b) => a + b.total_sales_amount, 0) * 100,
              ) / 100,
            delivered_qty: rows.reduce((a, b) => a + b.delivered_qty, 0),
          });
        } catch (e) {
          results.push({ month, error: String(e) });
        }
      }
      return results;
    },

    /**
     * Месячные «Отчеты по начислениям» (XLSX) — источник цены продавца
     * («Предельная цена» в строках «Сумма реализации»).
     * Результат: window.__accruals[месяц] = Uint8Array.
     */
    async fetchAccruals(months) {
      window.__accruals = window.__accruals || {};
      const results = [];
      for (const month of months) {
        const { first, last } = cab.monthBounds(month);
        const url =
          '/api/site/self-gateway/api/accruals/reports/download' +
          '?date_from=' +
          encodeURIComponent(first) +
          '&date_to=' +
          encodeURIComponent(last);
        try {
          const bytes = await cab.fetchBytes(url, {
            headers: {
              accept: 'application/octet-stream, application/json, */*',
            },
          });
          window.__accruals[month] = bytes;
          results.push({ month, bytes: bytes.length });
        } catch (e) {
          results.push({ month, error: String(e) });
        }
      }
      return results;
    },

    dumpAccruals(months) {
      const files = {};
      for (const month of months) {
        const bytes = window.__accruals && window.__accruals[month];
        if (!bytes) continue;
        files[`accruals_${month}.xlsx`] = bytes;
      }
      const out = cab.dumpBytes(files, 'accrualsdump');
      return { months: out.files, base64Length: out.base64Length };
    },

    dumpBytes(months) {
      const files = {};
      for (const month of months) {
        const arr = window.__oz && window.__oz[month];
        if (!arr) continue;
        const lastDay = cab.monthBounds(month).last.replace(/-/g, '');
        const name =
          (window.__ozNames && window.__ozNames[month]) ||
          `Позаказный отчет о реализации_${lastDay}.xlsx`;
        files[name] = arr;
      }
      const out = cab.dumpBytes(files, 'ozdump');
      return { months: months.length, base64Length: out.base64Length };
    },

    dumpPromoJson() {
      const payload = {
        source:
          'Ozon Seller → Продвижение → Аналитика продвижения (adv-performance-adrev/adrev/v1/stats)',
        promotion_type: 'PROMOTION_TYPE_COST_PER_CLICK',
        promotion_name: 'Оплата за клик',
        exported_at: new Date().toISOString(),
        months: window.__promo || {},
      };
      const out = cab.dumpJson(payload, 'promodump');
      return {
        months: Object.keys(payload.months).length,
        jsonLength: out.jsonBytes,
      };
    },

    dumpUnitEconomicsJson() {
      const payload = {
        source:
          'Ozon Seller → Финансы → Экономика магазина → Юнит-экономика (self-unit-economics-gateway/items/page)',
        exported_at: new Date().toISOString(),
        fields: {
          total_sales_amount:
            'Продажи по предельной цене (с бонусами и соинвестированием), ₽',
          revenue: 'Выручка продавца, ₽',
          bonus: 'Баллы/бонусы Ozon, ₽',
          coinvestment: 'Соинвестирование партнёров, ₽',
          delivered_qty: 'Доставлено товаров, шт',
          orders_qty: 'Заказов, шт',
          pay_per_click: 'Расход на оплату за клик, ₽ (отрицательный)',
        },
        months: window.__unitEcon || {},
      };
      const out = cab.dumpJson(payload, 'uedump');
      return {
        months: Object.keys(payload.months).length,
        jsonLength: out.jsonBytes,
      };
    },
  };

  return 'window.__ozonPrice готов';
})();
