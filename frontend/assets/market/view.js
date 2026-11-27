/* ===========================================================================
   大盘数据 —— 视图层
   作者: WorkBuddy   创建/更新时间: 2026-11-27
   职责: 拉取 /api/v1/market/overview、渲染指数卡片与两张图，处理交互。
         图表 option 由 charts.js 的纯函数生成，本文件只管 DOM 与状态。

   约定:
     - 卡片展示值全部是后端格式化好的字符串，这里不做任何数值运算；
     - 后端 20 秒进程内缓存，手动「刷新」会重新请求，最多拿到 20 秒前的数据，
       页面上会显示取数时间，不假装实时；
     - 日线可能因上游不可用而降级为空，此时隐藏日线图并展示提示，
       当日快照与分时照常可用。
   =========================================================================== */

import { buildDailyOption, buildIntradayOption } from "./charts.js";

/**
 * @typedef {import("./types.js").MarketPayload} MarketPayload
 */

const API = "/api/v1";

/**
 * 模块状态。
 *
 * @type {{
 *   selected: string,
 *   days: number,
 *   payload: MarketPayload|null,
 *   loading: boolean,
 *   initialized: boolean,
 *   charts: { intraday: EChartsInstance|null, daily: EChartsInstance|null }
 * }}
 */
const state = {
  selected: "SH000001",
  days: 60,
  payload: null,
  loading: false,
  initialized: false,
  charts: { intraday: null, daily: null }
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
 * @returns {Promise<MarketPayload>} data 段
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
      return /** @type {MarketPayload} */ (body.data);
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
    "当日分时" + (payload.intraday.date ? "（" + payload.intraday.date + "）" : "");
  el("marketDailyCaption").textContent = "近 " + payload.daily.days + " 日走势";
  el("marketDisclaimer").textContent = payload.meta.disclaimer;
}

/**
 * 渲染两张图。日线为空时隐藏第二张图。
 *
 * @param {MarketPayload} payload 接口数据
 * @returns {void}
 */
function renderCharts(payload) {
  if (!state.charts.intraday) {
    state.charts.intraday = echarts.init(el("marketIntraday"), null, { renderer: "canvas" });
  }
  state.charts.intraday.setOption(buildIntradayOption(payload.intraday), { notMerge: true });
  state.charts.intraday.resize();

  const hasDaily = payload.daily.bars.length > 0;
  el("marketDailyEmpty").hidden = hasDaily;
  el("marketDaily").hidden = !hasDaily;

  if (hasDaily) {
    if (!state.charts.daily) {
      state.charts.daily = echarts.init(el("marketDaily"), null, { renderer: "canvas" });
    }
    state.charts.daily.setOption(buildDailyOption(payload.daily), { notMerge: true });
    // 容器刚从 hidden 恢复时宽高可能还是 0，必须显式 resize 一次
    state.charts.daily.resize();
  }
}

/**
 * 拉取并渲染。
 *
 * @returns {void}
 */
function load() {
  if (state.loading) return;
  setBusy(true);
  showWarning("");

  const url =
    "/market/overview?code=" + encodeURIComponent(state.selected) + "&days=" + state.days;

  getJson(url)
    .then(function (payload) {
      state.payload = payload;
      renderCards(payload);
      renderMeta(payload);
      renderCharts(payload);
      const warnings = payload.meta.warnings || [];
      showWarning(warnings.join("；"));
    })
    .catch(function (err) {
      const msg = err && err.message ? err.message : String(err);
      showWarning("大盘数据获取失败：" + msg);
      el("marketAsOf").textContent = "取数失败，请稍后重试";
    })
    .then(function () {
      setBusy(false);
    });
}

/** 初始化大盘视图（幂等）。 */
export function initMarketView() {
  if (state.initialized) return;
  state.initialized = true;

  el("marketRefresh").addEventListener("click", function () {
    load();
  });

  el("marketDays").addEventListener("click", function (event) {
    const target = /** @type {HTMLElement|null} */ (event.target);
    const btn = target && target.closest ? target.closest("[data-market-days]") : null;
    if (!btn) return;
    const days = Number(btn.getAttribute("data-market-days"));
    if (!days || days === state.days) return;
    state.days = days;
    Array.from(el("marketDays").querySelectorAll("[data-market-days]")).forEach(function (node) {
      node.classList.toggle("is-active", node === btn);
    });
    load();
  });

  el("marketGrid").addEventListener("click", function (event) {
    const target = /** @type {HTMLElement|null} */ (event.target);
    const card = target && target.closest ? target.closest("[data-market-code]") : null;
    if (!card) return;
    const code = card.getAttribute("data-market-code") || "";
    if (!code || code === state.selected) return;
    state.selected = code;
    markActive(code);
    load();
  });

  window.addEventListener("resize", function () {
    if (el("viewMarket").hidden) return;
    if (state.charts.intraday) state.charts.intraday.resize();
    if (state.charts.daily) state.charts.daily.resize();
  });
}

/** 切到大盘视图时调用：首次加载，之后只做尺寸校正。 */
export function showMarketView() {
  if (!state.payload) {
    load();
    return;
  }
  if (state.charts.intraday) state.charts.intraday.resize();
  if (state.charts.daily) state.charts.daily.resize();
}
