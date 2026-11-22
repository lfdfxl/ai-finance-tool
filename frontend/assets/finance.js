/* ===========================================================================
   财报数据视图：财务趋势图 + 指标明细表
   作者: WorkBuddy  创建/更新时间: 2026-11-15

   数据全部来自后端 /stocks/{market}/{code}/finance（东方财富 F10 主要财务指标）。
   前端**不做任何数值推算**：null 一律显示「—」，不补 0，不做插值。
   =========================================================================== */

const API = "/api/v1";
const CHART_COLORS = ["#2563eb", "#e0962f", "#8a63d2", "#1c9a55", "#c2410c"];

/** @typedef {{reportDate: string, reportName: string, noticeDate: string|null}} FinPeriod */
/** @typedef {{key: string, label: string, unit: string, unitLabel: string, values: Array<string|null>}} FinSeries */
/** @typedef {{key: string, title: string, kind: string, note: string, bars: FinSeries[], lines: FinSeries[]}} FinChart */
/** @typedef {object} FinPayload
 * @property {{code:string,name:string,market:string,orgType:string,template:string,templateLabel:string,
 *   focus:string,periods:number,latestReport:string,latestNoticeDate:string|null,source:string,
 *   updatedAt:string,fromCache:boolean,warnings:string[]}} meta
 * @property {FinPeriod[]} periods
 * @property {FinChart[]} charts
 * @property {FinSeries[]} metrics
 * @property {string} disclaimer
 */

/** @type {{stock: {market:string,code:string,name:string}|null, periods:number, seq:number, charts: any[]}} */
var state = { stock: null, periods: 12, seq: 0, charts: [] };

/** @param {string} id @returns {HTMLElement} */
function el(id) {
  var node = document.getElementById(id);
  if (!node) throw new Error("页面缺少必需的 DOM 元素：#" + id);
  return node;
}
/** @param {unknown} v @returns {string} */
function esc(v) {
  return String(v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}
/** @param {unknown} v @returns {number|null} 缺失必须是 null，不能当 0 */
function num(v) {
  if (v === null || v === undefined || v === "") return null;
  var x = Number(v);
  return Number.isFinite(x) ? x : null;
}
/** @param {unknown} v @returns {string} 涨红跌绿（仅用于有方向的指标） */
function tone(v) {
  var x = num(v);
  if (x === null || x === 0) return "is-muted";
  return x > 0 ? "is-up" : "is-down";
}
/** @param {string|null|undefined} v @param {string} [suffix] @returns {string} */
function show(v, suffix) {
  return v === null || v === undefined || v === "" ? "—" : esc(v) + (suffix || "");
}

/**
 * 拉取数据。
 * @param {{market:string,code:string}} stock
 * @param {boolean} force
 * @returns {Promise<unknown>}
 */
function fetchFinance(stock, force) {
  var qs = new URLSearchParams();
  qs.set("periods", String(state.periods));
  if (force) qs.set("force", "true");
  var url = API + "/stocks/" + encodeURIComponent(stock.market) + "/"
    + encodeURIComponent(stock.code) + "/finance?" + qs.toString();
  return fetch(url, { headers: { Accept: "application/json" } })
    .then(function (r) { return r.json().catch(function () { return null; }); })
    .then(function (body) {
      if (!body) throw new Error("服务无响应或响应格式异常");
      if (body.code !== "OK") throw new Error(body.message || "取数失败");
      return body.data;
    });
}

/** @param {string} level @param {string} msg */
function alertBox(level, msg) {
  var box = el("financeAlert");
  box.className = "alert alert--" + level;
  box.textContent = msg;
  box.hidden = false;
}
function hideAlert() {
  el("financeAlert").hidden = true;
  el("financeAlert").textContent = "";
}

/**
 * 构造单张财务图的 ECharts option（纯函数，可单测）。
 *
 * 三种形态：
 *   ``line``     —— 全部折线，单轴（都是百分比）
 *   ``bar``      —— 全部柱状（亿元 / 元）
 *   ``bar_line`` —— 柱（左轴，亿元）+ 折线（右轴，%）
 *
 * @param {FinChart} chart
 * @param {FinPeriod[]} periods
 * @returns {object}
 */
export function buildFinanceOption(chart, periods) {
  var categories = periods.map(function (p) { return p.reportName || p.reportDate; });
  /** @type {any[]} */
  var series = [];
  var hasLine = chart.lines.length > 0;
  var hasBar = chart.bars.length > 0;

  chart.bars.forEach(function (s, i) {
    series.push({
      name: s.label,
      type: "bar",
      yAxisIndex: 0,
      barMaxWidth: 22,
      itemStyle: { color: CHART_COLORS[i % CHART_COLORS.length], borderRadius: [3, 3, 0, 0] },
      emphasis: { focus: "series" },
      data: s.values.map(function (v) { return num(v); })
    });
  });
  chart.lines.forEach(function (s, i) {
    series.push({
      name: s.label,
      type: "line",
      yAxisIndex: hasBar && hasLine ? 1 : 0,
      smooth: false,
      symbol: "circle",
      symbolSize: 5,
      lineStyle: { width: 1.8, color: CHART_COLORS[(chart.bars.length + i) % CHART_COLORS.length] },
      itemStyle: { color: CHART_COLORS[(chart.bars.length + i) % CHART_COLORS.length] },
      emphasis: { focus: "series" },
      data: s.values.map(function (v) { return num(v); })
    });
  });

  var barUnit = chart.bars.length ? chart.bars[0].unitLabel : "";
  var lineUnit = chart.lines.length ? chart.lines[0].unitLabel : "";

  /** @type {any[]} */
  var yAxis = [{
    type: "value", scale: true,
    name: hasBar ? barUnit : lineUnit,
    nameTextStyle: { fontSize: 10, color: "#6b7686" },
    axisLabel: { fontSize: 10 },
    splitLine: { lineStyle: { color: "#edf1f6", type: "dashed" } }
  }];
  if (hasBar && hasLine) {
    yAxis.push({
      type: "value", scale: true, name: lineUnit,
      nameTextStyle: { fontSize: 10, color: "#6b7686" },
      axisLabel: { fontSize: 10 },
      splitLine: { show: false }
    });
  }

  return {
    animation: false,
    grid: { left: 52, right: hasBar && hasLine ? 52 : 20, top: 40, bottom: 54 },
    legend: { top: 4, left: "center", type: "scroll", itemWidth: 16, itemHeight: 8, textStyle: { fontSize: 10.5 } },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      /** @param {any} params */
      formatter: function (params) {
        var list = Array.isArray(params) ? params : [params];
        var html = '<div style="font-weight:700;margin-bottom:4px">'
          + esc(list[0] ? list[0].axisValueLabel || list[0].name : "") + "</div>";
        list.forEach(function (p) {
          var value = p.value;
          html += '<div style="display:flex;justify-content:space-between;gap:18px">'
            + '<span><span style="display:inline-block;width:8px;height:8px;border-radius:2px;background:'
            + esc(p.color || "#888") + ';margin-right:6px"></span>' + esc(p.seriesName) + "</span>"
            + "<span>" + (value === null || value === undefined ? "—" : Number(value).toFixed(2)) + "</span></div>";
        });
        return html;
      }
    },
    xAxis: {
      type: "category",
      data: categories,
      axisLabel: { fontSize: 10, rotate: periods.length > 8 ? 45 : 0, interval: 0 },
      axisTick: { show: false }
    },
    yAxis: yAxis,
    series: series
  };
}

