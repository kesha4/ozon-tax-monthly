/*
 * Ozon Seller → выгрузка отчётов о реализации и аналитики «Оплата за клик»
 * через браузерный мост DSH (site_inject / site_capture).
 *
 * ВАЖНО: не нажимать кнопки «Скачать» в интерфейсе Ozon — Chrome откроет
 * системный диалог сохранения и заблокирует работу. Здесь всё берётся
 * через fetch/XHR с cookie страницы, а байты складываются в DOM и
 * забираются через site_capture.
 *
 * Как использовать:
 *   1. Открыть подключённую вкладку seller.ozon.ru (любую страницу кабинета).
 *   2. В site_inject выполнить содержимое этого файла (или его нужную часть).
 *      После выполнения на странице появится объект window.__ozonPrice.
 *   3. Вызвать нужные методы:
 *
 *        await __ozonPrice.downloadPerOrder(['2025-12', '2026-01']);
 *        await __ozonPrice.fetchPpc(['2025-12', '2026-01']);
 *
 *      Для одного месяца:
 *        await __ozonPrice.downloadPerOrder(['2026-10']);
 *        await __ozonPrice.fetchPpc(['2026-10']);
 *
 *   4. Подготовить DOM для site_capture:
 *        __ozonPrice.dumpBytes(['2025-12', '2026-01']);  // <pre id="ozdump">
 *        __ozonPrice.dumpPromoJson();                    // <pre id="promodump">
 *   5. Забрать пакеты:
 *        site_capture selector="#ozdump"  dir="captures/ozon_price"
 *        site_capture selector="#promodump" dir="captures/ozon_promo"
 *   6. Восстановить файлы:
 *        python scripts/ozon_decode_batch.py <dom.html> "<папка>"
 *        python scripts/ozon_decode_capture.py <dom.html> "<файл.json>" --id promodump
 *
 * Перед запуском задайте идентификаторы кабинета (их нет в файле):
 *   window.__OZON_PRICE_CONFIG = {
 *     companyId: '<ozon.company_id из config.json>',
 *     organisationId: '<ID организации в рекламном кабинете>'
 *   };
 * organisationId виден в сетевых запросах performance-api:
 *   заголовок x-adv-current-organisation или путь /organisation/{id}/access_type.
 * Откройте «Продвижение → Аналитика продвижения» и посмотрите site_network.
 * Если идентификаторы не заданы, скрипт сразу сообщит об ошибке.
 *
 * ВАЖНО про формат отчёта о реализации:
 *   У Ozon меняется набор колонок (например, с июля 2026 пропали
 *   «Баллы за скидки», «Цена до скидок» и др.). Скрипт анализа
 *   scripts/ozon_price_percentiles.py находит колонки по заголовкам,
 *   а не по фиксированным номерам, поэтому формат можно менять.
 */
