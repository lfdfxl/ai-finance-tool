/* ===========================================================================
   模拟定投视图：方案编辑 -> 回测请求 -> 对比表与图表
   作者: WorkBuddy  创建/更新时间: 2026-11-08

   刻意自包含：从 #fundSelected 读取当前选中的基金代码，不 import fund/view.js，
   避免与「fund/view.js 引用 resizeDcaCharts」形成循环依赖。
   =========================================================================== */

import {
  ALL_FREQUENCIES, DIVIDEND_MODES, FREQUENCIES, INDEXES, INTENSITIES,
  MA_WINDOWS, MAX_PLANS, QUICK_YEARS, STRATEGIES, TEXT, WEEKDAYS, perYearOf, quickRange
} from "./constants.js";
import { buildBarOption, buildCurveOption } from "./option.js";
import { validateDcaPayload } from "./validate.js";

/** @typedef {import("../types.js").DcaPayload} DcaPayload */
/** @typedef {import("../types.js").DcaPlanDraft} DcaPlanDraft */
/** @typedef {import("../types.js").DcaPlanRequest} DcaPlanRequest */

/**
 * 定投视图状态。
 *
 * @typedef {object} DcaState
 * @property {DcaPlanDraft[]} plans 方案编辑态
 * @property {number} seq 请求序号（丢弃过期响应）
 * @property {EChartsInstance|null} curveChart 持仓市值曲线
 * @property {EChartsInstance|null} barChart 收益对比柱状图
 */

/** @type {DcaState} */
var state = {
  plans: [],
  seq: 0,
  curveChart: null,
  barChart: null
};

/**
 * 按 id 取元素，取不到直接抛（fail fast）。
 *
 * @param {string} id 元素 id
 * @returns {HTMLElement} 对应元素
 * @throws {Error} 页面缺少该 id 的元素
 */
function el(id) {
  var node = document.getElementById(id);
  if (!node) throw new Error("页面缺少必需的 DOM 元素：#" + id);
  return node;
}

/**
 * 按 id 取表单控件（input / select 通用，两者都有 .value）。
 *
 * @param {string} id 元素 id
 * @returns {HTMLInputElement|HTMLSelectElement} 控件
 */
function field(id) {
  return /** @type {HTMLInputElement|HTMLSelectElement} */ (el(id));
}

/**
 * @param {string} id 元素 id
 * @returns {HTMLButtonElement} 按钮
 */
function button(id) {
  return /** @type {HTMLButtonElement} */ (el(id));
}

/**
 * @param {unknown} v 原始值
 * @returns {string} 转义后的文本
 */
