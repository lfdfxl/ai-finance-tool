/* ===========================================================================
   大盘数据 —— 视图层
   作者: WorkBuddy   创建/更新时间: 2026-12-24
   职责: 拉取 /api/v1/market/overview 与 /api/v1/market/kline，渲染指数卡片、
         分时图、日/周/月历史图与量能图，处理周期切换与数据源告警。

   约定:
     - 卡片展示值全部是后端格式化好的字符串，这里不做任何数值运算；
     - 指数主图支持「分时 / 日K / 周K / 月K」自由切换，历史图可选 K 线或收盘线；
     - 后端三家数据源轮询 + 失败自动切换，降级/陈旧缓存提示在 meta.warnings 明示；
     - 历史图按 code+period+(时间段或根数) 在前端短缓存，切回来不必重新回源。
   =========================================================================== */

import { buildIntradayOption, buildKlineOption, buildTurnoverOption } from "./charts.js";
import { initMarketTabs, initSectorView, showSectorView } from "./sector.js";
import { initPositionView, showPositionView } from "./position.js";

/**
 * @typedef {import("./types.js").MarketPayload} MarketPayload
 * @typedef {import("./types.js").MarketTurnover} MarketTurnover
 * @typedef {import("./types.js").MarketKline} MarketKline
 */

const API = "/api/v1";
const PERIODS = ["intraday", "day", "week", "month"];
const PERIOD_LABEL = { intraday: "当日分时", day: "日 K", week: "周 K", month: "月 K" };

/**
 * 模块状态。
 *
 * @type {{
 *   selected: string,
 *   days: number,
 *   startDate: string,
 *   endDate: string,
 *   rangePreset: string,
 *   period: string,
 *   klineStyle: string,
 *   klineCache: Record<string, MarketKline>,
 *   klineLoading: boolean,
 *   kline: MarketKline|null,
 *   payload: MarketPayload|null,
 *   loading: boolean,
 *   initialized: boolean,
 *   charts: { intraday: EChartsInstance|null, daily: EChartsInstance|null },
 *   turnoverYears: number,
 *   overlayCode: string,
 *   overlayLabel: string,
 *   turnover: MarketTurnover|null,
 *   turnoverChart: EChartsInstance|null,
 *   turnoverLoading: boolean
 * }}
 */
const state = {
  selected: "SH000001",
  days: 60,
  startDate: "",
  endDate: "",
  rangePreset: "1y",
  period: "intraday",
  klineStyle: "candle",
  klineCache: {},
  klineLoading: false,
  kline: null,
  payload: null,
  loading: false,
  initialized: false,
  charts: { intraday: null, daily: null },
  turnoverYears: 3,
  overlayCode: "",
  overlayLabel: "",
  turnover: null,
  turnoverChart: null,
  turnoverLoading: false
};

/**
 * 按 id 取元素，取不到直接抛（fail fast，避免静默失效）。
 *
 * @param {string} id 元素 id
 * @returns {HTMLElement} 对应元素
 */
function el(id) {
  const node = document.getElementById(id);
  if (!node) throw new Error("页面缺少必需的 DOM 元素：#" + id);
  return node;
}

/**
 * 转义 HTML 特殊字符（卡片用 innerHTML 拼接）。
 *
 * @param {unknown} v 原始值
 * @returns {string} 转义后的文本
 */
