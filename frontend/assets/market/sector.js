/* ===========================================================================
   板块视图（大盘模块的二级视图） —— 视图层
   作者: WorkBuddy   创建/更新时间: 2026-11-29
   职责: 拉取 /api/v1/market/sectors 与 /api/v1/market/sectors/{code}，
         渲染左侧行业列表、同框对比图、五张单指标图（含估值带三条参考线）。

   约定:
     - 行业分类、板块指数来自同花顺；平均/加权 PE、PB 由成分口径聚合；
     - 所有数值都是后端算好的，这里只做格式化与归一化（归一化在 charts.js）；
     - 估值底座首次回填需要几分钟，此时图照常画指数、估值线留空，
       后端在 meta.warnings 里说明，页面按原样提示，不假装数据齐全。
   =========================================================================== */

import {
  SECTOR_COLOR,
  buildSectorMetricOption,
  buildSectorOverlayOption
} from "./charts.js";
import { showPositionView } from "./position.js";

const API = "/api/v1";

/**
 * 搜索补全返回的个股条目（/stocks/search 的 items 元素）。
 *
 * @typedef {object} StockBrief
 * @property {string} code 代码
 * @property {string} name 名称
 */

/**
 * 模块状态。
 *
 * @type {{
 *   catalog: Array<any>,
 *   activeTab: string,
 *   selected: string,
 *   days: number,
 *   overlayCode: string,
 *   overlayLabel: string,
 *   detail: any,
 *   loadingList: boolean,
 *   initialized: boolean,
 *   charts: Record<string, any>
 * }}
 */
const state = {
  catalog: [],
  activeTab: "market",
  selected: "",
  days: 250,
  overlayCode: "",
  overlayLabel: "",
  detail: null,
  loadingList: false,
  initialized: false,
  charts: {}
};

/**
 * 详情请求序号。每次发起请求自增，回调里只有序号仍是最新的才允许写回
 * state —— 快速连点行业时旧请求的响应回来得晚，直接写会把新板块的图染成
 * 旧板块的数据。
 */
let detailSeq = 0;

/** 代码 → 名称缓存（叠加标签与搜索补全共用）。 */
const stockNames = new Map();

/**
 * 按 id 取元素，取不到直接抛。
 *
 * @param {string} id 元素 id
 * @returns {HTMLElement} 元素
 */
function el(id) {
  const node = document.getElementById(id);
  if (!node) throw new Error("页面缺少必需的 DOM 元素：#" + id);
  return node;
}

/**
 * 转义 HTML。
 *
 * @param {unknown} v 原值
 * @returns {string} 文本
 */
