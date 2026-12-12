/* ===========================================================================
   AI金融数据工具 —— tooltip 内容构造
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: ./constants.js, ./metrics.js, ./types.js(仅类型)

   用途:
     构造悬停提示的 HTML。拆成纯函数以便单测 —— tooltip 是本次交互改动里
     规则最密集的一块(三值恒显、空值显示「—」、币种、口径), 靠肉眼看图很难
     回归, 必须能用断言守住。

   规则(需求约定):
     1. 无论当前激活哪个指标, 日期 / 股价 / PE / PB 四项**全部展示**;
     2. 空值(数据源缺失, 或按约定视为缺失的非正 PE)显示「—」, 不显示 0;
     3. 股价带币种; PE / PB 带口径但无单位;
     4. 额外附上当前激活指标的三条估值线数值, 便于对照。
   =========================================================================== */

import { BAND_COLOR, METRIC_ORDER, UI_COLOR } from "./constants.js";
import { formatFixed, toDecimalOrNull } from "./decimal.js";
import {
  bandLegendName,
  bandValue,
  curveHasValues,
  formatMetricValue,
  metricDecimals,
  metricTooltipLabel
} from "./metrics.js";

/**
 * @typedef {import("./types.js").MetricId} MetricId
 * @typedef {import("./types.js").ChartPoint} ChartPoint
 * @typedef {import("./types.js").BandSet} BandSet
 * @typedef {import("./types.js").ChartMeta} ChartMeta
 * @typedef {import("./types.js").MetricContext} MetricContext
 *
 * @typedef {object} TooltipRow
 * @property {string} label 左侧文案
 * @property {string} value 右侧数值(已格式化, 空值为「—」)
 * @property {string} [color] 左侧文案用的颜色
 */

/**
 * 指标展示顺序。tooltip 固定按 股价 / PE / PB 排列, 与激活指标无关。
 *
 * 直接复用 METRIC_ORDER: 它的含义就是「折线与图例的固定顺序」, tooltip 行序
 * 与之一致, 另立一份常量只会多一个可能走偏的真相来源。
 */

/**
 * HTML 转义。
 *
 * 提示框内容是直接拼 HTML 的, 而日期等字段来自服务端, 必须转义后再插入,
 * 否则一旦上游数据里带上 `<>` 就会破坏结构。
 *
 * @param {string} value 原始文本
 * @returns {string} 转义后的文本
 */