(() => {
  const cfg = window.__OZON_PRICE_CONFIG || {};
  const companyId = String(cfg.companyId || '').trim();
  const organisationId = String(cfg.organisationId || '').trim();
  if (!/^\d+$/.test(companyId) || !/^\d+$/.test(organisationId)) {
    throw new Error(
      'Задайте window.__OZON_PRICE_CONFIG = {companyId, organisationId}. ' +
        'companyId — из config.json (ozon.company_id), organisationId — ' +
        'из сетевых запросов performance-api (x-adv-current-organisation).',
    );
  }

  const OZON = {
    companyId,
    organisationId,
    financeHeaders: {
      accept: 'application/json, text/plain, */*',
      'x-app-type': 'sc',
      'x-o3-app-name': 'seller-ui',
      'x-o3-company-id': companyId,
      'x-o3-language': 'ru',
      'x-o3-page-type': 'finances-other',
    },
    performanceHeaders: {
      accept: 'application/json, text/plain, */*',
      'content-type': 'application/json',
      'x-adv-current-organisation': organisationId,
      'x-o3-app-name': 'performance-sc',
      'x-o3-company-id': companyId,
      'x-o3-language': 'ru',
    },
  };

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  const firstLastDay = (month) => {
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

  window.__ozonPrice = {
    OZON,

    /**
     * Список справочных позаказных отчётов о реализации за период.
     * GET /api/site/self-gateway/finance/documents/realization/reference
     */
    async listRealizationReference(from, to) {
      const url =
        '/api/site/self-gateway/finance/documents/realization/reference?from=' +
        encodeURIComponent(from) +
        '&to=' +
        encodeURIComponent(to);
      const r = await fetch(url, {
        credentials: 'include',
        headers: OZON.financeHeaders,
      });
      if (!r.ok) throw new Error(`reference: HTTP ${r.status}`);
      return await r.json();
    },

    /**
     * Скачивает позаказные отчёты о реализации за перечисленные месяцы
     * (YYYY-MM). Отчёты запрашиваются через self-reports API: ask → status
     * → download. Результат: window.__oz[месяц] = Uint8Array,
     * window.__ozNames[месяц] = имя файла.
     */
    async downloadPerOrder(months, opts = {}) {
      const reportType =
        opts.reportType || 'RealizationReportByPostingBillingByExternalId';
      const pollIntervalMs = opts.pollIntervalMs || 700;
      const pollAttempts = opts.pollAttempts || 60;
      const results = [];
      window.__oz = window.__oz || {};
      window.__ozNames = window.__ozNames || {};

      // Собираем документы по годам
      const docsByMonth = {};
      const years = [...new Set(months.map((m) => m.slice(0, 4)))];
      for (const year of years) {
        const j = await this.listRealizationReference(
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

      const headers = {
        ...OZON.financeHeaders,
        'content-type': 'application/json',
      };

      for (const month of months) {
        const doc = docsByMonth[month];
        if (!doc) {
          results.push({ month, error: 'документ не найден в reference' });
          continue;
        }
        try {
          const fileName = doc.file_name;
          const query =
            'report_type=' +
            encodeURIComponent(reportType) +
            '&language=ru&filename=' +
            encodeURIComponent(fileName);

          // 1) заказ генерации (без клика по кнопке в UI)
          const ask = await fetch('/api/site/self-reports/api/reports/ask', {
            method: 'POST',
            credentials: 'include',
            headers,
            body: JSON.stringify({
              report_id: Number(doc.id),
              report_type: reportType,
              language: 'ru',
              filename: fileName,
            }),
          });
          if (!ask.ok) throw new Error(`ask: HTTP ${ask.status}`);

          // 2) ожидание Ready
          let status = '';
          for (let i = 0; i < pollAttempts; i++) {
            await sleep(pollIntervalMs);
            const sr = await fetch(
              `/api/site/self-reports/api/reports/${doc.id}/status?${query}`,
              { credentials: 'include', headers: OZON.financeHeaders },
            );
            const sj = await sr.json();
            status = sj.status;
            if (status === 'Ready' || status === 'Failed') break;
          }
          if (status !== 'Ready') {
            results.push({ month, status, error: 'отчёт не готов' });
            continue;
          }

          // 3) скачивание (важно: Ozon ждёт и filename, и file_name)
          const dr = await fetch(
            `/api/site/self-reports/api/reports/${doc.id}/download?${query}&file_name=` +
              encodeURIComponent(fileName),
            { credentials: 'include', headers: OZON.financeHeaders },
          );
          if (!dr.ok) throw new Error(`download: HTTP ${dr.status}`);
          const buf = await dr.arrayBuffer();
          window.__oz[month] = new Uint8Array(buf);
          window.__ozNames[month] = fileName;
          results.push({
            month,
            status: dr.status,
            size: buf.byteLength,
            fileName,
          });
        } catch (e) {
          results.push({ month, error: String(e) });
        }
      }
      return results;
    },

    /**
     * Аналитика продвижения Ozon: расходы инструмента «Оплата за клик»
     * по SKU за каждый месяц (GROUP_BY_SKU, PROMOTION_TYPE_COST_PER_CLICK).
     * Результат: window.__promo[месяц] = { month, rows, total }.
     *
     * В rows: sku, name, expenses, clicks, views, orders, sales
     * (sales — «Продажи в продвижении, ₽»), drr — в процентах.
     */
    async fetchPpc(months, opts = {}) {
      const pageSize = opts.pageSize || 100;
      const reportType = 'PROMOTION_TYPE_COST_PER_CLICK';
      window.__promo = window.__promo || {};
      const results = [];

      for (const month of months) {
        const { first, last } = firstLastDay(month);
        const all = [];
        try {
          let page = 1;
          let total = 0;
          while (page <= 100) {
            const body = {
              filters: {
                promotionTypes: [reportType],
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
                headers: OZON.performanceHeaders,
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

          // агрегируем по SKU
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
            row.drr = row.sales > 0 ? (row.expenses / row.sales) * 100 : null;
          }
          window.__promo[month] = {
            month,
            rows,
            total,
          };
          results.push({
            month,
            rows: rows.length,
            total,
            expenses: Math.round(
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
     * Складывает все скачанные байты в <pre id="ozdump"> с маркерами
     * @@@FILE:имя@@@ для scripts/ozon_decode_batch.py.
     */
    dumpBytes(months) {
      let combined = '';
      for (const month of months) {
        const arr = window.__oz && window.__oz[month];
        if (!arr) continue;
        const lastDay = firstLastDay(month).last.replace(/-/g, '');
        const name =
          (window.__ozNames && window.__ozNames[month]) ||
          `Позаказный отчет о реализации_${lastDay}.xlsx`;
        combined += `@@@FILE:${name}@@@\n${bytesToBase64(arr)}\n`;
      }
      putPre('ozdump', combined);
      return { months: months.length, base64Length: combined.length };
    },

    /**
     * Складывает window.__promo в JSON и base64 в <pre id="promodump">.
     * Для scripts/ozon_decode_capture.py --id promodump.
     */
    dumpPromoJson() {
      const payload = {
        source:
          'Ozon Seller → Продвижение → Аналитика продвижения (adv-performance-adrev/adrev/v1/stats)',
        promotion_type: 'PROMOTION_TYPE_COST_PER_CLICK',
        promotion_name: 'Оплата за клик',
        exported_at: new Date().toISOString(),
        months: window.__promo || {},
      };
      const bytes = new TextEncoder().encode(JSON.stringify(payload));
      putPre('promodump', bytesToBase64(bytes));
      return {
        months: Object.keys(payload.months).length,
        jsonLength: bytes.length,
      };
    },
  };

  return 'window.__ozonPrice готов';
})();
