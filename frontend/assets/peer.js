/* ===========================================================================
   同业对比 —— 视图控制器
   作者: WorkBuddy   创建/更新时间: 2026-10-27
   职责: 搜索（仅 A 股）→ 加入对比 → 调 /api/v1/stocks/peer-compare → 渲染表格与图表。
   分层: 本文件只管 DOM 与请求；表格模型在 peer/table.js，图表配置在 peer/charts.js，
         两者都是纯函数并有单元测试。
   =========================================================================== */

import { buildTableModel, industrySummary, isPreOpenSnapshot } from "./peer/table.js";
import {
  buildRadarOption,
  buildScatterOption,
  buildPriceOption,
  normalizePrices
} from "./peer/charts.js";

const API = "/api/v1";
const MAX_PEERS = 6;
const MIN_PEERS = 2;

/**
 * @typedef {import("./peer/types.js").PeerPayload} PeerPayload
 * @typedef {import("./peer/types.js").SelectedStock} SelectedStock
 * @typedef {import("./peer/types.js").PeerStock} PeerStock
 */

/**
 * @typedef {object} PeerState
 * @property {SelectedStock[]} selected 已选标的
 * @property {PeerPayload|null} payload 最近一次对比结果
 * @property {{radar: EChartsInstance|null, scatter: EChartsInstance|null, price: EChartsInstance|null}} charts 图表实例
 * @property {number|null} searchTimer 搜索防抖定时器
 * @property {Array<{code: string, name: string}>} items 搜索候选
 * @property {number} focusIndex 键盘高亮下标
 * @property {boolean} loading 是否在请求中
 * @property {boolean} [initialized] 是否已初始化
 */

/** @type {PeerState} */
const state = {
  selected: [],
  payload: null,
  charts: { radar: null, scatter: null, price: null },
  searchTimer: null,
  items: [],
  focusIndex: -1,
  loading: false
};

/* ------------------------------------------------------------------ 工具 */

/**
 * @param {string} id 元素 id
 * @returns {HTMLElement}
 */
function el(id) {
  const node = document.getElementById(id);
  if (node === null) throw new Error("同业对比视图缺少 DOM 元素：#" + id);
  return node;
}

/**
 * 取按钮元素（`disabled` 只存在于 HTMLButtonElement，HTMLElement 上没有）。
 *
 * @param {string} id 元素 id
 * @returns {HTMLButtonElement}
 */
function buttonEl(id) {
  const node = el(id);
  if (!(node instanceof HTMLButtonElement)) {
    throw new Error("该元素不是按钮：#" + id);
  }
  return node;
}

/**
 * @param {unknown} value 任意值
 * @returns {string} 转义后的 HTML 片段
 */
function esc(value) {
  return String(value === null || value === undefined ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/**
 * @param {Date} d 日期
 * @returns {string} YYYY-MM-DD
 */
function isoDate(d) {
  /** @param {number} n 月/日 */
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/**
 * @param {string} path 接口路径（不含 /api/v1）
 * @param {Record<string, string>} [params] 查询参数
 * @returns {Promise<any>} data 段
 */
function apiGet(path, params) {
  const qs = new URLSearchParams(params || {}).toString();
  return fetch(API + path + (qs ? "?" + qs : ""), {
    headers: { Accept: "application/json" }
  })
    .then((res) => res.json().catch(() => null))
    .then((body) => {
      if (!body) throw new Error("服务返回了无法解析的内容");
      if (body.code !== "OK") throw new Error(body.message || "请求失败");
      return body.data;
    });
}

/**
 * @param {"info"|"warn"|"error"} level 级别
 * @param {string} message 文案
 * @returns {void}
 */
function showAlert(level, message) {
  const bar = el("peerAlert");
  bar.className = "alert alert--" + level;
  bar.textContent = message;
  bar.hidden = false;
}

function hideAlert() {
  el("peerAlert").hidden = true;
}

/* ------------------------------------------------------------------ 搜索 */

function bindSearch() {
  const input = /** @type {HTMLInputElement} */ (el("peerSearchInput"));
  const list = el("peerSearchList");

  input.addEventListener("input", function () {
    const q = input.value.trim();
    if (state.searchTimer !== null) window.clearTimeout(state.searchTimer);
    if (!q) {
      closeList();
      return;
    }
    state.searchTimer = window.setTimeout(function () {
      doSearch(q);
    }, 280);
  });

  input.addEventListener("keydown", function (e) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!state.items.length) return;
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      state.focusIndex = (state.focusIndex + step + state.items.length) % state.items.length;
      paintFocus();
      return;
    }
    if (e.key === "Enter") {
      const focused = state.items[state.focusIndex];
      if (state.focusIndex >= 0 && focused) {
        e.preventDefault();
        addStock(focused);
      }
      return;
    }
    if (e.key === "Escape") closeList();
  });

  document.addEventListener("click", function (e) {
    if (!el("peerSearchBox").contains(/** @type {Node} */ (e.target))) closeList();
  });
}