function esc(v) {
  return String(v)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/**
 * 请求 JSON 并解出 data 段。
 *
 * @param {string} path 接口路径（不含 /api/v1）
 * @returns {Promise<any>} data 段
 */
function getJson(path) {
  return fetch(API + path, { headers: { Accept: "application/json" } })
    .then(function (res) {
      return res.json().catch(function () {
        return null;
      });
    })
    .then(function (body) {
      if (!body) throw new Error("服务返回了无法解析的内容");
      if (body.code !== "OK") throw new Error(body.message || "请求失败");
      return body.data;
    });
}

/**
 * 立即把某张卡片标为选中。
 *
 * 切换指数要回源取日线，首次可能等几秒；如果高亮等接口回来才变，
 * 用户会以为"点了没反应"。这里先乐观更新，数据回来后按 selected 再校正一次。
 *
 * @param {string} code 指数代码
 * @returns {void}
 */
function markActive(code) {
  Array.from(el("marketGrid").querySelectorAll("[data-market-code]")).forEach(function (node) {
    node.classList.toggle("is-active", node.getAttribute("data-market-code") === code);
  });
}

/**
 * 切换加载态。
 *
 * @param {boolean} busy 是否加载中
 * @returns {void}
 */
function setBusy(busy) {
  state.loading = busy;
  const btn = /** @type {HTMLButtonElement} */ (el("marketRefresh"));
  btn.disabled = busy;
  btn.textContent = busy ? "加载中…" : "刷新";
  if (busy) el("marketAsOf").textContent = "正在获取…";
}

/**
 * 显示一条告警（取数失败或数据降级）。
 *
 * @param {string} text 提示文本
 * @returns {void}
 */
function showWarning(text) {
  const node = el("marketWarning");
  if (!text) {
    node.hidden = true;
    node.textContent = "";
    return;
  }
  node.hidden = false;
  node.textContent = text;
}

/**
 * 渲染指数卡片。
 *
 * @param {MarketPayload} payload 接口数据
 * @returns {void}
 */
function renderCards(payload) {
  const grid = el("marketGrid");
  grid.innerHTML = payload.indexes
    .map(function (item) {
      const active = item.code === payload.selected ? " is-active" : "";
      const dir = item.direction === "up" ? "is-up" : item.direction === "down" ? "is-down" : "";
      return (
        '<button type="button" class="market-card' + active + '" data-market-code="' + esc(item.code) + '">' +
        '<span class="market-card-name">' + esc(item.name) + "</span>" +
        '<span class="market-card-price ' + dir + '">' + esc(item.price) + "</span>" +
        '<span class="market-card-delta ' + dir + '">' + esc(item.change) + "　" + esc(item.changePct) + "%</span>" +
        '<span class="market-card-sub">成交 ' + esc(item.amount) + " 亿 · 振幅 " + esc(item.amplitude) + "%</span>" +
        "</button>"
      );
    })
    .join("");
}

/**
 * 渲染汇总行与元信息。
 *
 * @param {MarketPayload} payload 接口数据
 * @returns {void}
 */
function renderMeta(payload) {
  const s = payload.summary;
  el("marketSummary").textContent =
    "上涨 " + s.upCount + " · 下跌 " + s.downCount + " · 平盘 " + s.flatCount +
    " · 成交额合计 " + s.totalAmount + " 亿";

  el("marketAsOf").textContent =
    "取数 " + payload.meta.asOf + " · 交易日 " + (payload.meta.tradeDate || "—") +
    " · 来源 " + payload.meta.source;

  const selected = payload.indexes.filter(function (i) {
    return i.code === payload.selected;
  })[0];
  el("marketSelected").textContent = selected ? selected.name : payload.selected;

  el("marketIntradayCaption").textContent =
    "当日分时" + (payload.intraday.date ? "（" + payload.intraday.date + "）" : "") +
    " · 来源 " + payload.meta.source;
  el("marketDisclaimer").textContent = payload.meta.disclaimer;
}

/** 本地今天，YYYY-MM-DD（不用 UTC，避免东八区清晨跨日）。 */
function todayISO() {
  const d = new Date();
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return d.getFullYear() + "-" + mm + "-" + dd;
}

/**
 * 由快捷选项计算起止日期；`all` 取东财可覆盖的最早年份。
 *
 * @param {string} preset 快捷标识
 * @returns {{start: string, end: string}} 起止日期
 */
function rangeForPreset(preset) {
  const end = todayISO();
  if (preset === "all") return { start: "2005-01-01", end: end };
  const days = { "1m": 30, "3m": 90, "6m": 180, "1y": 365, "3y": 1095, "5y": 1825 }[preset] || 365;
  const d = new Date();
  d.setDate(d.getDate() - days);
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return { start: d.getFullYear() + "-" + mm + "-" + dd, end: end };
}

/** 当前是否处于自定义时间段模式（否则按最近 N 根）。 */
function isRangeMode() {
  return Boolean(state.startDate || state.endDate);
}

/** 同步日期输入框的值/上界与快捷按钮高亮。 */
function syncRangeUI() {
  const startInput = /** @type {HTMLInputElement} */ (el("marketStartDate"));
  const endInput = /** @type {HTMLInputElement} */ (el("marketEndDate"));
  startInput.min = "2005-01-01";
  startInput.max = state.endDate || todayISO();
  endInput.min = state.startDate || "2005-01-01";
  endInput.max = todayISO();
  startInput.value = state.startDate;
  endInput.value = state.endDate;
  Array.from(el("marketRanges").querySelectorAll("[data-kline-range]")).forEach(function (node) {
    node.classList.toggle("is-active", node.getAttribute("data-kline-range") === state.rangePreset);
  });
  Array.from(el("marketDays").querySelectorAll("[data-market-days]")).forEach(function (node) {
    node.classList.toggle("is-active", !isRangeMode() && node.getAttribute("data-market-days") === String(state.days));
  });
}

/** 按当前周期显示/隐藏周期工具条，并高亮周期按钮。 */
function applyPeriodUI() {
  const intraday = state.period === "intraday";
  Array.from(el("marketPeriods").querySelectorAll("[data-market-period]")).forEach(function (node) {
    node.classList.toggle("is-active", node.getAttribute("data-market-period") === state.period);
  });
  el("marketIntradayCaption").hidden = !intraday;
  el("marketDailyCaption").hidden = intraday;
  el("marketKlineStyle").hidden = intraday;
  el("marketDays").hidden = intraday;
  el("marketRangeBar").hidden = intraday;
  el("marketIntraday").hidden = !intraday;
  el("marketDaily").hidden = intraday;
  syncRangeUI();
}

/** 根数模式下请求的最近 K 线根数（日/周/月共用，不再写死周/月 60 根）。 */
function klineLimit() {
  return state.days;
}

/** 缓存键：时间段模式按起止日期，根数模式按根数。 */
function klineKey() {
  const span = isRangeMode() ? (state.startDate || "") + "~" + (state.endDate || "") : "limit" + klineLimit();
  return state.selected + "|" + state.period + "|" + span;
}

/**
 * 渲染分时图。
 *
 * @param {MarketPayload} payload 接口数据
 * @returns {void}
 */
function renderIntraday(payload) {
  // 不要在这里改写 state.period：概览请求可能晚于用户切换日/周/月返回，
  // 强行置回 intraday 会让后续自定义时间段请求带上非法周期。
  applyPeriodUI();
  if (!state.charts.intraday) {
    state.charts.intraday = echarts.init(el("marketIntraday"), null, { renderer: "canvas" });
  }
  state.charts.intraday.setOption(buildIntradayOption(payload.intraday), { notMerge: true });
  state.charts.intraday.resize();
}

/**
 * 渲染历史 K 线 / 收盘线图。
 *
 * @param {MarketKline} data 历史接口数据
 * @returns {void}
 */
function renderKline(data) {
  state.kline = data;
  el("marketDailyEmpty").hidden = true;
  el("marketDaily").hidden = false;
  el("marketIntraday").hidden = true;

  if (!state.charts.daily) {
    state.charts.daily = echarts.init(el("marketDaily"), null, { renderer: "canvas" });
  }
  state.charts.daily.setOption(
    buildKlineOption(data.bars, { period: data.period, style: state.klineStyle }),
    { notMerge: true }
  );
  // 容器刚从 hidden 恢复时宽高可能还是 0，必须显式 resize 一次
  state.charts.daily.resize();

  const label = PERIOD_LABEL[data.period] || "历史走势";
  const span = (data.start || data.end)
    ? ((data.rangeFrom || "—") + " ~ " + (data.rangeTo || "—"))
    : "近 " + data.bars.length + " 根";
  el("marketDailyCaption").textContent =
    label + " · " + span + " · " + data.bars.length + " 根 · 来源 " + data.meta.source;
  const warnings = data.meta && data.meta.warnings ? data.meta.warnings : [];
  if (warnings.length) {
    el("marketDailyEmpty").hidden = false;
    el("marketDailyEmpty").textContent = warnings.join("；");
  }
}

let klineSeq = 0;

/**
 * 拉取并渲染选中指数的历史 K 线（带前端短缓存）。
 *
 * @param {boolean} [force] 强制回源
 * @returns {void}
 */
function loadKline(force) {
  const key = klineKey();
  const cached = state.klineCache[key];
  if (!force && cached) {
    klineSeq += 1; // 取消仍在途的旧请求，避免其回包覆盖当前缓存
    state.klineLoading = false;
    renderKline(cached);
    return;
  }

  const reqSeq = ++klineSeq;
  state.klineLoading = true;
  el("marketDailyEmpty").hidden = true;
  let url =
    "/market/kline?code=" + encodeURIComponent(state.selected) +
    "&period=" + encodeURIComponent(state.period);
  if (isRangeMode()) {
    if (state.startDate) url += "&start=" + encodeURIComponent(state.startDate);
    if (state.endDate) url += "&end=" + encodeURIComponent(state.endDate);
  } else {
    url += "&limit=" + klineLimit();
  }

  getJson(url)
    .then(function (/** @type {MarketKline} */ data) {
      if (reqSeq !== klineSeq) return;
      state.klineCache[key] = data;
      renderKline(data);
    })
    .catch(function (err) {
      if (reqSeq !== klineSeq) return;
      const msg = err && err.message ? err.message : String(err);
      el("marketDailyEmpty").hidden = false;
      el("marketDailyEmpty").textContent = "历史数据获取失败：" + msg;
      el("marketDaily").hidden = true;
    })
    .then(function () {
      if (reqSeq === klineSeq) state.klineLoading = false;
    });
}

/** 清空上一张 K 线并按当前指数/周期/时间段强制回源，避免切换瞬间显示旧指数图。 */
function reloadKline() {
  el("marketDaily").hidden = true;
  el("marketDailyCaption").textContent = "正在加载…";
  loadKline(true);
}

/** 概览请求序号：快速切换指数时只允许最新一次响应落地。 */
let overviewSeq = 0;

/**
 * 拉取概览 + 渲染指数卡片与分时。
 *
 * 历史图（日/周/月 K）由切换指数、周期与刷新的事件处理器直接驱动，
 * 不再经由概览回调间接触发，避免概览晚返回时拉到已过期的指数或吞掉切换请求。
 *
 * @returns {void}
 */
function load() {
  const reqSeq = ++overviewSeq;
  const code = state.selected;
  setBusy(true);
  showWarning("");

  const url =
    "/market/overview?code=" + encodeURIComponent(code) + "&days=" + state.days;

  getJson(url)
    .then(function (/** @type {MarketPayload} */ payload) {
      if (reqSeq !== overviewSeq || payload.selected !== state.selected) return;
      state.payload = payload;
      renderCards(payload);
      renderMeta(payload);
      if (state.period === "intraday") {
        renderIntraday(payload);
      } else {
        applyPeriodUI();
      }
      const warnings = payload.meta.warnings || [];
      showWarning(warnings.join("；"));
    })
    .catch(function (err) {
      if (reqSeq !== overviewSeq) return;
      const msg = err && err.message ? err.message : String(err);
      showWarning("大盘数据获取失败：" + msg);
      el("marketAsOf").textContent = "取数失败，请稍后重试";
    })
    .then(function () {
      if (reqSeq === overviewSeq) setBusy(false);
    });
}

/** 搜索得到的「代码 → 名称」缓存，用来给叠加标签补名称。 */
const stockNames = new Map();

/**
 * 拉取并渲染沪深两市量能。
 *
 * 首次会按年补历史（最多 6 个请求），之后走本地缓存，通常几百毫秒。
 *
 * @returns {void}
 */
function loadTurnover() {
  if (state.turnoverLoading) return;
  state.turnoverLoading = true;
  el("turnoverEmpty").hidden = true;

  let qs = "?years=" + state.turnoverYears;
  if (state.overlayCode) qs += "&overlay=" + encodeURIComponent(state.overlayCode);

  fetch(API + "/market/turnover" + qs, { headers: { Accept: "application/json" } })
    .then(function (res) {
      return res.json().catch(function () {
        return null;
      });
    })
    .then(function (body) {
      if (!body) throw new Error("服务返回了无法解析的内容");
      if (body.code !== "OK") throw new Error(body.message || "请求失败");
      renderTurnover(/** @type {MarketTurnover} */ (body.data));
    })
    .catch(function (err) {
      el("turnoverEmpty").hidden = false;
      el("turnoverEmpty").textContent =
        "量能数据获取失败：" + (err && err.message ? err.message : String(err));
    })
    .then(function () {
      state.turnoverLoading = false;
    });
}

/**
 * 渲染量能图与相关提示。
 *
 * @param {MarketTurnover} data 接口数据
 * @returns {void}
 */
function renderTurnover(data) {
  state.turnover = data;
  if (!state.turnoverChart) {
    state.turnoverChart = echarts.init(el("marketTurnover"), null, { renderer: "canvas" });
  }
  // 叠加标签不能为空：charts 侧用「标签非空」判断要不要画第三条线，
  // 只输代码不输名称时这里要回退到代码本身。
  const overlayLabel = state.overlayCode
    ? state.overlayLabel || stockNames.get(state.overlayCode) || state.overlayCode
    : "";
  state.turnoverChart.setOption(buildTurnoverOption(data.points, overlayLabel), {
    notMerge: true
  });
  state.turnoverChart.resize();

  const warnings = data.meta && data.meta.warnings ? data.meta.warnings : [];
  if (warnings.length) {
    el("turnoverEmpty").hidden = false;
    el("turnoverEmpty").textContent = warnings.join("；");
  } else {
    el("turnoverEmpty").hidden = true;
  }
  el("turnoverOverlayClear").hidden = !state.overlayCode;
  el("turnoverOverlayLabel").textContent = state.overlayCode ? overlayLabel : "";
}

/**
 * 只给了代码时异步反查名称，查到了再重绘一次（不阻塞主流程）。
 *
 * @param {string} code 6 位代码
 * @returns {void}
 */
function fetchStockName(code) {
  if (stockNames.has(code)) {
    state.overlayLabel = stockNames.get(code) || "";
    return;
  }
  fetch(API + "/stocks/search?q=" + encodeURIComponent(code) + "&market=A_SHARE&limit=1", {
    headers: { Accept: "application/json" }
  })
    .then(function (res) {
      return res.json();
    })
    .then(function (body) {
      if (!body || body.code !== "OK") return;
      const items = (body.data && body.data.items) || [];
      if (!items.length) return;
      stockNames.set(items[0].code, items[0].name);
      if (state.overlayCode === code && !state.overlayLabel) {
        state.overlayLabel = items[0].name;
        if (state.turnover) renderTurnover(state.turnover);
      }
    })
    .catch(function () {
      // 反查失败就继续用代码显示
    });
}

/** 搜索防抖句柄。 */
let searchTimer = 0;

/**
 * 输入时异步补全候选（只查 A 股，叠加只支持 6 位代码）。
 *
 * @param {string} keyword 关键字
 * @returns {void}
 */
function scheduleSearch(keyword) {
  window.clearTimeout(searchTimer);
  const list = /** @type {HTMLDataListElement} */ (el("turnoverStockList"));
  if (!keyword || keyword.length < 2) {
    list.innerHTML = "";
    return;
  }
  searchTimer = window.setTimeout(function () {
    fetch(
      API + "/stocks/search?q=" + encodeURIComponent(keyword) + "&market=A_SHARE&limit=8",
      { headers: { Accept: "application/json" } }
    )
      .then(function (res) {
        return res.json();
      })
      .then(function (body) {
        if (!body || body.code !== "OK") return;
        const items = (body.data && body.data.items) || [];
        items.forEach(function (/** @type {any} */ item) {
          stockNames.set(item.code, item.name);
        });
        list.innerHTML = items
          .map(function (/** @type {any} */ item) {
            return '<option value="' + esc(item.code) + " " + esc(item.name) + '"></option>';
          })
          .join("");
      })
      .catch(function () {
        // 补全失败不影响主流程，用户仍可手输代码
      });
  }, 300);
}

/**
 * 应用叠加：从输入里取第一个 6 位数字作为代码。
 *
 * @returns {void}
 */
function applyOverlay() {
  const input = /** @type {HTMLInputElement} */ (el("turnoverOverlayInput"));
  const raw = (input.value || "").trim();
  const match = raw.match(/\d{6}/);
  if (!match) {
    el("turnoverOverlayLabel").textContent = "请输入 6 位 A 股代码";
    return;
  }
  state.overlayCode = match[0];
  state.overlayLabel = raw.replace(match[0], "").trim();
  if (!state.overlayLabel) fetchStockName(state.overlayCode);
  loadTurnover();
}

/** 清除叠加并重绘。 */
function clearOverlay() {
  state.overlayCode = "";
  state.overlayLabel = "";
  const input = /** @type {HTMLInputElement} */ (el("turnoverOverlayInput"));
  input.value = "";
  el("turnoverOverlayClear").hidden = true;
  loadTurnover();
}

/** 初始化大盘视图（幂等）。 */
export function initMarketView() {
  if (state.initialized) return;
  state.initialized = true;
  const initial = rangeForPreset(state.rangePreset);
  state.startDate = initial.start;
  state.endDate = initial.end;
  applyPeriodUI();

  el("marketRefresh").addEventListener("click", function () {
    state.klineCache = {};
    load();
    if (state.period !== "intraday") reloadKline();
  });

  el("marketPeriods").addEventListener("click", function (event) {
    const target = /** @type {HTMLElement|null} */ (event.target);
    const btn = target && target.closest ? target.closest("[data-market-period]") : null;
    if (!btn) return;
    const period = btn.getAttribute("data-market-period") || "";
    if (!PERIODS.includes(period) || period === state.period) return;
    state.period = period;
    applyPeriodUI();
    if (period === "intraday") {
      if (state.payload && state.payload.selected === state.selected) {
        renderIntraday(state.payload);
      } else {
        load();
      }
    } else {
      loadKline();
    }
  });

  el("marketKlineStyle").addEventListener("click", function (event) {
    const target = /** @type {HTMLElement|null} */ (event.target);
    const btn = target && target.closest ? target.closest("[data-kline-style]") : null;
    if (!btn) return;
    const style = btn.getAttribute("data-kline-style") || "";
    if (style !== "candle" && style !== "close") return;
    state.klineStyle = style;
    Array.from(el("marketKlineStyle").querySelectorAll("[data-kline-style]")).forEach(function (node) {
      node.classList.toggle("is-active", node === btn);
    });
    if (state.kline) renderKline(state.kline);
  });

  el("marketDays").addEventListener("click", function (event) {
    const target = /** @type {HTMLElement|null} */ (event.target);
    const btn = target && target.closest ? target.closest("[data-market-days]") : null;
    if (!btn) return;
    const days = Number(btn.getAttribute("data-market-days"));
    if (!days) return;
    state.days = days;
    // 点根数快捷即退出自定义时间段，日/周/月三周期都按同一根数取最近 K 线
    state.startDate = "";
    state.endDate = "";
    state.rangePreset = "";
    syncRangeUI();
    state.klineCache = {};
    loadKline(true);
  });

  el("marketRanges").addEventListener("click", function (event) {
    const target = /** @type {HTMLElement|null} */ (event.target);
    const btn = target && target.closest ? target.closest("[data-kline-range]") : null;
    if (!btn) return;
    const preset = btn.getAttribute("data-kline-range") || "";
    const range = rangeForPreset(preset);
    state.rangePreset = preset;
    state.startDate = range.start;
    state.endDate = range.end;
    syncRangeUI();
    state.klineCache = {};
    loadKline(true);
  });

  el("marketRangeApply").addEventListener("click", function () {
    const startInput = /** @type {HTMLInputElement} */ (el("marketStartDate"));
    const endInput = /** @type {HTMLInputElement} */ (el("marketEndDate"));
    const start = (startInput.value || "").trim();
    const end = (endInput.value || "").trim();
    const isoDate = /^\d{4}-\d{2}-\d{2}$/;
    if (!start && !end) {
      el("marketDailyEmpty").hidden = false;
      el("marketDailyEmpty").textContent = "请至少填写起始日期或结束日期";
      return;
    }
    if ((start && !isoDate.test(start)) || (end && !isoDate.test(end))) {
      el("marketDailyEmpty").hidden = false;
      el("marketDailyEmpty").textContent = "日期格式须为 YYYY-MM-DD";
      return;
    }
    if (start && end && start > end) {
      el("marketDailyEmpty").hidden = false;
      el("marketDailyEmpty").textContent = "起始日期不能晚于结束日期";
      return;
    }
    state.startDate = start;
    state.endDate = end;
    state.rangePreset = "";
    syncRangeUI();
    state.klineCache = {};
    loadKline(true);
  });

  el("marketGrid").addEventListener("click", function (event) {
    const target = /** @type {HTMLElement|null} */ (event.target);
    const card = target && target.closest ? target.closest("[data-market-code]") : null;
    if (!card) return;
    const code = card.getAttribute("data-market-code") || "";
    if (!code || code === state.selected) return;
    state.selected = code;
    state.klineCache = {};
    markActive(code);
    load();
    if (state.period !== "intraday") reloadKline();
  });

  el("turnoverYears").addEventListener("click", function (event) {
    const target = /** @type {HTMLElement|null} */ (event.target);
    const btn = target && target.closest ? target.closest("[data-turnover-years]") : null;
    if (!btn) return;
    const years = Number(btn.getAttribute("data-turnover-years"));
    if (!years || years === state.turnoverYears) return;
    state.turnoverYears = years;
    Array.from(el("turnoverYears").querySelectorAll("[data-turnover-years]")).forEach(function (node) {
      node.classList.toggle("is-active", node === btn);
    });
    loadTurnover();
  });

  el("turnoverOverlayInput").addEventListener("input", function (event) {
    const input = /** @type {HTMLInputElement} */ (event.target);
    scheduleSearch((input.value || "").trim());
  });

  el("turnoverOverlayInput").addEventListener("keydown", function (event) {
    if (event.key === "Enter") {
      event.preventDefault();
      applyOverlay();
    }
  });

  el("turnoverOverlayBtn").addEventListener("click", applyOverlay);
  el("turnoverOverlayClear").addEventListener("click", clearOverlay);

  // 板块是大盘模块的二级视图，切换按钮与列表都在 market/sector.js 里维护
  initMarketTabs();
  initSectorView();
  initPositionView();

  window.addEventListener("resize", function () {
    if (el("viewMarket").hidden) return;
    if (state.charts.intraday) state.charts.intraday.resize();
    if (state.charts.daily) state.charts.daily.resize();
    if (state.turnoverChart) state.turnoverChart.resize();
  });
}

/** 切到大盘视图时调用：首次加载，之后只做尺寸校正。 */
export function showMarketView() {
  // 停在「板块」页签时不要顺手拉大盘数据，只把板块视图的图重新量一次
  if (!el("marketPaneSector").hidden) {
    showSectorView();
    return;
  }
  if (!el("marketPanePosition").hidden) {
    showPositionView();
    return;
  }
  if (!state.payload || state.payload.selected !== state.selected) {
    load();
  } else {
    if (state.charts.intraday) state.charts.intraday.resize();
    if (state.charts.daily) state.charts.daily.resize();
  }
  if (!state.turnover) {
    loadTurnover();
  } else if (state.turnoverChart) {
    state.turnoverChart.resize();
  }
}
