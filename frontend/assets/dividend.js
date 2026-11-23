/* ===========================================================================
   股息率 / 股债利差视图
   作者: WorkBuddy  创建/更新时间: 2026-11-15

   数据来自 /stocks/{market}/{code}/dividend-yield：
     股息率（滚动 12 个月税前分红 / 不复权价）、国债 2/5/10/30 年、SHIBOR、利差。
   前端只做展示与坐标换算，**不重算任何比率**。
   =========================================================================== */

const API = "/api/v1";

/** @typedef {{date: string, value: string|null}} DivPoint */
/** @typedef {{key: string, label: string, unit: string, points: DivPoint[]}} DivLine */
/** @typedef {{code: string, name: string, market: string, start: string, end: string, tradeDays: number,
 *   tenor: string, tenorLabel: string, exDividendCount: number, latestExDate: string|null,
 *   ttmDividendPerShare: string|null, priceSource: string, sources: Record<string, string>,
 *   warnings: string[]}} DivMeta */
/** @typedef {{date: string|null, dividendYield: string|null, price: string|null, treasury: string|null,
 *   treasuryTenor: string, spread: string|null, yieldPercentile: string|null,
 *   spreadPercentile: string|null, shiborOn: string|null, shibor1W: string|null}} DivSnapshot */
/** @typedef {{yieldAverage: string|null, yieldMin: string|null, yieldMax: string|null,
 *   spreadAverage: string|null, spreadMin: string|null, spreadMax: string|null}} DivSummary */
/** @typedef {object} DivPayload
 * @property {DivMeta} meta
 * @property {DivLine} price
 * @property {DivLine} dividendYield
 * @property {DivLine[]} rates
 * @property {DivLine} spread
 * @property {DivSnapshot} snapshot
 * @property {DivSummary} summary
 * @property {string} disclaimer
 */

/** @type {{stock: any, years: number, seq: number, main: any, spreadChart: any}} */
var state = { stock: null, years: 3, seq: 0, main: null, spreadChart: null };