/**
 * @param {string} q 关键字
 * @returns {void}
 */
function doSearch(q) {
  apiGet("/stocks/search", { q: q, market: "A_SHARE", limit: "8" })
    .then(function (data) {
      state.items = (data && data.items) || [];
      state.focusIndex = -1;
      renderList(q);
    })
    .catch(function () {
      state.items = [];
      renderList(q);
    });
}

/**
 * @param {string} q 关键字（用于空态文案）
 * @returns {void}
 */
function renderList(q) {
  const list = el("peerSearchList");
  if (!state.items.length) {
    list.innerHTML = `<li class="opt-empty">没有匹配的 A 股「${esc(q)}」</li>`;
    list.hidden = false;
    return;
  }
  list.innerHTML = state.items
    .map(function (it, i) {
      const chosen = state.selected.some((s) => s.code === it.code);
      return `<li data-index="${i}" class="${chosen ? "is-chosen" : ""}" role="option">
        <span class="opt-code">${esc(it.code)}</span>
        <span class="opt-name">${esc(it.name)}</span>
        ${chosen ? '<span class="opt-tag">已添加</span>' : '<span class="opt-tag opt-tag--add">＋ 添加</span>'}
      </li>`;
    })
    .join("");
  list.hidden = false;
  Array.from(list.querySelectorAll("li[data-index]")).forEach(function (li) {
    li.addEventListener("click", function () {
      const idx = Number(li.getAttribute("data-index"));
      const item = state.items[idx];
      if (item) addStock(item);
    });
  });
}

function paintFocus() {
  const list = el("peerSearchList");
  Array.from(list.querySelectorAll("li[data-index]")).forEach(function (li, i) {
    li.classList.toggle("is-focus", i === state.focusIndex);
  });
}

function closeList() {
  el("peerSearchList").hidden = true;
  state.items = [];
  state.focusIndex = -1;
}

/* ------------------------------------------------------------------ 选择 */

/**
 * @param {{code: string, name: string}} item 搜索候选
 * @returns {void}
 */
function addStock(item) {
  if (state.selected.some((s) => s.code === item.code)) {
    showAlert("info", `${item.name}（${item.code}）已在对比列表里`);
    return;
  }
  if (state.selected.length >= MAX_PEERS) {
    showAlert("warn", `一次最多对比 ${MAX_PEERS} 只股票`);
    return;
  }
  state.selected.push({ code: item.code, name: item.name });
  hideAlert();
  closeList();
  const input = /** @type {HTMLInputElement} */ (el("peerSearchInput"));
  input.value = "";
  input.focus();
  renderChips();
}

/**
 * @param {string} code 代码
 * @returns {void}
 */
function removeStock(code) {
  state.selected = state.selected.filter((s) => s.code !== code);
  renderChips();
}

function renderChips() {
  const wrap = el("peerChips");
  el("peerCount").textContent = String(state.selected.length);
  if (!state.selected.length) {
    wrap.innerHTML = '<span class="peer-chips-empty">还没有添加标的</span>';
  } else {
    wrap.innerHTML = state.selected
      .map(function (s) {
        return `<span class="peer-chip" data-code="${esc(s.code)}">
          <span class="peer-chip-name">${esc(s.name)}</span>
          <span class="peer-chip-code">${esc(s.code)}</span>
          <button type="button" class="peer-chip-x" data-remove="${esc(s.code)}"
                  aria-label="移除 ${esc(s.name)}">×</button>
        </span>`;
      })
      .join("");
    Array.from(wrap.querySelectorAll("button[data-remove]")).forEach(function (btn) {
      btn.addEventListener("click", function () {
        const code = btn.getAttribute("data-remove");
        if (code) removeStock(code);
      });
    });
  }
  const enough = state.selected.length >= MIN_PEERS;
  buttonEl("peerCompareBtn").disabled = !enough || state.loading;
  buttonEl("peerClearBtn").disabled = !state.selected.length || state.loading;
}