/**
 * 渲染指标明细表（指标为行、报告期为列，时间从新到旧）。
 * 用户最关心的是最新数据：表格第一列必须是最近一期。
 * 图表仍按旧 → 新画（时间序列习惯），只有表格倒序；这里用副本，
 * 不能反过来修改 payload.periods / m.values，否则图表会跟着变。
 * @param {FinPayload} payload
 * @returns {string}
 */
export function financeTable(payload) {
  var periods = payload.periods.slice().reverse();
  var head = periods.map(function (p) {
    return "<th>" + esc(p.reportName || p.reportDate) + "</th>";
  }).join("");
  var rows = payload.metrics.map(function (m) {
    var values = m.values.slice().reverse();
    var cells = values.map(function (v) {
      var cls = m.unit === "pct" || m.unit === "yuan" ? tone(v) : "is-muted";
      return '<td class="' + cls + '">' + show(v) + "</td>";
    }).join("");
    var label = esc(m.label) + (m.unitLabel ? ' <span class="is-muted">(' + esc(m.unitLabel) + ")</span>" : "");
    return "<tr><td>" + label + "</td>" + cells + "</tr>";
  }).join("");
  return '<table class="fin-table"><caption>财务指标明细（按报告期，新 → 旧）</caption>'
    + "<thead><tr><th>指标</th>" + head + "</tr></thead><tbody>" + rows + "</tbody></table>";
}