function esc(v) {
  return String(v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

/** @returns {string} 当前选中基金代码（未选为空串） */
function selectedFundCode() {
  var span = el("fundSelected").querySelector(".fund-code");
  return span ? (span.textContent || "").trim() : "";
}

/** 同步快捷年限按钮高亮；years=null 表示用户手动改了日期，全部取消高亮。
 *  @param {number|null} years */
function markQuickYears(years) {
  Array.from(el("dcaQuickYears").querySelectorAll("[data-dca-years]")).forEach(function (b) {
    b.classList.toggle("is-active", Number(b.getAttribute("data-dca-years")) === years);
  });
}

/**
 * 起止日期或预算变化后，按同一个年度预算重算各方案的每期金额。
 * 区间变长时「期初一次性买入」的总额要同步放大，否则跨区间不可比。
 */
function refreshBudgetPlans() {
  var budget = Number(field("dcaBudget").value) || 24000;
  FREQUENCIES.forEach(function (f) {
    var p = state.plans.find(function (x) {
      return x.frequency === f.value && x.strategy === "FIXED" && x.dividendMode === "REINVEST";
    });
    if (p) p.baseAmount = Math.max(10, Math.round(budget / perYearOf(f.value) / 10) * 10);
  });
  var years = Math.max(1, (new Date(field("dcaEnd").value).getTime()
    - new Date(field("dcaStart").value).getTime()) / (365.25 * 86400000));
  state.plans.forEach(function (p) {
    if (p.frequency === "LUMP_SUM") {
      p.baseAmount = Math.max(100, Math.round(budget * years / 100) * 100);
    }
    if (p.frequency === "MONTHLY" && p.dividendMode === "CASH") {
      p.baseAmount = Math.max(10, Math.round(budget / 12 / 10) * 10);
    }
  });
}

/** 点快捷年限：一键设好区间；已选基金时顺手跑一次回测，少点一次「开始回测」。
 *  @param {number} years */
function applyQuickRange(years) {
  var r = quickRange(years);
  field("dcaStart").value = r.start;
  field("dcaEnd").value = r.end;
  markQuickYears(years);
  refreshBudgetPlans();
  renderPlans();
  if (/^\d{6}$/.test(selectedFundCode())) run();
}

/**
 * @param {string} level alert-- 后面的级别
 * @param {string} msg 文案
 */
function showAlert(level, msg) {
  var bar = el("dcaAlert");
  bar.className = "alert alert--" + level;
  bar.textContent = msg;
  bar.hidden = false;
}
function hideAlert() {
  el("dcaAlert").hidden = true;
  el("dcaAlert").textContent = "";
}

/**
 * @param {ReadonlyArray<{value: string|number, label: string}>} list 选项
 * @param {string|number|undefined} selected 当前值
 * @returns {string} option 片段
 */
function options(list, selected) {
  return list.map(function (o) {
    return '<option value="' + esc(o.value) + '"' + (String(o.value) === String(selected) ? " selected" : "")
      + ">" + esc(o.label) + "</option>";
  }).join("");
}

/** @param {DcaPlanDraft} plan 方案 */
function timingOptions(plan) {
  if (plan.frequency === "WEEKLY" || plan.frequency === "BIWEEKLY") {
    return options(WEEKDAYS, plan.weekday);
  }
  if (plan.frequency === "MONTHLY") {
    var out = [];
    for (var d = 1; d <= 28; d++) out.push({ value: d, label: d + " 号" });
    return options(out, plan.dayOfMonth);
  }
  if (plan.frequency === "LUMP_SUM") return '<option value="0">期初第一个交易日</option>';
  return '<option value="0">每个交易日</option>';
}

/** @param {DcaPlanDraft} plan 方案 */
function timingLabel(plan) {
  if (plan.frequency === "WEEKLY" || plan.frequency === "BIWEEKLY") return TEXT.weekdayLabel;
  if (plan.frequency === "MONTHLY") return TEXT.domLabel;
  if (plan.frequency === "LUMP_SUM") return TEXT.lumpSumTiming;
  return TEXT.dailyTiming;
}

let planCounter = 0;
function nextId() { planCounter += 1; return "plan-" + planCounter; }

/**
 * @param {Partial<DcaPlanDraft>} [overrides] 覆盖字段
 * @returns {DcaPlanDraft} 新方案
 */
function defaultPlan(overrides) {
  var budget = Number(field("dcaBudget").value) || 24000;
  var monthly = Math.max(10, Math.round(budget / 12 / 10) * 10);
  /** @type {DcaPlanDraft} */
  var base = {
    id: nextId(), frequency: "MONTHLY", strategy: "FIXED",
    baseAmount: monthly, weekday: 2, dayOfMonth: 5,
    indexCode: "HS300", maWindow: 250, intensity: "1.0",
    dividendMode: "REINVEST"
  };
  return Object.assign(base, overrides || {});
}

function applyPreset() {
  var budget = Number(field("dcaBudget").value) || 24000;
  var monthly = Math.max(10, Math.round(budget / 12 / 10) * 10);
  var start = new Date(field("dcaStart").value);
  var end = new Date(field("dcaEnd").value);
  var years = Math.max(1, (end.getTime() - start.getTime()) / (365.25 * 86400000));
  var lump = Math.max(100, Math.round(budget * years / 100) * 100);

  state.plans = FREQUENCIES.map(function (f) {
    return defaultPlan({
      id: "preset-" + f.value,
      frequency: f.value,
      strategy: "FIXED",
      baseAmount: Math.max(10, Math.round(budget / f.perYear / 10) * 10)
    });
  });
  state.plans.push(defaultPlan({
    id: "preset-cash", frequency: "MONTHLY", dividendMode: "CASH", baseAmount: monthly
  }));
  state.plans.push(defaultPlan({
    id: "preset-lump", frequency: "LUMP_SUM", baseAmount: lump
  }));
  state.plans.push(defaultPlan({
    id: "preset-drawdown", frequency: "MONTHLY", strategy: "DRAWDOWN", baseAmount: monthly
  }));
  renderPlans();
}

function renderPlans() {
  el("dcaPlans").innerHTML = state.plans.map(function (p) {
    var smart = p.strategy !== "FIXED";
    var indexDisabled = p.strategy !== "MA_INDEX" ? " disabled" : "";
    var maDisabled = !smart ? " disabled" : "";
    return '<div class="dca-plan" data-id="' + esc(p.id) + '">'
      + '<label>频率<select data-field="frequency">' + options(ALL_FREQUENCIES, p.frequency) + "</select></label>"
      + "<label>" + esc(timingLabel(p)) + '<select data-field="timing"' + (p.frequency === "DAILY" || p.frequency === "LUMP_SUM" ? " disabled" : "") + ">"
      + timingOptions(p) + "</select></label>"
      + '<label>扣款策略<select data-field="strategy">' + options(STRATEGIES, p.strategy) + "</select></label>"
      + '<label>参考指数<select data-field="indexCode"' + indexDisabled + ">" + options(INDEXES, p.indexCode) + "</select></label>"
      + '<label>均线周期<select data-field="maWindow"' + maDisabled + ">" + options(MA_WINDOWS, p.maWindow) + "</select></label>"
      + '<label>档位强度<select data-field="intensity"' + maDisabled + ">" + options(INTENSITIES, p.intensity) + "</select></label>"
      + '<label>分红方式<select data-field="dividendMode">' + options(DIVIDEND_MODES, p.dividendMode) + "</select></label>"
      + '<label>每期金额（元）<input data-field="baseAmount" type="number" min="10" step="10" value="' + esc(p.baseAmount) + '" /></label>'
      + '<button class="dca-plan-del" data-del="' + esc(p.id) + '" type="button" title="删除该方案">×</button>'
      + "</div>";
  }).join("");

  Array.from(el("dcaPlans").querySelectorAll(".dca-plan")).forEach(function (row) {
    var id = row.getAttribute("data-id");
    // 用 const：闭包里引用 var 会让 tsc 认为它可能被改写而丢失收窄
    const plan = state.plans.find(function (p) { return p.id === id; });
    if (!plan) return;
    Array.from(row.querySelectorAll("[data-field]")).forEach(function (node) {
      var control = /** @type {HTMLInputElement|HTMLSelectElement} */ (node);
      var key = control.getAttribute("data-field");
      control.addEventListener("change", function () {
        applyField(plan, key, control.value);
        if (key === "frequency" || key === "strategy") renderPlans();
      });
      if (control.tagName === "INPUT") {
        control.addEventListener("input", function () { applyField(plan, key, control.value); });
      }
    });
    var del = row.querySelector("[data-del]");
    if (del) del.addEventListener("click", function () {
      state.plans = state.plans.filter(function (p) { return p.id !== id; });
      renderPlans();
    });
  });
}

/**
 * 把表单改动写回方案。field 是 HTML 上的 data-field，不是 DcaPlanDraft 的键名，
 * 因此这里显式分支处理，其余走索引赋值。
 *
 * @param {DcaPlanDraft} plan 方案
 * @param {string|null} field 字段名
 * @param {string} value 控件值
 */
function applyField(plan, field, value) {
  if (field === "timing") {
    if (plan.frequency === "MONTHLY") plan.dayOfMonth = Number(value);
    else plan.weekday = Number(value);
    return;
  }
  if (field === "baseAmount") plan.baseAmount = Math.max(10, Number(value) || 10);
  else if (field === "maWindow") plan.maWindow = Number(value);
  else if (field) {
    /** @type {Record<string, unknown>} */
    var bag = plan;
    bag[field] = value;
  }
}

/** @returns {DcaPlanRequest[]} 提交给回测接口的方案 */
function collectPlans() {
  return state.plans.map(function (p) {
    return {
      id: p.id, frequency: p.frequency, strategy: p.strategy,
      baseAmount: Number(p.baseAmount) || 10,
      weekday: Number(p.weekday), dayOfMonth: Number(p.dayOfMonth),
      indexCode: p.indexCode, maWindow: Number(p.maWindow),
      intensity: p.intensity, dividendMode: p.dividendMode
    };
  });
}

/**
 * @param {string} path 接口路径
 * @param {unknown} payload 请求体
 * @returns {Promise<any>} data 段
 */
function apiPost(path, payload) {
  return fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(payload)
  }).then(function (res) { return res.json().catch(function () { return null; }); })
    .then(function (body) {
      if (!body) throw new Error("服务无响应或响应格式异常");
      if (body.code !== "OK") throw new Error(body.message || "请求失败");
      return body.data;
    });
}