/** @param {string} id @returns {HTMLElement} */
function el(id) {
  var node = document.getElementById(id);
  if (!node) throw new Error("页面缺少必需的 DOM 元素：#" + id);
  return node;
}
/** @param {unknown} v @returns {string} */
function esc(v) {
  return String(v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
/** @param {unknown} v @returns {number|null} */
function num(v) {
  if (v === null || v === undefined || v === "") return null;
  var x = Number(v);
  return Number.isFinite(x) ? x : null;
}
/** @param {string|null|undefined} v @param {string} [suffix] @returns {string} */
function show(v, suffix) {
  return v === null || v === undefined || v === "" ? "—" : esc(v) + (suffix || "");
}
/** @param {unknown} v @returns {string} */
function tone(v) {
  var x = num(v);
  if (x === null || x === 0) return "is-muted";
  return x > 0 ? "is-up" : "is-down";
}

/** 把一条序列转成 [日期, 数值] 数组；null 保留为 null（断线，不补 0）。
 *  @param {DivLine} line
 */
function toPairs(line) {
  return line.points.map(function (p) { return [p.date, num(p.value)]; });
}

/**
 * 主图 option：股息率 + 国债（左轴 %）、股价（右轴 元）。
 * @param {DivPayload} payload
 * @param {string} rateKey
 * @returns {object}
 */
export function buildMainOption(payload, rateKey) {
  var rate = payload.rates.filter(function (r) { return r.key === rateKey; })[0] || null;
  /** @type {any[]} */
  var series = [
    {
      name: "股息率", type: "line", yAxisIndex: 0, showSymbol: false, sampling: "lttb",
      lineStyle: { width: 2.2, color: "#c0392b" }, itemStyle: { color: "#c0392b" },
      emphasis: { focus: "series" }, data: toPairs(payload.dividendYield)
    }
  ];
  if (rate) {
    series.push({
      name: rate.label, type: "line", yAxisIndex: 0, showSymbol: false, sampling: "lttb",
      lineStyle: { width: 1.8, color: "#2563eb" }, itemStyle: { color: "#2563eb" },
      emphasis: { focus: "series" }, data: toPairs(rate)
    });
  }
  series.push({
    name: "股价", type: "line", yAxisIndex: 1, showSymbol: false, sampling: "lttb",
    lineStyle: { width: 1, color: "#9aa6b5", opacity: 0.9 },
    itemStyle: { color: "#9aa6b5" },
    areaStyle: { color: "rgba(154,166,181,0.10)" },
    emphasis: { focus: "series" }, data: toPairs(payload.price)
  });

  return {
    animation: false,
    grid: { left: 56, right: 62, top: 44, bottom: 50 },
    legend: { top: 6, left: "center", type: "scroll", itemWidth: 16, itemHeight: 8, textStyle: { fontSize: 10.5 } },
    tooltip: {
      trigger: "axis",
      /** @param {any} params */
      formatter: function (params) {
        var list = Array.isArray(params) ? params : [params];
        var html = '<div style="font-weight:700;margin-bottom:4px">'
          + esc(list[0] ? list[0].axisValueLabel || list[0].name : "") + "</div>";
        list.forEach(function (p) {
          var v = p.value && Array.isArray(p.value) ? p.value[1] : p.value;
          var isPrice = p.seriesName === "股价";
          html += '<div style="display:flex;justify-content:space-between;gap:18px">'
            + '<span><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:'
            + esc(p.color || "#888") + ';margin-right:6px"></span>' + esc(p.seriesName) + "</span>"
            + "<span>" + (v === null || v === undefined ? "—" : (isPrice ? Number(v).toFixed(2) + " 元" : Number(v).toFixed(2) + "%"))
            + "</span></div>";
        });
        return html;
      }
    },
    xAxis: { type: "time", axisLabel: { fontSize: 10 }, splitLine: { show: false } },
    yAxis: [
      { type: "value", scale: true, name: "%", nameTextStyle: { fontSize: 10, color: "#6b7686" },
        axisLabel: { fontSize: 10, formatter: "{value}%" },
        splitLine: { lineStyle: { color: "#edf1f6", type: "dashed" } } },
      { type: "value", scale: true, name: "股价(元)", nameTextStyle: { fontSize: 10, color: "#6b7686" },
        axisLabel: { fontSize: 10 }, splitLine: { show: false } }
    ],
    series: series
  };
}

/**
 * 利差图 option：以 0 为界，正红负绿。
 * @param {DivPayload} payload
 * @returns {object}
 */
export function buildSpreadOption(payload) {
  return {
    animation: false,
    grid: { left: 58, right: 24, top: 30, bottom: 44 },
    tooltip: {
      trigger: "axis",
      /** @param {any} params */
      formatter: function (params) {
        var p = Array.isArray(params) ? params[0] : params;
        var v = p && p.value && Array.isArray(p.value) ? p.value[1] : null;
        return esc(p ? p.axisValueLabel || p.name : "") + "：" +
          (v === null || v === undefined ? "—" : Number(v).toFixed(2) + " pct");
      }
    },
    xAxis: { type: "time", axisLabel: { fontSize: 10 }, splitLine: { show: false } },
    yAxis: {
      type: "value", scale: true, name: "百分点",
      nameTextStyle: { fontSize: 10, color: "#6b7686" },
      axisLabel: { fontSize: 10 },
      splitLine: { lineStyle: { color: "#edf1f6", type: "dashed" } }
    },
    series: [{
      name: payload.spread.label, type: "line", showSymbol: false, sampling: "lttb",
      lineStyle: { width: 1.2, color: "#8a63d2" },
      areaStyle: { color: "rgba(138,99,210,0.12)" },
      markLine: {
        silent: true, symbol: "none",
        label: { show: true, formatter: "0", fontSize: 10, color: "#6b7686" },
        lineStyle: { color: "#c9d2dd", width: 1, type: "dashed" },
        data: [{ yAxis: 0 }]
      },
      data: toPairs(payload.spread)
    }]
  };
}

/** 快照卡 @param {DivPayload} p */
function renderSnapshot(p) {
  var s = p.snapshot;
  var items = [
    ["股息率", show(s.dividendYield, "%"), tone(s.dividendYield)],
    [p.meta.tenorLabel, show(s.treasury, "%"), "is-muted"],
    ["股债利差", show(s.spread, " pct"), tone(s.spread)],
    ["利差历史分位", show(s.spreadPercentile, "%"), "is-muted"],
    ["SHIBOR 隔夜", show(s.shiborOn, "%"), "is-muted"],
    ["SHIBOR 1周", show(s.shibor1W, "%"), "is-muted"]
  ];
  el("dividendSnapshot").innerHTML = items.map(function (it) {
    return '<div class="div-snap-item"><span class="div-snap-label">' + esc(it[0]) + "</span>"
      + '<strong class="div-snap-value ' + it[2] + '">' + it[1] + "</strong></div>";
  }).join("");
}

/** 利率对比表：各期限利率 vs 当前股息率 @param {DivPayload} p */
function renderTable(p) {
  var rows = p.rates.map(function (r) {
    var last = r.points[r.points.length - 1];
    var value = last ? num(last.value) : null;
    var y = num(p.snapshot.dividendYield);
    var diff = value === null || y === null ? null : y - value;
    return "<tr><td>" + esc(r.label) + "</td>"
      + "<td>" + show(last ? last.value : null, "%") + "</td>"
      + '<td class="' + tone(diff) + '">' + (diff === null ? "—" : diff.toFixed(2) + " pct") + "</td></tr>";
  }).join("");
  el("dividendTableWrap").innerHTML = '<table class="fin-table"><caption>最新利率对比（同一交易日）</caption>'
    + "<thead><tr><th>利率品种</th><th>最新值</th><th>股息率 − 该利率</th></tr></thead><tbody>"
    + rows + "</tbody></table>";
}

/** @param {DivPayload} p */
function renderMeta(p) {
  var m = p.meta;
  var lines = [
    "<b>" + esc(m.name) + "</b>（" + esc(m.code) + "）· 区间 " + esc(m.start) + " ~ " + esc(m.end)
      + " · " + m.tradeDays + " 个交易日",
    "每股税前分红（TTM）<b>" + show(m.ttmDividendPerShare) + " 元</b> · 区间内除息 " + m.exDividendCount
      + " 次" + (m.latestExDate ? " · 最近除息 " + esc(m.latestExDate) : ""),
    "区间统计：股息率均值 " + show(p.summary.yieldAverage, "%") + "（" + show(p.summary.yieldMin)
      + " ~ " + show(p.summary.yieldMax) + "）；利差均值 " + show(p.summary.spreadAverage, " pct")
      + "（" + show(p.summary.spreadMin) + " ~ " + show(p.summary.spreadMax) + "）"
  ];
  if (m.warnings && m.warnings.length) lines.push("提示：" + esc(m.warnings.join("；")));
  el("dividendMeta").innerHTML = lines.join("<br>");
}

/** @param {unknown} raw @returns {DivPayload} */
function normalize(raw) {
  var d = /** @type {Record<string, any>} */ (raw);
  return /** @type {DivPayload} */ ({
    meta: d.meta || {}, price: d.price, dividendYield: d.dividendYield,
    rates: Array.isArray(d.rates) ? d.rates : [], spread: d.spread,
    snapshot: d.snapshot || {}, summary: d.summary || {}, disclaimer: d.disclaimer || ""
  });
}

/** @param {DivPayload} p */
function render(p) {
  el("dividendEmpty").hidden = true;
  el("dividendResult").hidden = false;
  renderSnapshot(p);
  renderMeta(p);
  var tenor = /** @type {HTMLSelectElement} */ (el("dividendTenor")).value;
  if (!state.main) {
    state.main = /** @type {any} */ (window).echarts.init(el("dividendChart"), null, { renderer: "canvas" });
    state.spreadChart = /** @type {any} */ (window).echarts.init(el("dividendSpreadChart"), null, { renderer: "canvas" });
  }
  state.main.setOption(buildMainOption(p, tenor), { notMerge: true });
  state.spreadChart.setOption(buildSpreadOption(p), { notMerge: true });
  resizeDividendCharts();
  renderTable(p);
  el("dividendDisclaimer").textContent = p.disclaimer;
}

function clearAll() {
  el("dividendResult").hidden = true;
  el("dividendEmpty").hidden = false;
  if (state.main) { state.main.dispose(); state.main = null; }
  if (state.spreadChart) { state.spreadChart.dispose(); state.spreadChart = null; }
}

/** @param {string} level @param {string} msg */
function alertBox(level, msg) {
  var box = el("dividendAlert");
  box.className = "alert alert--" + level;
  box.textContent = msg;
  box.hidden = false;
}
function hideAlert() {
  el("dividendAlert").hidden = true;
  el("dividendAlert").textContent = "";
}

export function resizeDividendCharts() {
  if (el("viewDividend").hidden) return;
  if (state.main) state.main.resize();
  if (state.spreadChart) state.spreadChart.resize();
}

/** @param {{market:string,code:string,name:string}|null} stock */
export function showDividendView(stock) {
  state.stock = stock ? { market: stock.market, code: stock.code, name: stock.name } : null;
  var box = el("dividendStock");
  if (!stock) {
    box.textContent = "尚未选择，先在上方搜索并点选一只股票";
    clearAll();
    hideAlert();
    return;
  }
  box.innerHTML = esc(stock.name) + '<span class="fin-code">' + esc(stock.code) + " · "
    + esc(stock.market === "HK" ? "港股" : "A股") + "</span>";
  load();
}

function load() {
  if (!state.stock) return;
  var seq = ++state.seq;
  var btn = /** @type {HTMLButtonElement} */ (el("dividendRunBtn"));
  btn.disabled = true;
  // 首次查某只股票要回源它的历史日线与分红，实测 10~25 秒；
  // 之后走服务端缓存（分红 24 小时、利率 1 小时）只要几十毫秒。
  // 把这句话写在按钮上，用户至少知道在等什么、要等多久。
  btn.textContent = "取数中…（首次约 10~25 秒）";
  hideAlert();
  var qs = new URLSearchParams();
  qs.set("years", String(state.years));
  qs.set("tenor", /** @type {HTMLSelectElement} */ (el("dividendTenor")).value);
  var url = API + "/stocks/" + encodeURIComponent(state.stock.market) + "/"
    + encodeURIComponent(state.stock.code) + "/dividend-yield?" + qs.toString();
  fetch(url, { headers: { Accept: "application/json" } })
    .then(function (r) { return r.json().catch(function () { return null; }); })
    .then(function (body) {
      if (seq !== state.seq) return;
      if (!body) throw new Error("服务无响应");
      if (body.code !== "OK") throw new Error(body.message || "取数失败");
      render(normalize(body.data));
    })
    .catch(function (err) {
      if (seq !== state.seq) return;
      clearAll();
      alertBox("error", err && err.message ? err.message : String(err));
    })
    .finally(function () {
      if (seq !== state.seq) return;
      btn.disabled = false;
      btn.textContent = "查询";
    });
}

export function initDividendView() {
  Array.from(el("dividendYears").querySelectorAll("[data-years]")).forEach(function (b) {
    b.addEventListener("click", function () {
      state.years = Number(b.getAttribute("data-years"));
      Array.from(el("dividendYears").querySelectorAll("[data-years]")).forEach(function (x) {
        x.classList.toggle("is-active", x === b);
      });
      if (state.stock) load();
    });
  });
  el("dividendTenor").addEventListener("change", function () {
    if (state.stock) load();
  });
  el("dividendRunBtn").addEventListener("click", function () { load(); });
  window.addEventListener("resize", resizeDividendCharts);
}