function esc(v) {
  return String(v)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/**
 * 请求并把 data 段解出来。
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
 * 显示告警。
 *
 * @param {string} text 文本
 * @returns {void}
 */
function showWarning(text) {
  const node = el("sectorWarning");
  node.hidden = !text;
  node.textContent = text || "";
}

/**
 * 渲染行业列表。
 *
 * @returns {void}
 */
function renderList() {
  const keyword = (/** @type {HTMLInputElement} */ (el("sectorFilter")).value || "").trim();
  const list = el("sectorList");
  const items = state.catalog.filter(function (item) {
    return !keyword || item.name.indexOf(keyword) >= 0 || item.code.indexOf(keyword) >= 0;
  });
  el("sectorCount").textContent = items.length + " / " + state.catalog.length;

  if (!items.length) {
    list.innerHTML = '<p class="sector-empty">没有匹配的行业</p>';
    return;
  }
  list.innerHTML = items
    .map(function (item) {
      const active = item.code === state.selected ? " is-active" : "";
      const dir = item.direction === "up" ? "is-up" : item.direction === "down" ? "is-down" : "";
      const pct =
        typeof item.changePct === "number"
          ? (item.changePct > 0 ? "+" : "") + item.changePct.toFixed(2) + "%"
          : "—";
      return (
        '<button type="button" class="sector-item' + active + '" data-sector-code="' + esc(item.code) + '">' +
        '<span class="sector-item-name">' + esc(item.name) + "</span>" +
        '<span class="sector-item-pct ' + dir + '">' + esc(pct) + "</span>" +
        "</button>"
      );
    })
    .join("");
}

/**
 * 取（或新建）一张图。
 *
 * @param {string} id 容器 id
 * @returns {any} ECharts 实例
 */
function chartOf(id) {
  if (!state.charts[id]) {
    state.charts[id] = echarts.init(el(id), null, { renderer: "canvas" });
  }
  return state.charts[id];
}

/**
 * 单指标图 + 估值带说明。
 *
 * @param {string} chartId 图容器 id
 * @param {string} hintId 说明元素 id
 * @param {string} key 字段名
 * @param {{name:string, color:string, digits?:number}} opts 展示配置
 * @returns {void}
 */
function renderMetric(chartId, hintId, key, opts) {
  const detail = state.detail;
  const band = (detail && detail.bands && detail.bands[key === "close" ? "index" : key]) || {
    high: null,
    avg: null,
    low: null,
    sampleSize: 0
  };
  chartOf(chartId).setOption(
    buildSectorMetricOption(detail ? detail.points : [], key, band, opts),
    { notMerge: true }
  );
  state.charts[chartId].resize();

  const digits = typeof opts.digits === "number" ? opts.digits : 2;
  const parts = [];
  if (typeof band.high === "number") {
    parts.push(
      "高估 " + band.high.toFixed(digits) +
        " · 中位 " + (typeof band.avg === "number" ? band.avg.toFixed(digits) : "—") +
        " · 低估 " + (typeof band.low === "number" ? band.low.toFixed(digits) : "—")
    );
  } else {
    parts.push("估值带暂不可用");
  }
  if (band.sampleSize) parts.push("样本 " + band.sampleSize);
  el(hintId).textContent = parts.join(" · ");
}

/**
 * 渲染详情（六张图 + 文案）。
 *
 * @returns {void}
 */
function renderDetail() {
  const detail = state.detail;
  if (!detail) return;

  el("sectorTitle").textContent = detail.name + "（" + detail.code + "）";

  chartOf("sectorOverlayChart").setOption(
    buildSectorOverlayOption(detail.points, detail.overlay || {}),
    { notMerge: true }
  );
  state.charts.sectorOverlayChart.resize();

  renderMetric("sectorIndexChart", "sectorIndexHint", "close", {
    name: "板块指数",
    color: SECTOR_COLOR.index,
    digits: 1
  });
  renderMetric("sectorAvgPeChart", "sectorAvgPeHint", "avgPe", {
    name: "平均 PE",
    color: SECTOR_COLOR.avgPe,
    digits: 2
  });
  renderMetric("sectorAvgPbChart", "sectorAvgPbHint", "avgPb", {
    name: "平均 PB",
    color: SECTOR_COLOR.avgPb,
    digits: 2
  });
  renderMetric("sectorWeightedPeChart", "sectorWeightedPeHint", "weightedPe", {
    name: "加权平均 PE",
    color: SECTOR_COLOR.weightedPe,
    digits: 2
  });
  renderMetric("sectorWeightedPbChart", "sectorWeightedPbHint", "weightedPb", {
    name: "加权平均 PB",
    color: SECTOR_COLOR.weightedPb,
    digits: 2
  });

  const meta = detail.meta || {};
  const empty = el("sectorOverlayEmpty");
  // 数据完整性提示（历史不足/区间缺口）放图表上方，不再只写在没有数据的空态里；
  // 兼容旧响应：没有 dataWarnings 字段时退回 warnings 展示。
  const dataWarnings = Array.isArray(meta.dataWarnings)
    ? meta.dataWarnings.slice()
    : (meta.warnings || []).slice();
  if (!detail.points.length) dataWarnings.push("该板块区间内没有可用数据");
  const banner = el("sectorDataWarning");
  banner.hidden = !dataWarnings.length;
  banner.textContent = dataWarnings.join("；");
  empty.hidden = detail.points.length > 0;
  empty.textContent = detail.points.length ? "" : "该板块区间内没有可用数据";
  el("sectorDisclaimer").textContent = meta.disclaimer || "";
  el("sectorOverlayClear").hidden = !state.overlayCode;
  el("sectorOverlayLabel").textContent = state.overlayCode
    ? state.overlayLabel || stockNames.get(state.overlayCode) || state.overlayCode
    : "";
  showWarning("");
}

/**
 * 拉取并渲染板块详情。
 *
 * 不做「一次只允许一个请求」的互斥：那样用户从 A 点到 B 时，B 的请求会被
 * 直接丢掉，页面停在 A 的高亮上。改为并发 + 序号校验，只认最后一次。
 *
 * @returns {void}
 */
function loadDetail() {
  if (!state.selected) return;
  const seq = ++detailSeq;
  const code = state.selected;
  el("sectorTitle").textContent = "正在加载…";

  let qs = "?days=" + state.days;
  if (state.overlayCode) qs += "&overlay=" + encodeURIComponent(state.overlayCode);

  getJson("/market/sectors/" + encodeURIComponent(code) + qs)
    .then(function (data) {
      if (seq !== detailSeq) return;
      if (data.code !== state.selected) return;
      state.detail = data;
      renderDetail();
      // 选中项的估值可用状态可能刚变化，列表同步刷一次
      const item = state.catalog.filter(function (x) {
        return x.code === data.code;
      })[0];
      if (item && data.meta.sampleSize && !item.valuationAvailable) {
        item.valuationAvailable = true;
        item.sampleSize = data.meta.sampleSize;
      }
    })
    .catch(function (err) {
      if (seq !== detailSeq) return;
      showWarning("板块数据获取失败：" + (err && err.message ? err.message : String(err)));
      el("sectorTitle").textContent = "板块";
    });
}

/**
 * 拉取行业列表。
 *
 * @returns {void}
 */
function loadCatalog() {
  if (state.loadingList) return;
  state.loadingList = true;
  el("sectorList").innerHTML = '<p class="sector-empty">正在获取行业列表…</p>';

  getJson("/market/sectors")
    .then(function (data) {
      state.catalog = data.items || [];
      if (!state.selected && state.catalog.length) {
        state.selected = state.catalog[0].code;
      }
      renderList();
      const warnings = (data.meta && data.meta.warnings) || [];
      if (warnings.length) showWarning(warnings.join("；"));
      loadDetail();
    })
    .catch(function (err) {
      el("sectorList").innerHTML = '<p class="sector-empty">行业列表获取失败</p>';
      showWarning(
        "板块列表获取失败：" + (err && err.message ? err.message : String(err))
      );
    })
    .then(function () {
      state.loadingList = false;
    });
}

/**
 * 选中某个行业。
 *
 * @param {string} code 行业代码
 * @returns {void}
 */
function selectSector(code) {
  if (!code || code === state.selected) return;
  state.selected = code;
  state.detail = null;
  renderList();
  loadDetail();
}

let searchTimer = 0;

/**
 * 输入时异步补全候选。
 *
 * 注意：`let searchTimer` 必须放在本注释块之前。夹在注释与函数声明之间会把
 * JSDoc 与声明隔断，TypeScript 直接忽略注解，keyword 退回隐式 any（TS7006）。
 *
 * @param {string} keyword 关键字
 * @returns {void}
 */
function scheduleSearch(keyword) {
  window.clearTimeout(searchTimer);
  const list = /** @type {HTMLDataListElement} */ (el("sectorStockList"));
  if (!keyword || keyword.length < 2) {
    list.innerHTML = "";
    return;
  }
  searchTimer = window.setTimeout(function () {
    fetch(API + "/stocks/search?q=" + encodeURIComponent(keyword) + "&market=A_SHARE&limit=8", {
      headers: { Accept: "application/json" }
    })
      .then(function (res) {
        return res.json();
      })
      .then(function (body) {
        if (!body || body.code !== "OK") return;
        const items = (body.data && body.data.items) || [];
        items.forEach(function (/** @type {StockBrief} */ item) {
          stockNames.set(item.code, item.name);
        });
        list.innerHTML = items
          .map(function (/** @type {StockBrief} */ item) {
            return '<option value="' + esc(item.code) + " " + esc(item.name) + '"></option>';
          })
          .join("");
      })
      .catch(function () {
        // 补全失败不影响手输代码
      });
  }, 300);
}

/**
 * 应用叠加个股。
 *
 * @returns {void}
 */
function applyOverlay() {
  const input = /** @type {HTMLInputElement} */ (el("sectorOverlayInput"));
  const raw = (input.value || "").trim();
  const match = raw.match(/\d{6}/);
  if (!match) {
    el("sectorOverlayLabel").textContent = "请输入 6 位 A 股代码";
    return;
  }
  state.overlayCode = match[0];
  state.overlayLabel = raw.replace(match[0], "").trim();
  if (!state.overlayLabel) {
    state.overlayLabel = stockNames.get(state.overlayCode) || "";
  }
  loadDetail();
}

/**
 * 清除叠加。
 *
 * @returns {void}
 */
function clearOverlay() {
  state.overlayCode = "";
  state.overlayLabel = "";
  /** @type {HTMLInputElement} */ (el("sectorOverlayInput")).value = "";
  el("sectorOverlayClear").hidden = true;
  loadDetail();
}

/**
 * 绑定「大盘 / 板块」二级切换。
 *
 * @returns {void}
 */
/** 页签事件只委托一次（initMarketView 可能重复调用 initMarketTabs）。 */
let tabsBound = false;

/**
 * 初始化市场二级页签（大盘 / 板块 / 指数位置）。
 * 侧栏「市场」菜单、移动端市场胶囊与 #marketTabs 共用 data-market-tab，
 * 统一在这里做事件委托与选中态同步。
 * @returns {void}
 */
export function initMarketTabs() {
  if (tabsBound) return;
  tabsBound = true;
  document.addEventListener("click", function (event) {
    const target = /** @type {HTMLElement|null} */ (event.target);
    const btn = target && target.closest ? target.closest("[data-market-tab]") : null;
    if (!btn) return;
    const tab = btn.getAttribute("data-market-tab") || "market";
    if (tab !== "market" && tab !== "sector" && tab !== "position") return;
    if (tab === state.activeTab) return;
    state.activeTab = tab;
    Array.from(document.querySelectorAll("[data-market-tab]")).forEach(function (node) {
      const on = node.getAttribute("data-market-tab") === tab;
      node.classList.toggle("is-active", on);
      if (node.getAttribute("role") === "tab") node.setAttribute("aria-selected", on ? "true" : "false");
    });
    el("marketPaneMarket").hidden = tab !== "market";
    el("marketPaneSector").hidden = tab !== "sector";
    el("marketPanePosition").hidden = tab !== "position";
    if (tab === "sector") showSectorView();
    if (tab === "position") showPositionView();
    // 窄屏切二级页签后回到顶部，避免停在上一页的空白区
    if (window.matchMedia && window.matchMedia("(max-width: 960px)").matches) {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  });
}

/** 初始化板块视图（幂等）。 */
export function initSectorView() {
  if (state.initialized) return;
  state.initialized = true;

  el("sectorFilter").addEventListener("input", function () {
    renderList();
  });

  el("sectorList").addEventListener("click", function (event) {
    const target = /** @type {HTMLElement|null} */ (event.target);
    const btn = target && target.closest ? target.closest("[data-sector-code]") : null;
    if (!btn) return;
    selectSector(btn.getAttribute("data-sector-code") || "");
  });

  el("sectorDays").addEventListener("click", function (event) {
    const target = /** @type {HTMLElement|null} */ (event.target);
    const btn = target && target.closest ? target.closest("[data-sector-days]") : null;
    if (!btn) return;
    const days = Number(btn.getAttribute("data-sector-days"));
    if (!days || days === state.days) return;
    state.days = days;
    Array.from(el("sectorDays").querySelectorAll("[data-sector-days]")).forEach(function (node) {
      node.classList.toggle("is-active", node === btn);
    });
    loadDetail();
  });

  el("sectorOverlayInput").addEventListener("input", function (event) {
    scheduleSearch((/** @type {HTMLInputElement} */ (event.target).value || "").trim());
  });

  el("sectorOverlayInput").addEventListener("keydown", function (event) {
    if (event.key === "Enter") {
      event.preventDefault();
      applyOverlay();
    }
  });

  el("sectorOverlayBtn").addEventListener("click", applyOverlay);
  el("sectorOverlayClear").addEventListener("click", clearOverlay);

  window.addEventListener("resize", function () {
    if (el("viewMarket").hidden || el("marketPaneSector").hidden) return;
    Object.keys(state.charts).forEach(function (key) {
      const chart = state.charts[key];
      if (chart) chart.resize();
    });
  });
}

/** 切到板块视图时调用：首次拉列表，之后只校尺寸。 */
export function showSectorView() {
  if (!state.catalog.length) {
    loadCatalog();
    return;
  }
  if (!state.detail && state.selected) {
    loadDetail();
    return;
  }
  Object.keys(state.charts).forEach(function (key) {
    const chart = state.charts[key];
    if (chart) chart.resize();
  });
}