/**
 * @param {unknown} v 数值字符串
 * @returns {string} CSS 类名（涨红跌绿）
 */
function tone(v) {
  var n = Number(v);
  if (!Number.isFinite(n) || n === 0) return "is-muted";
  return n > 0 ? "is-up" : "is-down";
}

/** @param {DcaPayload} payload 回测结果 */
function renderTable(payload) {
  var head = ["方案", "累计投入", "期末市值", "总收益", "收益率", "年化 XIRR", "最大回撤", "期数", "单期金额", "分红现金", "多起点均值", "跑赢定额"];
  var rows = payload.plans.map(function (p) {
    var rb = payload.robust[p.id];
    return "<tr" + (p.id === payload.comparison.bestPlanId ? ' class="is-best"' : "") + ">"
      + "<td>" + esc(p.label) + "</td>"
      + "<td>" + esc(p.invested) + "</td>"
      + "<td>" + esc(p.finalValue) + "</td>"
      + '<td class="' + tone(p.profit) + '">' + esc(p.profit) + "</td>"
      + '<td class="' + tone(p.returnRate) + '">' + esc(p.returnRate) + "%</td>"
      + '<td class="' + tone(p.annualized) + '">' + (p.annualized === null ? "—" : esc(p.annualized) + "%") + "</td>"
      + "<td>" + esc(p.maxDrawdown) + "%</td>"
      + "<td>" + esc(p.contributions) + "</td>"
      + "<td>" + esc(p.minAmount) + "~" + esc(p.maxAmount) + "</td>"
      + "<td>" + esc(p.dividendCash) + "</td>"
      + "<td>" + (rb ? esc(rb.avgReturnRate) + "%" : "—") + "</td>"
      + "<td>" + (rb && rb.winRateVsFixed !== null ? esc(rb.winRateVsFixed) + "%" : "—") + "</td>"
      + "</tr>";
  }).join("");
  el("dcaTableWrap").innerHTML = '<table class="dca-table"><thead><tr>'
    + head.map(function (h) { return "<th>" + esc(h) + "</th>"; }).join("")
    + "</tr></thead><tbody>" + rows + "</tbody></table>";
}