/** @param {FinPayload} payload */
function renderMeta(payload) {
  var m = payload.meta;
  var box = el("financeMeta");
  box.hidden = false;
  var lines = [
    "<b>" + esc(m.name) + "</b>（" + esc(m.code) + "）"
      + ' <span class="fin-tag">' + esc(m.templateLabel) + "</span>"
      + (m.orgType && m.orgType !== m.templateLabel ? " 上游行业类型：" + esc(m.orgType) : ""),
    "本期重点：" + esc(m.focus),
    "最新报告期 <b>" + esc(m.latestReport) + "</b>"
      + (m.latestNoticeDate ? " · 公告日 " + esc(m.latestNoticeDate) : "")
      + " · 共 " + m.periods + " 期"
      + (m.fromCache ? " · 本地缓存（切换期数不再访问上游）" : " · 本次回源"),
    "数据源：" + esc(m.source) + " · 数据取数时间 " + esc((m.updatedAt || "").replace("T", " "))
  ];
  if (m.warnings && m.warnings.length) {
    lines.push("提示：" + esc(m.warnings.join("；")));
  }
  box.innerHTML = lines.join("<br>");
}

/** @param {FinPayload} payload */
function renderCharts(payload) {
  var box = el("financeCharts");
  box.hidden = false;
  box.innerHTML = payload.charts.map(function (c, i) {
    return '<section class="fin-chart-card">'
      + '<h3 class="fin-chart-title">' + esc(c.title) + "</h3>"
      + (c.note ? '<p class="fin-chart-note">' + esc(c.note) + "</p>" : "")
      + '<div class="fin-chart" id="finChart' + i + '"></div></section>';
  }).join("");

  // 旧实例先销毁，避免切换标的时残留
  state.charts.forEach(function (inst) { if (inst) inst.dispose(); });
  state.charts = [];
  payload.charts.forEach(function (c, i) {
    var node = el("finChart" + i);
    var inst = /** @type {any} */ (window).echarts.init(node, null, { renderer: "canvas" });
    inst.setOption(buildFinanceOption(c, payload.periods), true);
    state.charts.push(inst);
  });
}

/** 视图可见时重算图表尺寸（从 hidden 恢复后必须调用）。 */
export function resizeFinanceCharts() {
  if (el("viewFinance").hidden) return;
  state.charts.forEach(function (inst) { if (inst) inst.resize(); });
}

/** @param {FinPayload} payload */
function renderResult(payload) {
  el("financeEmpty").hidden = true;
  renderMeta(payload);
  renderCharts(payload);
  var wrap = el("financeTableWrap");
  wrap.hidden = false;
  wrap.innerHTML = financeTable(payload);
  el("financeDisclaimer").textContent = payload.disclaimer;
}

function clearResult() {
  el("financeMeta").hidden = true;
  el("financeCharts").hidden = true;
  el("financeCharts").innerHTML = "";
  el("financeTableWrap").hidden = true;
  el("financeTableWrap").innerHTML = "";
  state.charts.forEach(function (inst) { if (inst) inst.dispose(); });
  state.charts = [];
  el("financeEmpty").hidden = false;
}

/**
 * 顶部 Tab 切到「财报数据」、或用户换了标的后调用。
 * @param {{market:string, code:string, name:string}|null} stock
 */
export function showFinanceView(stock) {
  state.stock = stock ? { market: stock.market, code: stock.code, name: stock.name } : null;
  var box = el("financeStock");
  if (!stock) {
    box.textContent = "尚未选择，请先在「股价 / PE / PB 绘图」里搜索并点选一只股票";
    clearResult();
    hideAlert();
    return;
  }
  box.innerHTML = esc(stock.name) + '<span class="fin-code">' + esc(stock.code)
    + " · " + esc(stock.market === "HK" ? "港股" : "A股") + "</span>";
  load(false);
  resizeFinanceCharts();
}

/** @param {boolean} force */
function load(force) {
  if (!state.stock) return;
  var seq = ++state.seq;
  var btn = /** @type {HTMLButtonElement} */ (el("financeReloadBtn"));
  btn.disabled = true;
  btn.textContent = "取数中…";
  hideAlert();
  fetchFinance(state.stock, force)
    .then(function (data) {
      if (seq !== state.seq) return;
      renderResult(/** @type {FinPayload} */ (data));
    })
    .catch(function (err) {
      if (seq !== state.seq) return;
      clearResult();
      alertBox("error", (err && err.message ? err.message : String(err)));
    })
    .finally(function () {
      if (seq !== state.seq) return;
      btn.disabled = false;
      btn.textContent = "重新取数";
    });
}

export function initFinanceView() {
  Array.from(el("financePeriods").querySelectorAll("[data-periods]")).forEach(function (b) {
    b.addEventListener("click", function () {
      state.periods = Number(b.getAttribute("data-periods"));
      Array.from(el("financePeriods").querySelectorAll("[data-periods]")).forEach(function (x) {
        x.classList.toggle("is-active", x === b);
      });
      if (state.stock) load(false);
    });
  });
  el("financeReloadBtn").addEventListener("click", function () { load(true); });
  window.addEventListener("resize", resizeFinanceCharts);
}