/* ------------------------------------------------------------------ 对比 */

function runCompare() {
  if (state.selected.length < MIN_PEERS) return;
  const codes = state.selected.map((s) => s.code).join(",");
  state.loading = true;
  renderChips();
  const btn = buttonEl("peerCompareBtn");
  const original = btn.textContent;
  btn.textContent = "对比中…";
  hideAlert();

  apiGet("/stocks/peer-compare", { codes: codes })
    .then(function (data) {
      state.payload = data;
      renderResult(data);
      loadPriceSeries(data);
    })
    .catch(function (err) {
      showAlert("error", err && err.message ? err.message : "对比失败，请稍后重试");
    })
    .finally(function () {
      state.loading = false;
      btn.textContent = original;
      renderChips();
    });
}

/**
 * @param {PeerPayload} data 接口 data 段
 * @returns {void}
 */
function renderResult(data) {
  el("peerResult").hidden = false;
  el("peerEmpty").hidden = true;

  const stocks = data.stocks || [];
  el("peerTitle").textContent = `同业对比 · ${stocks.length} 只`;

  const periods = Array.from(
    new Set(stocks.map((s) => s.reportPeriod).filter(Boolean))
  );
  const summary = industrySummary(data);
  const subParts = summary.map((s) => `${s.name}：${s.text}`);
  if (periods.length) subParts.push(`财报口径 ${periods.join(" / ")}`);
  el("peerSub").textContent = subParts.join("　|　");

  const preOpen = isPreOpenSnapshot(data);
  el("peerBadges").innerHTML =
    `<span class="peer-badge">数据日期 ${esc(data.asOf)}</span>` +
    `<span class="peer-badge">行情 ${esc((stocks[0] && stocks[0].quoteTime) || "—")}</span>` +
    (preOpen
      ? `<span class="peer-badge peer-badge--warn">非交易时段 · 成交额/换手率/量比为 0</span>`
      : "") +
    `<span class="peer-badge peer-badge--src">来源 腾讯行情 + 东财 F10</span>`;

  renderWarnings(data);
  renderTable(buildTableModel(data), data);
  renderCharts(data);

  el("peerFootnote").textContent =
    `数值口径：金额单位亿元；财务类为最新报告期（非 TTM）；` +
    `行业基准由成分股实时行情聚合（中位数为主）。${data.disclaimer || ""}`;
}

/**
 * @param {PeerPayload} data 接口 data 段
 * @returns {void}
 */
function renderWarnings(data) {
  const box = el("peerWarnings");
  const warnings = (data.warnings || []).slice();
  (data.stocks || []).forEach(function (s) {
    (s.warnings || []).forEach(function (w) {
      warnings.push(`${s.name}：${w}`);
    });
  });
  if (!warnings.length) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  box.innerHTML =
    '<div class="peer-warn-title">数据提示</div><ul>' +
    warnings.map((w) => `<li>${esc(w)}</li>`).join("") +
    "</ul>";
}

/**
 * @param {import("./peer/table.js").TableModel} model 表格模型
 * @param {PeerPayload} data 接口 data 段
 * @returns {void}
 */