/**
 * 初始化两张图（已建则复用），返回实例。
 *
 * @returns {{curve: EChartsInstance, bar: EChartsInstance}} 图表实例
 */
function ensureCharts() {
  if (!state.curveChart) state.curveChart = echarts.init(el("dcaCurveChart"), null, { renderer: "canvas" });
  if (!state.barChart) state.barChart = echarts.init(el("dcaBarChart"), null, { renderer: "canvas" });
  window.addEventListener("resize", resizeDcaCharts);
  return {
    curve: /** @type {EChartsInstance} */ (state.curveChart),
    bar: /** @type {EChartsInstance} */ (state.barChart)
  };
}

/** 基金 Tab 切回可见时调用：容器从 display:none 恢复后必须重算尺寸。 */
export function resizeDcaCharts() {
  if (el("viewFund").hidden) return;
  if (state.curveChart) state.curveChart.resize();
  if (state.barChart) state.barChart.resize();
}

/**
 * @param {unknown} v 原始值
 * @param {string} [suffix] 单位后缀
 * @returns {string} 展示文本（缺失为「—」，不补 0）
 */
function dash(v, suffix) {
  return v === null || v === undefined || v === "" ? "—" : esc(v) + (suffix || "");
}

/** @param {DcaPayload} payload 回测结果 */
function renderState(payload) {
  var s = payload.assetState;
  var box = el("dcaState");
  if (!s) { box.hidden = true; return; }
  box.hidden = false;
  box.className = "dca-state" + (s.trendLike ? " is-trend" : "");
  /** @type {Array<[string, string|null, string]>} */
  var items = [
    ["最新复权净值", s.latestNav, ""],
    ["距历史高点回撤", s.currentDrawdown, "%"],
    ["相对 250 日均线", s.aboveMa250, "%"],
    ["近 1 年", s.return1y, "%"],
    ["近 3 年", s.return3y, "%"],
    ["近 1 年年化波动", s.volatility1y, "%"]
  ];
  box.innerHTML = "<h3>资产状态（描述性指标，不是估值判断）</h3>"
    + '<div class="dca-state-grid">' + items.map(function (it) {
      return "<span>" + esc(it[0]) + "：" + dash(it[1], it[2]) + "</span>";
    }).join("") + "</div>"
    + "<p style='margin:7px 0 0'>" + esc(s.hint) + "</p>";
}

