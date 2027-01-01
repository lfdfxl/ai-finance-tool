/* ===========================================================================
   指数位置（大盘模块的二级视图） —— 视图层
   作者: WorkBuddy   创建/更新时间: 2026-12-29
   职责: 拉取 /api/v1/market/index-position，渲染估值卡片、多窗口分位表与
         带 P80 / 中位 / P20 参考线的 PE 历史图。

   约定:
     - 展示值全部是后端格式化好的字符串，这里不做算术；
     - 分位是百分数字符串（不带 %），表格里统一补 %；
     - PB 与股息率只有当日快照、没有历史分位，页面按后端 warnings 原样提示，
       不假装数据齐全。
   =========================================================================== */

import { buildSectorMetricOption, SECTOR_COLOR } from "./charts.js";

const API = "/api/v1";

/**
 * 一个回看窗口的位置。
 *
 * @typedef {object} PositionWindow
 * @property {string} label 窗口名
 * @property {number|null} years 窗口年数；全历史为 null
 * @property {string|null} percentile 当前 PE 分位（百分数，不带 %）
 * @property {string|null} zscore 标准差倍数
 * @property {string|null} high 高估线（P80）
 * @property {string|null} low 低估线（P20）
 * @property {number} sampleSize 有效样本数
 */

/**
 * PE 序列上的一个点。
 *
 * @typedef {object} PositionPoint
 * @property {string} date 交易日
 * @property {number|null} pe 滚动市盈率
 * @property {number|null} pb 市净率
 * @property {number|null} dividendYield 股息率
 */

/**
 * 指数位置接口返回体。
 *
 * @typedef {object} IndexPosition
 * @property {string} code 指数代码
 * @property {string} name 指数名称
 * @property {string|null} pe 当前滚动市盈率
 * @property {string|null} pb 当前市净率
 * @property {string|null} dividendYield 当前股息率
 * @property {string|null} yield10y 10 年期国债收益率
 * @property {string|null} erp 股债利差
 * @property {{high: string|null, avg: string|null, low: string|null}} bands 全历史估值带
 * @property {PositionWindow[]} windows 多窗口分位
 * @property {PositionPoint[]} points PE 序列
 * @property {{
 *   asOf: string, tradeDate: string|null, startDate: string|null,
 *   rangeStart: string|null, rangeEnd: string|null,
 *   pbDate: string|null, treasuryDate: string|null, peSource: string,
 *   snapshotSource: string, treasurySource: string, bandMethod: string,
 *   sampleSize: number, fromCache: boolean, warnings: string[], disclaimer: string
 * }} meta 口径与来源
 */

/** 默认快捷区间（年）：首次打开按近 3 年查询。 */
export const DEFAULT_YEARS = 3;

/** 快捷年份选项。 */
export const QUICK_YEARS = Object.freeze([1, 2, 3, 5, 8, 10]);

/**
 * 模块状态。
 *
 * @type {{
 *   code: string,
 *   startDate: string,
 *   endDate: string,
 *   years: number|null,
 *   data: IndexPosition|null,
 *   chart: EChartsInstance|null,
 *   loading: boolean,
 *   initialized: boolean,
 *   seq: number
 * }}
 */
const state = {
  code: "000300",
  startDate: "",
  endDate: "",
  years: DEFAULT_YEARS,
  data: null,
  chart: null,
  loading: false,
  initialized: false,
  seq: 0
};

/**
 * 把 Date 格式化为 YYYY-MM-DD（本地时区，不用 toISOString 以免 UTC 偏移跨日）。
 *
 * @param {Date} d 日期
 * @returns {string} YYYY-MM-DD
 */
function formatLocalDate(d) {
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return d.getFullYear() + "-" + m + "-" + day;
}

/**
 * 今天的本地日期字符串。
 *
 * @returns {string} YYYY-MM-DD
 */
export function todayIso() {
  return formatLocalDate(new Date());
}

/**
 * 计算「基准日往前 N 年」的起始日期（基准日即 end）。
 *
 * 闰日 2/29 在目标年份只有 2/28 时回落到 2/28，不会溢到 3 月。
 *
 * @param {string} endIso 基准日（YYYY-MM-DD）；空则用今天
 * @param {number} years 往前推的年数
 * @returns {string} 起始日期 YYYY-MM-DD
 */
export function startIsoForYears(endIso, years) {
  const base = String(endIso || todayIso()).slice(0, 10);
  const parts = base.split("-").map(function (s) { return Number(s); });
  const y = parts[0];
  const m = parts[1];
  const d = parts[2];
  const targetYear = y - years;
  const maxDay = new Date(targetYear, m, 0).getDate();
  const dt = new Date(targetYear, m - 1, Math.min(d, maxDay));
  return formatLocalDate(dt);
}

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
 * 转义 HTML 特殊字符。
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
 * 空值占位符。
 *
 * @param {string|null|undefined} v 原始值
 * @param {string} [suffix] 后缀
 * @returns {string} 展示文本
 */
