/* ===========================================================================
   基金净值走势图 ECharts option（纯函数，不碰 DOM / 不发请求）
   与 assets/chart/option.js 的分层约定一致：计算逻辑放这里，便于单测。
   =========================================================================== */

import { BAND_LABEL, COLORS, NAV_FIELD, NAV_TYPE_LABEL, TEXT } from "./constants.js";

/** HTML 转义：tooltip 是 innerHTML，数据虽来自自家后端也不做信任假设。
 *
 * @param {unknown} v 原始值
 * @returns {string} 转义后的文本
 */
function esc(v) {
  return String(v)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** Decimal 字符串 -> ECharts 坐标数值。
 *  仅用于绘图坐标，不参与任何金额计算；展示值一律保留原始字符串。
 *
 * @param {unknown} s 原始值
 * @returns {number|null} 坐标数值；缺失或非数值返回 null
 */
function toNumber(s) {
  if (s === null || s === undefined || s === "") return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

/**
 * @param {unknown} s 原始值
 * @returns {string} 展示文本（缺失为「—」）
 */
function fmt(s) {
  return s === null || s === undefined || s === "" ? "—" : esc(s);
}

/** 水平分位线：整段复用同一个值，文件没变时 304，值一变立刻生效。
 *
 * @param {string} name 系列名
 * @param {string|null} value 分位值
 * @param {string[]} dates 日期轴
 * @param {string} color 线色
 * @param {string} type 线型（solid / dashed）
 * @returns {object} ECharts series
 */
function flatSeries(name, value, dates, color, type) {
  return {
    name,
    type: "line",
    data: value === null ? [] : dates.map(() => toNumber(value)),
    showSymbol: false,
    silent: true,
    connectNulls: false,
    lineStyle: { color, width: 1.4, type, opacity: 0.9 },
    itemStyle: { color },
    emphasis: { disabled: true },
    z: 2
  };
}

/**
 * @param {string} name 系列名
 * @param {Array<number|null>} values 坐标值
 * @param {string} color 线色
 * @param {number} width 线宽（同时决定层级：主线更靠上）
 * @param {number} opacity 透明度
 * @returns {object} ECharts series
 */
function lineSeries(name, values, color, width, opacity) {
  return {
    name,
    type: "line",
    data: values,
    showSymbol: false,
    connectNulls: false,
    sampling: "lttb",
    smooth: false,
    lineStyle: { color, width, opacity },
    itemStyle: { color },
    z: width >= 2 ? 5 : 4
  };
}

/**
 * 构造完整的 ECharts option。
 *
 * @param {import("./types.js").FundPayload} payload validateFundPayload 之后的 payload
 * @param {import("./types.js").NavType} navType 当前净值口径
 * @returns {Record<string, unknown>} ECharts option
 */
export function buildFundOption(payload, navType) {
  const points = payload.points;
  const bands = payload.bands;
  const dates = points.map((p) => p.date);
  const field = NAV_FIELD[navType] || NAV_FIELD.CUMULATIVE;
  const label = NAV_TYPE_LABEL[navType] || NAV_TYPE_LABEL.CUMULATIVE;

  const navValues = points.map((p) => toNumber(p[field]));
  const ma120Values = points.map((p) => toNumber(p.ma120));
  const ma250Values = points.map((p) => toNumber(p.ma250));

  const series = [
    lineSeries(label, navValues, COLORS.nav, 2.2, 1),
    lineSeries(TEXT.ma120, ma120Values, COLORS.ma120, 1.3, 0.95),
    lineSeries(TEXT.ma250, ma250Values, COLORS.ma250, 1.3, 0.95),
    flatSeries(BAND_LABEL.high, bands.high, dates, COLORS.high, "dashed"),
    flatSeries(BAND_LABEL.avg, bands.avg, dates, COLORS.avg, "dashed"),
    flatSeries(BAND_LABEL.low, bands.low, dates, COLORS.low, "dashed")
  ];

  return {
    animation: false,
    grid: { left: 68, right: 26, top: 46, bottom: 74 },
    legend: {
      top: 6,
      left: "center",
      itemWidth: 18,
      itemHeight: 9,
      textStyle: { fontSize: 11.5, color: COLORS.axis },
      data: /** @type {Array<{name: string}>} */ (series).map((s) => s.name)
    },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "line", lineStyle: { color: "#9aa6b5", type: "dashed" } },
      backgroundColor: "rgba(255,255,255,.97)",
      borderColor: "#d9e0e8",
      textStyle: { fontSize: 12, color: "#2b3440" },
      formatter: function (/** @type {unknown} */ params) {
        const list = /** @type {Array<{dataIndex: number}>} */ (Array.isArray(params) ? params : [params]);
        if (!list.length) return "";
        const first = list[0];
        if (!first) return "";
        const p = points[first.dataIndex];
        if (!p) return "";
        const rows = [
          [label, fmt(p[field])],
          [TEXT.ma120, fmt(p.ma120)],
          [TEXT.ma250, fmt(p.ma250)],
          [BAND_LABEL.high, fmt(bands.high)],
          [BAND_LABEL.avg, fmt(bands.avg)],
          [BAND_LABEL.low, fmt(bands.low)]
        ];
        let html = '<div style="font-weight:700;margin-bottom:6px">' + esc(p.date) + "</div>";
        for (const [k, v] of rows) {
          html += '<div style="display:flex;justify-content:space-between;gap:18px;line-height:1.7">'
            + '<span style="color:#6b7686">' + esc(k) + "</span>"
            + '<span style="font-family:monospace">' + v + "</span></div>";
        }
        return html;
      }
    },
    xAxis: {
      type: "category",
      data: dates,
      boundaryGap: false,
      axisLine: { lineStyle: { color: "#c9d2dd" } },
      axisTick: { show: false },
      axisLabel: {
        fontSize: 11,
        color: COLORS.axis,
        formatter: function (/** @type {unknown} */ v) { return String(v).slice(0, 7); },
        hideOverlap: true
      }
    },
    yAxis: {
      type: "value",
      scale: true,
      name: "净值（元）",
      nameTextStyle: { fontSize: 11, color: COLORS.axis, padding: [0, 0, 0, 34] },
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { fontSize: 11, color: COLORS.axis },
      splitLine: { lineStyle: { color: "#edf1f6", type: "dashed" } }
    },
    dataZoom: [
      { type: "inside", xAxisIndex: 0, filterMode: "none" },
      {
        type: "slider",
        xAxisIndex: 0,
        height: 20,
        bottom: 16,
        borderColor: "#dde4ec",
        fillerColor: "rgba(37,99,235,.12)",
        handleStyle: { color: "#2563eb" },
        textStyle: { fontSize: 10, color: COLORS.axis }
      }
    ],
    series
  };
}

/** 图上方元信息条的纯文本片段。
 *
 * @param {import("./types.js").FundPayload} payload 已收窄的 payload
 * @returns {{pointCount: number, hasBands: boolean, fromCache: boolean, dataDate: string|null, warnings: string[]}} 摘要
 */
export function describeFundState(payload) {
  const m = payload.meta;
  return {
    pointCount: payload.points.length,
    hasBands: !!(payload.bands.high || payload.bands.avg || payload.bands.low),
    fromCache: m.fromCache,
    dataDate: m.dataDate,
    warnings: m.warnings.slice()
  };
}
