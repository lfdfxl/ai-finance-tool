/* ===========================================================================
   基金对比视图：搜索添加 2~4 只基金 -> 归一化走势 / 风险指标 / 相关性
   作者: WorkBuddy  创建/更新时间: 2026-11-09

   刻意自包含：不 import fund/view.js（那边会 import 本模块的 resizeCompareCharts），
   避免循环依赖。搜索复用 /funds/search，选中后由本模块自己维护对比篮。
   =========================================================================== */

import { buildCompareOption } from "./option.js";
import { validateComparePayload } from "./validate.js";

const API = "/api/v1";
const MAX_FUNDS = 4;
const PALETTE = ["#2563eb", "#e0962f", "#8a63d2", "#1c9a55"];

/** @typedef {{code: string, name: string, category: string}} CompareFundItem */

/** @type {{
 *   funds: CompareFundItem[], years: number, chart: any|null,
 *   searchTimer: number|null, searchItems: CompareFundItem[], seq: number
 * }} */
var state = {
  funds: [], years: 3, chart: null,
  searchTimer: null, searchItems: [], seq: 0
};

/** @param {string} id @returns {HTMLElement} */
function el(id) {
  var node = document.getElementById(id);
  if (!node) throw new Error("页面缺少必需的 DOM 元素：#" + id);
  return node;
}
/** @param {unknown} v @returns {string} */
function esc(v) {
  return String(v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
/** @param {unknown} v @returns {string} 数值染色 class（涨红跌绿） */
function tone(v) {
  var x = Number(v);
  if (!Number.isFinite(x) || x === 0) return "is-muted";
  return x > 0 ? "is-up" : "is-down";
}
/** @param {string|null|undefined} v @param {string} [suffix] @returns {string} */
function show(v, suffix) {
  return v === null || v === undefined || v === "" ? "—" : esc(v) + (suffix || "");
}

/** @param {string} path @param {Record<string, unknown>} params @returns {Promise<unknown>} */
function apiGet(path, params) {
  var qs = new URLSearchParams();
  for (var k in params) if (Object.prototype.hasOwnProperty.call(params, k)) {
    qs.set(k, String(params[k]));
  }
  return fetch(API + path + "?" + qs.toString(), { headers: { Accept: "application/json" } })
    .then(function (r) { return r.json().catch(function () { return null; }); })
    .then(function (body) {
      if (!body) throw new Error("服务无响应或响应格式异常");
      if (body.code !== "OK") throw new Error(body.message || "请求失败");
      return body.data;
    });
}

/** @param {string} path @param {unknown} payload @returns {Promise<unknown>} */
function apiPost(path, payload) {
  return fetch(API + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(payload)
  }).then(function (r) { return r.json().catch(function () { return null; }); })
    .then(function (body) {
      if (!body) throw new Error("服务无响应或响应格式异常");
      if (body.code !== "OK") throw new Error(body.message || "请求失败");
      return body.data;
    });
}

/** @param {string} level @param {string} msg */
function alertBox(level, msg) {
  var box = el("compareAlert");
  box.className = "alert alert--" + level;
  box.textContent = msg;
  box.hidden = false;
}
function hideAlert() {
  el("compareAlert").hidden = true;
  el("compareAlert").textContent = "";
}

/** 渲染已加入的基金 chips（带配色圆点，与折线一致）。 */
function renderChips() {
  var box = el("compareChips");
  el("compareCount").textContent = String(state.funds.length);
  if (!state.funds.length) {
    box.innerHTML = '<span class="history-empty">搜索并添加至少 2 只基金</span>';
    return;
  }
  box.innerHTML = state.funds.map(function (f, i) {
    return '<span class="compare-chip">'
      + '<span class="chip-dot" style="background:' + PALETTE[i % PALETTE.length] + '"></span>'
      + esc(f.name) + '<span class="chip-code">' + esc(f.code) + "</span>"
      + '<button type="button" data-remove="' + esc(f.code) + '" title="移除">×</button></span>';
  }).join("");
  Array.from(box.querySelectorAll("[data-remove]")).forEach(function (btn) {
    btn.addEventListener("click", function () {
      var code = btn.getAttribute("data-remove");
      state.funds = state.funds.filter(function (f) { return f.code !== code; });
      renderChips();
    });
  });
}

/** @param {CompareFundItem} item */
function addFund(item) {
  if (state.funds.some(function (f) { return f.code === item.code; })) {
    alertBox("warn", "这只基金已经在对比列表里了");
    return;
  }
  if (state.funds.length >= MAX_FUNDS) {
    alertBox("warn", "最多对比 4 只基金，请先移除一只");
    return;
  }
  state.funds.push(item);
  renderChips();
  hideAlert();
}

function closeList() {
  el("compareSearchList").hidden = true;
  el("compareSearchInput").setAttribute("aria-expanded", "false");
}

/** @param {CompareFundItem[]} items */
function renderHits(items) {
  var list = el("compareSearchList");
  if (!items.length) {
    list.innerHTML = '<li class="search-empty">没有匹配的基金</li>';
  } else {
    list.innerHTML = items.map(function (it, i) {
      return '<li class="search-item" role="option" data-index="' + i + '">'
        + '<span class="search-item-name">' + esc(it.name) + "</span>"
        + '<span class="search-item-code">' + esc(it.code) + "</span>"
        + '<span class="search-item-meta">' + esc(it.category) + "</span></li>";
    }).join("");
  }
  list.hidden = false;
  el("compareSearchInput").setAttribute("aria-expanded", "true");
  state.searchItems = items;
  Array.from(list.querySelectorAll(".search-item")).forEach(function (li) {
    li.addEventListener("click", function () {
      var item = state.searchItems[Number(li.getAttribute("data-index"))];
      if (item) addFund(item);
      /** @type {HTMLInputElement} */ (el("compareSearchInput")).value = "";
      closeList();
    });
  });
}

/** @param {string} q */
function doSearch(q) {
  apiGet("/funds/search", { q: q, limit: 8 })
    .then(function (data) {
      var d = /** @type {Record<string, unknown>} */ (data);
      var items = Array.isArray(d.items) ? d.items : [];
      /** @type {CompareFundItem[]} */
      var hits = [];
      for (var i = 0; i < items.length; i++) {
        var it = /** @type {Record<string, unknown>} */ (items[i]);
        hits.push({
          code: typeof it.code === "string" ? it.code : "",
          name: typeof it.name === "string" ? it.name : "",
          category: typeof it.category === "string" ? it.category : ""
        });
      }
      renderHits(hits.filter(function (h) { return h.code; }));
    })
    .catch(function () { renderHits([]); });
}

/** 图表容器从 hidden 恢复后必须重算尺寸。 */
export function resizeCompareCharts() {
  if (el("viewFund").hidden) return;
  if (state.chart) state.chart.resize();
}

/** @param {import("./validate.js").ComparePayload} p @returns {string} */
function metricsTable(p) {
  var head = ["基金", "区间收益", "年化", "最大回撤", "年化波动", "夏普", "上涨交易日占比"];
  var rows = p.metrics.map(function (m) {
    return "<tr><td>" + esc(m.name) + "</td>"
      + '<td class="' + tone(m.totalReturn) + '">' + esc(m.totalReturn) + "%</td>"
      + '<td class="' + tone(m.annualized) + '">' + show(m.annualized, "%") + "</td>"
      + "<td>" + esc(m.maxDrawdown) + "%</td>"
      + "<td>" + show(m.volatility, "%") + "</td>"
      + '<td class="' + tone(m.sharpe) + '">' + show(m.sharpe) + "</td>"
      + "<td>" + show(m.positiveDays, "%") + "</td></tr>";
  }).join("");
  return '<table class="compare-table"><caption>收益与风险指标</caption><thead><tr>'
    + head.map(function (h) { return "<th>" + esc(h) + "</th>"; }).join("")
    + "</tr></thead><tbody>" + rows + "</tbody></table>";
}

/** @param {import("./validate.js").ComparePayload} p @returns {string} */
function stageTable(p) {
  /** @type {Array<[string, string]>} */
  var stages = [["1m", "近1月"], ["3m", "近3月"], ["6m", "近6月"], ["1y", "近1年"], ["3y", "近3年"]];
  var rows = p.metrics.map(function (m) {
    var cells = stages.map(function (s) {
      var v = m.stage[s[0]];
      return '<td class="' + (v === null ? "is-muted" : tone(v)) + '">' + show(v, "%") + "</td>";
    }).join("");
    return "<tr><td>" + esc(m.name) + "</td>" + cells + "</tr>";
  }).join("");
  return '<table class="compare-table"><caption>阶段涨幅（截至区间末日）</caption><thead><tr><th>基金</th>'
    + stages.map(function (s) { return "<th>" + esc(s[1]) + "</th>"; }).join("")
    + "</tr></thead><tbody>" + rows + "</tbody></table>";
}

/** @param {import("./validate.js").ComparePayload} p @returns {string} */
export function corrTable(p) {
  var codes = p.metrics.map(function (m) { return m.code; });
  var names = p.metrics.map(function (m) { return m.name; });
  var rows = codes.map(function (code, i) {
    var row = p.correlation[code] || [];
    var cells = codes.map(function (_, j) {
      var v = row[j];
      var num = Number(v);
      var cls = i === j ? "is-muted" : (num >= 0.8 ? "is-up" : "");
      return '<td class="' + cls + '">' + (v === null || v === undefined ? "—" : esc(v)) + "</td>";
    }).join("");
    return "<tr><td>" + esc(names[i]) + "</td>" + cells + "</tr>";
  }).join("");
  return '<table class="compare-table"><caption>日收益率相关性（-1 ~ 1，越接近 1 越像同一只基金）</caption>'
    + "<thead><tr><th>基金</th>"
    + names.map(function (n) { return "<th>" + esc(n) + "</th>"; }).join("")
    + "</tr></thead><tbody>" + rows + "</tbody></table>"
    + '<p class="compare-foot">相关系数 ≥ 0.8（标红）说明两只基金走势高度同步，'
    + "同时持有分散风险的作用有限；这是且慢等资产配置工具常见的一类提示。</p>";
}

/** @param {import("./validate.js").ComparePayload} p */
function renderResult(p) {
  el("compareResult").hidden = false;
  var m = p.meta;
  var lines = [
    "共同可比区间 " + esc(m.start) + " ~ " + esc(m.end) + "（" + m.commonDays + " 个共同交易日）",
    "口径：" + esc(m.navField || "adjusted_nav") + " · " + esc(m.normalization),
    "基准：" + (m.benchmark === "NONE" ? "未叠加" : esc(m.benchmark))
      + " · 夏普按 " + (Number(m.riskFreeRate || "0.015") * 100) + "% 无风险利率估算"
  ];
  if (m.warnings.length) lines.push("提示：" + esc(m.warnings.join("；")));
  el("compareMeta").innerHTML = lines.join("<br>");

  if (!state.chart) {
    state.chart = /** @type {any} */ (window).echarts.init(el("compareChart"), null, { renderer: "canvas" });
    window.addEventListener("resize", resizeCompareCharts);
  }
  state.chart.setOption(buildCompareOption(p), { notMerge: true });
  resizeCompareCharts();

  el("compareMetricWrap").innerHTML = metricsTable(p);
  el("compareStageWrap").innerHTML = stageTable(p);
  el("compareCorrWrap").innerHTML = corrTable(p);
  el("compareDisclaimer").textContent = p.disclaimer;
}

function run() {
  if (state.funds.length < 2) { alertBox("warn", "请至少添加 2 只基金再开始对比"); return; }
  var seq = ++state.seq;
  hideAlert();
  el("compareRunBtn").setAttribute("disabled", "true");
  el("compareRunBtn").textContent = "对比中…";
  apiPost("/funds/compare", {
    codes: state.funds.map(function (f) { return f.code; }),
    years: state.years,
    benchmark: /** @type {HTMLSelectElement} */ (el("compareBenchmark")).value
  }).then(function (data) {
    if (seq !== state.seq) return;
    renderResult(validateComparePayload(data));
  }).catch(function (err) {
    if (seq !== state.seq) return;
    alertBox("error", "对比失败：" + (err && err.message ? err.message : String(err)));
  }).finally(function () {
    if (seq !== state.seq) return;
    el("compareRunBtn").removeAttribute("disabled");
    el("compareRunBtn").textContent = "开始对比";
  });
}

/** 一键载入两只风格差异明显的基金，方便直接看到效果。 */
function loadPreset() {
  state.funds = [
    { code: "110022", name: "易方达消费行业股票", category: "股票型" },
    { code: "012708", name: "东方红中证红利低波动指数A", category: "指数型-股票" }
  ];
  renderChips();
  hideAlert();
  run();
}

export function initCompareView() {
  var input = /** @type {HTMLInputElement} */ (el("compareSearchInput"));
  input.addEventListener("input", function () {
    var q = input.value.trim();
    if (state.searchTimer) clearTimeout(state.searchTimer);
    if (!q) { closeList(); return; }
    state.searchTimer = /** @type {any} */ (setTimeout(function () { doSearch(q); }, 220));
  });
  input.addEventListener("keydown", function (e) {
    if (e.key === "Escape") closeList();
    if (e.key === "Enter" && state.searchItems.length) {
      var first = state.searchItems[0];
      if (first) addFund(first);
      input.value = "";
      closeList();
    }
  });
  document.addEventListener("click", function (e) {
    var target = /** @type {HTMLElement|null} */ (e.target);
    if (target && !el("compareSearchList").contains(target) && target !== input) closeList();
  });

  Array.from(el("compareYears").querySelectorAll("[data-years]")).forEach(function (btn) {
    btn.addEventListener("click", function () {
      state.years = Number(btn.getAttribute("data-years"));
      Array.from(el("compareYears").querySelectorAll("[data-years]")).forEach(function (b) {
        b.classList.toggle("is-active", b === btn);
      });
    });
  });
  el("compareRunBtn").addEventListener("click", run);
  el("comparePresetBtn").addEventListener("click", loadPreset);
  renderChips();
}