/** @param {DcaPayload} payload 回测结果 */
function renderBenchmark(payload) {
  var b = payload.benchmark;
  var box = el("dcaBenchmark");
  if (!b) { box.hidden = true; return; }
  box.hidden = false;
  box.innerHTML = "<b>机会成本基准</b>：同样扣款若按 "
    + esc(String(Number(b.annualRate) * 100)) + "% 年化假设持有现金，期末约 "
    + esc(b.finalValue) + " 元（投入 " + esc(b.invested) + " 元，收益率 " + esc(b.returnRate)
    + "%）。" + esc(b.note);
}

/** @param {DcaPayload} payload 回测结果 */
function renderResult(payload) {
  el("dcaResult").hidden = false;
  renderState(payload);
  renderBenchmark(payload);
  el("dcaConclusion").innerHTML = "<b>" + esc(TEXT.conclusionTitle) + "：</b>" + esc(payload.comparison.note);
  renderTable(payload);
  var charts = ensureCharts();
  charts.curve.setOption(buildCurveOption(payload), { notMerge: true });
  charts.bar.setOption(buildBarOption(payload), { notMerge: true });
  resizeDcaCharts();

  var m = payload.meta;
  var parts = [
    "回测区间 " + m.start + " ~ " + m.end + "，共 " + m.tradeDays + " 个净值日；计价序列 " + m.navField,
    m.scheduleRule,
    m.rateRule,
    "智能策略参考指数来源：" + m.indexSource
  ];
  if (m.warnings.length) parts.push("提示：" + m.warnings.join("；"));
  parts.push(payload.disclaimer || payload.comparison.disclaimer || TEXT.disclaimer);
  el("dcaFoot").textContent = parts.join("。");
}

function run() {
  var code = selectedFundCode();
  if (!/^\d{6}$/.test(code)) { showAlert("info", TEXT.needFund); return; }
  var plans = collectPlans();
  if (!plans.length) { showAlert("warn", TEXT.needPlans); return; }
  var start = field("dcaStart").value;
  var end = field("dcaEnd").value;
  if (!start || !end || start >= end) { showAlert("warn", "请选择合法的回测起止日期"); return; }

  var seq = ++state.seq;
  hideAlert();
  button("dcaRunBtn").disabled = true;
  button("dcaRunBtn").textContent = "回测中…";
  apiPost("/api/v1/funds/" + encodeURIComponent(code) + "/dca-backtest", {
    start: start, end: end, plans: plans, robust: true
  }).then(function (data) {
    if (seq !== state.seq) return;
    renderResult(validateDcaPayload(data));
  }).catch(function (err) {
    if (seq !== state.seq) return;
    showAlert("error", "回测失败：" + (err && err.message ? err.message : String(err)));
  }).finally(function () {
    if (seq !== state.seq) return;
    button("dcaRunBtn").disabled = false;
    button("dcaRunBtn").textContent = "开始回测";
  });
}

/** 供外部（点选搜索结果后）直接触发一次回测。 */
export function runDca() {
  return run();
}

export function initDcaView() {
  // 默认「近 5 年」，与快捷按钮高亮保持一致
  var initial = quickRange(5);
  field("dcaStart").value = initial.start;
  field("dcaEnd").value = initial.end;
  markQuickYears(5);

  applyPreset();

  QUICK_YEARS.forEach(function (years) {
    var b = el("dcaQuickYears").querySelector('[data-dca-years="' + years + '"]');
    if (!b) throw new Error("页面缺少快捷年限按钮：" + years + " 年");
    b.addEventListener("click", function () { applyQuickRange(years); });
  });
  // 手动改日期后取消快捷高亮，但仍保持金额与区间可比
  [field("dcaStart"), field("dcaEnd")].forEach(function (input) {
    input.addEventListener("change", function () {
      markQuickYears(null);
      refreshBudgetPlans();
      renderPlans();
    });
  });

  el("dcaPresetBtn").addEventListener("click", applyPreset);
  el("dcaAddBtn").addEventListener("click", function () {
    if (state.plans.length >= MAX_PLANS) { showAlert("warn", "最多同时对比 " + MAX_PLANS + " 个方案"); return; }
    var rotating = ["MA_INDEX", "DRAWDOWN", "FIXED", "MA_NAV"];
    var pick = rotating[state.plans.length % rotating.length] || "FIXED";
    state.plans.push(defaultPlan({ strategy: pick }));
    renderPlans();
  });
  field("dcaBudget").addEventListener("change", function () {
    refreshBudgetPlans();
    renderPlans();
  });
  el("dcaRunBtn").addEventListener("click", run);
}