function esc(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * 构造「日期 + 三个指标」行。三项指标恒显, 与激活状态无关。
 *
 * @param {ChartPoint} point 当前悬停的数据点
 * @param {MetricContext} ctx 渲染上下文
 * @returns {TooltipRow[]} 恒为 4 行
 *
 * @example
 *   buildPointRows({ date: "2026-09-15", price: "1685.01", pe: "-3.20", pb: null }, ctx);
 *   // [ { label: "日期", value: "2026-09-15" },
 *   //   { label: "股价", value: "1685.01 CNY" },
 *   //   { label: "PE(TTM)", value: "—" },      // 非正 PE 按约定视为缺失
 *   //   { label: "PB(MRQ)", value: "—" } ]
 */
export function buildPointRows(point, ctx) {
  /** @type {TooltipRow[]} */
  const rows = [{ label: "日期", value: point.date }];
  for (const metric of METRIC_ORDER) {
    rows.push({
      label: metricTooltipLabel(metric, ctx),
      value: formatMetricValue(metric, point[metricFieldOf(metric)], ctx)
    });
  }
  return rows;
}

/**
 * 取指标字段名。
 *
 * 单独包一层是为了让 buildPointRows 里的动态取值保持类型明确:
 * point[metricField] 在严格检查下需要先收窄到具体字面量键。
 *
 * @param {MetricId} metric 指标
 * @returns {"price"|"pe"|"pb"} 字段名
 */
function metricFieldOf(metric) {
  if (metric === "PRICE") return "price";
  if (metric === "PE") return "pe";
  return "pb";
}

/**
 * 构造当前激活指标的估值线行。取不到值的估值线不出现。
 *
 * 股价 tab 画的是 PE Band 曲线, 每一日的轨道值都不同 —— 因此必须按悬停
 * 当天的曲线取值, 而不是显示区间常数。若显示常数, 用户对照图上曲线读到的
 * 位置与 tooltip 的数字会对不上, 反而更困惑。
 *
 * @param {BandSet} bands 估值带集合
 * @param {MetricId} activeMetric 当前激活指标
 * @param {ChartMeta} meta 元信息
 * @param {MetricContext} ctx 渲染上下文(决定数值小数位)
 * @param {object} [options] 可选: 当日曲线
 * @param {import("./types.js").BandCurve|null} [options.priceBands] PE Band 曲线
 * @param {number} [options.index] 当前数据点下标
 * @returns {TooltipRow[]} 0 ~ 3 行
 */
export function buildBandRows(bands, activeMetric, meta, ctx, options) {
  const opts = options || {};
  const dp = metricDecimals(activeMetric, ctx);
  const curve = activeMetric === "PRICE" ? opts.priceBands || null : null;
  const index = typeof opts.index === "number" ? opts.index : -1;
  /** @type {TooltipRow[]} */
  const rows = [];
  /** @type {Array<import("./types.js").BandKind>} */
  const kinds = ["high", "avg", "low"];
  for (const kind of kinds) {
    if (curveHasValues(curve, kind) && index >= 0 && index < curve[kind].length) {
      const point = toDecimalOrNull(curve[kind][index]);
      if (point === null) continue;
      rows.push({
        label: bandLegendName(kind, meta, true),
        value: formatFixed(point, dp),
        color: BAND_COLOR[kind]
      });
      continue;
    }
    const value = bandValue(bands, activeMetric, kind);
    if (value === null) continue;
    rows.push({
      label: bandLegendName(kind, meta, false),
      value: formatFixed(value, dp),
      color: BAND_COLOR[kind]
    });
  }
  return rows;
}

/**
 * 构造完整的 tooltip HTML。
 *
 * @param {object} input 输入
 * @param {ChartPoint} input.point 当前数据点
 * @param {BandSet} input.bands 估值带集合
 * @param {ChartMeta} input.meta 元信息
 * @param {MetricId} input.activeMetric 当前激活指标
 * @param {MetricContext} input.ctx 渲染上下文
 * @param {import("./types.js").BandCurve|null} [input.priceBands] PE Band 曲线
 * @param {number} [input.index] 当前数据点下标
 * @returns {string} 可直接交给 ECharts formatter 的 HTML 片段
 */
export function buildTooltipHtml(input) {
  const pointRows = buildPointRows(input.point, input.ctx);
  const bandRows = buildBandRows(input.bands, input.activeMetric, input.meta, input.ctx, {
    priceBands: input.priceBands || null,
    index: input.index
  });

  let html = "";
  html += '<div style="font-weight:600;margin-bottom:6px">' + esc(pointRows[0] ? pointRows[0].value : "") + "</div>";
  for (let i = 1; i < pointRows.length; i += 1) {
    const row = /** @type {TooltipRow} */ (pointRows[i]);
    html += renderRow(row.label, row.value, row.color);
  }

  if (bandRows.length > 0) {
    html +=
      '<div style="margin-top:6px;padding-top:6px;border-top:1px dashed ' +
      UI_COLOR.axis +
      '">' +
      '<div style="color:' +
      UI_COLOR.text3 +
      ';font-size:11.5px;margin-bottom:3px">' +
      (input.activeMetric === "PRICE" && input.priceBands ? "PE Band 轨道（当日）" : "当前指标估值线") +
      "</div>";
    for (const row of bandRows) {
      html += renderRow(row.label, row.value, row.color);
    }
    html += "</div>";
  }
  return html;
}

/**
 * 渲染一行「左标签 + 右数值」。
 *
 * @param {string} label 左侧文案
 * @param {string} value 右侧数值
 * @param {string} [color] 左侧文案颜色
 * @returns {string} HTML 片段
 */
function renderRow(label, value, color) {
  return (
    '<div style="display:flex;gap:14px;justify-content:space-between">' +
    '<span style="color:' +
    esc(color === undefined ? UI_COLOR.text3 : color) +
    '">' +
    esc(label) +
    "</span>" +
    '<span style="font-family:monospace">' +
    esc(value) +
    "</span></div>"
  );
}