function text(v, suffix) {
  if (v === null || v === undefined || v === "") return "—";
  return esc(v) + (suffix || "");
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
 * 渲染估值卡片。
 *
 * @param {IndexPosition} data 接口数据
 * @returns {void}
 */
function renderCards(data) {
  /** @type {Array<{name: string, value: string, sub: string}>} */
  const cards = [
    { name: "滚动 PE", value: text(data.pe), sub: "交易日 " + text(data.meta.tradeDate) },
    { name: "PB", value: text(data.pb), sub: "快照 " + text(data.meta.pbDate) },
    { name: "股息率", value: text(data.dividendYield, "%"), sub: "快照 " + text(data.meta.pbDate) },
    { name: "10 年国债收益率", value: text(data.yield10y, "%"), sub: "交易日 " + text(data.meta.treasuryDate) },
    { name: "股债利差", value: text(data.erp, "%"), sub: "股息率 − 国债收益率" }
  ];
  el("positionCards").innerHTML = cards
    .map(function (card) {
      return (
        '<div class="market-card">' +
        '<span class="market-card-name">' + esc(card.name) + "</span>" +
        '<span class="market-card-price">' + card.value + "</span>" +
        '<span class="market-card-sub">' + esc(card.sub) + "</span>" +
        "</div>"
      );
    })
    .join("");
}

/**
 * 渲染多窗口分位表。
 *
 * @param {IndexPosition} data 接口数据
 * @returns {void}
 */
function renderWindows(data) {
  el("positionWindows").innerHTML = (data.windows || [])
    .map(function (w) {
      return (
        "<tr>" +
        "<td>" + esc(w.label) + "</td>" +
        '<td class="num">' + text(w.percentile, "%") + "</td>" +
        '<td class="num">' + text(w.zscore) + "</td>" +
        '<td class="num">' + text(w.high) + "</td>" +
        '<td class="num">' + text(w.low) + "</td>" +
        '<td class="num">' + esc(w.sampleSize) + "</td>" +
        "</tr>"
      );
    })
    .join("");
}

/**
 * 渲染 PE 历史图（带全历史估值带三条参考线）。
 *
 * @param {IndexPosition} data 接口数据
 * @returns {void}
 */
function renderChart(data) {
  const empty = el("positionEmpty");
  const points = data.points || [];
  if (!points.length) {
    empty.hidden = false;
    empty.textContent = "PE 序列暂不可用。";
    if (state.chart) state.chart.clear();
    return;
  }
  empty.hidden = true;
  if (!state.chart) {
    state.chart = echarts.init(el("positionChart"), null, { renderer: "canvas" });
  }
  /** @param {string|null} v 字符串数值 */
  const num = function (v) {
    return v === null || v === undefined || v === "" ? null : Number(v);
  };
  const option = buildSectorMetricOption(
    /** @type {Array<Record<string, any>>} */ (points),
    "pe",
    {
      high: num(data.bands.high),
      avg: num(data.bands.avg),
      low: num(data.bands.low),
      sampleSize: data.meta.sampleSize
    },
    { name: "滚动 PE", color: SECTOR_COLOR.index, digits: 2 }
  );
  state.chart.setOption(option, { notMerge: true });
}

/**
 * 渲染口径、告警与免责说明。
 *
 * @param {IndexPosition} data 接口数据
 * @returns {void}
 */
function renderMeta(data) {
  const meta = data.meta;
  const ranged = Boolean(meta.rangeStart || meta.rangeEnd);
  el("positionAsOf").textContent =
    data.name + " · 取数 " + meta.asOf +
    (ranged
      ? " · 展示区间 " + text(meta.rangeStart) + " ~ " + text(meta.rangeEnd)
      : " · 展示至最新交易日 " + text(meta.tradeDate)) +
    "（PE 全历史自 " + text(meta.startDate) + " 起） · " + meta.bandMethod +
    (meta.fromCache ? " · 本地缓存" : "");

  el("positionRangeHint").textContent = ranged
    ? "区间 " + text(meta.rangeStart) + " ~ " + text(meta.rangeEnd) +
      "（分位以区间末交易日 " + text(meta.tradeDate) + " 为锚点）"
    : "按最新交易日（未设区间）";

  const warn = el("positionWarning");
  const messages = meta.warnings || [];
  warn.hidden = messages.length === 0;
  warn.textContent = messages.join("；");

  el("positionDisclaimer").textContent =
    "PE 来源 " + meta.peSource + " · PB / 股息率来源 " + meta.snapshotSource +
    " · 国债来源 " + meta.treasurySource + "。" + meta.disclaimer;
}

/**
 * 拉取并渲染当前指数。
 *
 * @param {boolean} [force] 是否忽略已有数据强制刷新
 * @returns {void}
 */
function load(force) {
  if (state.loading && !force) return;
  state.loading = true;
  const seq = ++state.seq;
  let path = "/market/index-position?code=" + encodeURIComponent(state.code);
  if (state.startDate) path += "&start=" + encodeURIComponent(state.startDate);
  if (state.endDate) path += "&end=" + encodeURIComponent(state.endDate);
  getJson(path)
    .then(function (/** @type {IndexPosition} */ data) {
      if (seq !== state.seq) return;
      state.loading = false;
      state.data = data;
      el("positionEmpty").hidden = true;
      renderCards(data);
      renderWindows(data);
      renderChart(data);
      renderMeta(data);
    })
    .catch(function (err) {
      if (seq !== state.seq) return;
      state.loading = false;
      const empty = el("positionEmpty");
      empty.hidden = false;
      empty.textContent = "指数位置数据获取失败：" + (err && err.message ? err.message : "未知错误");
      if (state.chart) state.chart.clear();
    });
}

/**
 * 把 state 里的起止与选中年份同步到输入框与快捷按钮高亮。
 *
 * @returns {void}
 */
function syncRangeInputs() {
  /** @type {HTMLInputElement} */ (el("positionStart")).value = state.startDate;
  /** @type {HTMLInputElement} */ (el("positionEnd")).value = state.endDate;
  Array.from(el("positionYears").querySelectorAll("[data-position-years]")).forEach(function (node) {
    const years = Number(node.getAttribute("data-position-years"));
    node.classList.toggle("is-active", state.years !== null && years === state.years);
  });
}

/**
 * 应用快捷年份：以当前基准日（默认今天）往前推 years 年，刷新输入框并按新区间查询。
 *
 * @param {number} years 年数（1/2/3/5/8/10）
 * @returns {void}
 */
function applyPresetYears(years) {
  if (QUICK_YEARS.indexOf(years) < 0) return;
  const end = state.endDate || todayIso();
  state.endDate = end;
  state.startDate = startIsoForYears(end, years);
  state.years = years;
  syncRangeInputs();
  load(true);
}

/**
 * 初始化指数位置视图（幂等）。
 *
 * @returns {void}
 */
export function initPositionView() {
  if (state.initialized) return;
  state.initialized = true;

  // 默认近 3 年：只填日期与状态，首次请求由 showPositionView 统一发起
  const end = todayIso();
  state.endDate = end;
  state.startDate = startIsoForYears(end, DEFAULT_YEARS);
  state.years = DEFAULT_YEARS;
  syncRangeInputs();

  el("positionCodes").addEventListener("click", function (event) {
    const target = /** @type {HTMLElement|null} */ (event.target);
    const btn = target && target.closest ? target.closest("[data-position-code]") : null;
    if (!btn) return;
    const code = btn.getAttribute("data-position-code") || "";
    if (!code || code === state.code) return;
    state.code = code;
    Array.from(el("positionCodes").querySelectorAll("[data-position-code]")).forEach(function (node) {
      node.classList.toggle("is-active", node === btn);
    });
    load(true);
  });

  el("positionRefresh").addEventListener("click", function () {
    load(true);
  });

  el("positionYears").addEventListener("click", function (event) {
    const target = /** @type {HTMLElement|null} */ (event.target);
    const btn = target && target.closest ? target.closest("[data-position-years]") : null;
    if (!btn) return;
    const years = Number(btn.getAttribute("data-position-years"));
    applyPresetYears(years);
  });

  el("positionRangeApply").addEventListener("click", function () {
    const startInput = /** @type {HTMLInputElement} */ (el("positionStart"));
    const endInput = /** @type {HTMLInputElement} */ (el("positionEnd"));
    const start = (startInput.value || "").trim();
    const end = (endInput.value || "").trim();
    if (start && end && start > end) {
      el("positionRangeHint").textContent = "起始日期不能晚于结束日期";
      return;
    }
    state.startDate = start;
    state.endDate = end;
    // 手填日期后不再是任何快捷年份，取消按钮高亮
    state.years = null;
    syncRangeInputs();
    load(true);
  });

  el("positionRangeReset").addEventListener("click", function () {
    // 重置回默认近 3 年（基准日取今天，避免沿用旧的自定义结束日）
    state.endDate = todayIso();
    applyPresetYears(DEFAULT_YEARS);
  });

  window.addEventListener("resize", function () {
    if (el("viewMarket").hidden || el("marketPanePosition").hidden) return;
    if (state.chart) state.chart.resize();
  });
}

/**
 * 切到指数位置视图时调用：首次拉数据，之后只校尺寸。
 *
 * @returns {void}
 */
export function showPositionView() {
  if (!state.data) {
    load(false);
    return;
  }
  if (state.chart) state.chart.resize();
}