function renderTable(model, data) {
  const cols = model.columns;
  const headCells = cols
    .map((c) => `<th><span class="th-name">${esc(c.name)}</span><span class="th-code">${esc(c.code)}</span></th>`)
    .join("");

  // 图例：让「括号里的浅色数字是什么」一眼可见，不必去猜。
  // 没有行业数据时不显示 —— 那种情况下根本不会有括号，留着反而误导。
  let html = model.hasIndustry
    ? `<p class="peer-table-hint">数值后浅色括号内为<b>所属行业中位数</b>；
       蓝色角标为同业排名（名次/样本数）。</p>`
    : "";
  html += `<table class="peer-table">
    <thead><tr><th class="metric-col">指标</th>${headCells}</tr></thead><tbody>`;

  // 表头信息：所属行业 / 财报口径
  model.metaRows.forEach(function (row) {
    html += `<tr class="meta-row"><td class="metric-col">${esc(row.label)}</td>`;
    row.cells.forEach(function (cell) {
      html += `<td>${esc(cell.text)}${cell.sub ? `<span class="cell-sub">${esc(cell.sub)}</span>` : ""}</td>`;
    });
    html += "</tr>";
  });

  // 指标分组
  model.groups.forEach(function (group) {
    html += `<tr class="group-row"><td colspan="${cols.length + 1}">${esc(group.label)}</td></tr>`;
    group.rows.forEach(function (row) {
      html += `<tr><td class="metric-col">${esc(row.label)}${
        row.unit ? `<span class="unit">（${esc(row.unit)}）</span>` : ""
      }</td>`;
      row.cells.forEach(function (cell) {
        const cls = ["num", cell.tone ? "is-" + cell.tone : "", cell.missing ? "is-missing" : ""]
          .filter(Boolean)
          .join(" ");
        // 行业中位数紧跟在个股值后面（浅色、括号），便于横向直接对比
        // 个股值缺失时不再补中位数：否则会渲染成「—（25.11）」，容易被误读成该股取值
        const median =
          cell.median && !cell.missing
            ? `<span class="peer-median" title="所属行业中位数">（${esc(cell.median)}）</span>`
            : "";
        html += `<td class="${cls}">${esc(cell.text)}${median}${
          cell.rank ? `<span class="rank-badge" title="同业排名">${esc(cell.rank)}</span>` : ""
        }</td>`;
      });
      html += "</tr>";
    });
  });

  html += "</tbody></table>";
  if (model.multiIndustry) {
    html += `<p class="peer-table-note">所选标的跨多个行业，行业基准与排名均按各自所属行业分别计算。</p>`;
  }
  el("peerTableWrap").innerHTML = html;
}

/* ------------------------------------------------------------------ 图表 */

/**
 * @param {"radar"|"scatter"|"price"} key 图表键
 * @param {string} domId 容器 id
 * @returns {EChartsInstance}
 */
function ensureChart(key, domId) {
  const existing = state.charts[key];
  if (existing) return existing;
  const chart = echarts.init(el(domId), null, { renderer: "canvas" });
  state.charts[key] = chart;
  return chart;
}

/**
 * @param {PeerPayload} data 接口 data 段
 * @returns {void}
 */
function renderCharts(data) {
  ensureChart("radar", "peerRadar").setOption(buildRadarOption(data), { notMerge: true });
  ensureChart("scatter", "peerScatter").setOption(buildScatterOption(data), { notMerge: true });
}

/**
 * @param {PeerPayload} data 接口 data 段
 * @returns {void}
 */
function loadPriceSeries(data) {
  const end = new Date();
  const start = new Date();
  start.setFullYear(start.getFullYear() - 1);
  const params = { start: isoDate(start), end: isoDate(end) };

  const tasks = (data.stocks || []).map(function (s) {
    return apiGet(`/stocks/A_SHARE/${s.code}/valuation-chart`, params)
      .then(function (chart) {
        const series = normalizePrices(chart.points || []);
        return series.length ? { name: s.name, series: series } : null;
      })
      .catch(function () {
        return null;
      });
  });

  Promise.all(tasks).then(function (items) {
    /** @type {Array<{name: string, series: Array<{date: string, value: number}>}>} */
    const valid = [];
    for (const item of items) {
      if (item) valid.push(item);
    }
    const chart = ensureChart("price", "peerPrice");
    if (!valid.length) {
      chart.clear();
      /** @type {Record<string, unknown>} */
      const emptyOption = {
        title: {
          text: "近一年走势暂不可用",
          left: "center",
          top: "middle",
          textStyle: { fontSize: 13, color: "#8b96a5", fontWeight: 400 }
        }
      };
      chart.setOption(emptyOption);
      return;
    }
    chart.setOption(buildPriceOption(valid), { notMerge: true });
  });
}

/* ------------------------------------------------------------------ 生命周期 */

/** 首次进入同业对比视图时调用：初始化搜索与按钮绑定，并重算图表尺寸。 */
export function showPeerView() {
  Object.values(state.charts).forEach(function (chart) {
    if (chart) chart.resize();
  });
}

/** 初始化同业对比视图（幂等）。 */
export function initPeerView() {
  if (state.initialized) return;
  state.initialized = true;

  bindSearch();
  renderChips();

  el("peerCompareBtn").addEventListener("click", runCompare);
  el("peerClearBtn").addEventListener("click", function () {
    state.selected = [];
    state.payload = null;
    el("peerResult").hidden = true;
    el("peerEmpty").hidden = false;
    hideAlert();
    renderChips();
  });

  window.addEventListener("resize", function () {
    Object.values(state.charts).forEach(function (chart) {
      if (chart) chart.resize();
    });
  });
}
