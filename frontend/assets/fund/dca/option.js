/* 定投回测图表 option（纯函数）。 */

import { PALETTE } from "./constants.js";

/**
 * @param {unknown} v 原始值
 * @returns {string} 转义后的文本
 */
function esc(v) {
  return String(v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/**
 * ECharts rich 文本里 `|`、`{`、`}` 是语法字符，方案名含它们时要换成全角，
 * 否则 `{plan0|名字}` 会被截断，轴标签渲染错乱。
 * @param {unknown} v 方案名
 * @returns {string}
 */
function richLabel(v) {
  return String(v).replace(/[|{}]/g, function (c) {
    return c === "|" ? "｜" : (c === "{" ? "｛" : "｝");
  });
}

/**
 * 轴标签自己截断，不依赖 ECharts 的 `overflow: truncate`：
 * 后者可能在 rich 标记上动刀，把 `{plan0|...}` 截成字面量显示出来。
 * 完整方案名仍在 tooltip 里展示。
 * @param {unknown} v 方案名
 * @returns {string}
 */
function shortRichLabel(v) {
  const s = richLabel(v);
  return s.length > 12 ? s.slice(0, 11) + "…" : s;
}

/**
 * @param {unknown} v 原始值
 * @returns {number|null} 坐标数值；缺失或非数值返回 null（不能当 0）
 */
function n(v) {
  // Number(null) === 0，会把「年化缺失」误画成「零收益」，必须先挡掉。
  if (v === null || v === undefined || v === "") return null;
  const x = Number(v);
  return Number.isFinite(x) ? x : null;
}

/** 各方案「持仓市值」曲线 + 一条累计投入基准线（time 轴，方案采样日不同也能叠加）。
 *
 * @param {import("../types.js").DcaPayload} payload 回测结果
 * @returns {Record<string, unknown>} ECharts option
 */
export function buildCurveOption(payload) {
  /** @type {Array<Record<string, unknown>>} */
  const series = payload.plans.map((p, i) => ({
    name: p.label,
    type: "line",
    showSymbol: false,
    smooth: false,
    connectNulls: true,
    sampling: "lttb",
    lineStyle: { width: 1.8, color: PALETTE[i % PALETTE.length] },
    itemStyle: { color: PALETTE[i % PALETTE.length] },
    data: p.curve.map((c) => [c.date, n(c.value)])
  }));
  const base = payload.plans[0];
  if (base) {
    series.push({
      name: "累计投入（基准）",
      type: "line",
      showSymbol: false,
      connectNulls: true,
      lineStyle: { width: 1.2, color: "#9aa6b5", type: "dashed" },
      itemStyle: { color: "#9aa6b5" },
      silent: true,
      data: base.curve.map((c) => [c.date, n(c.invested)])
    });
  }
  return {
    animation: false,
    grid: { left: 70, right: 22, top: 44, bottom: 52 },
    legend: { top: 6, left: "center", type: "scroll", itemWidth: 16, itemHeight: 8, textStyle: { fontSize: 11 } },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "line", lineStyle: { color: "#9aa6b5", type: "dashed" } },
      textStyle: { fontSize: 11 }
    },
    xAxis: { type: "time", axisLabel: { fontSize: 10 }, splitLine: { show: false } },
    yAxis: {
      type: "value", scale: true, name: "元",
      nameTextStyle: { fontSize: 10, color: "#6b7686" },
      axisLabel: { fontSize: 10 }, splitLine: { lineStyle: { color: "#edf1f6", type: "dashed" } }
    },
    series
  };
}

/** 总收益率 / 年化 XIRR 双柱对比。
 *  两个系列用不同色系，避免同为红色时靠图例都分不清：
 *    总收益率 —— 正红 / 负绿（A 股涨跌配色）
 *    年化 XIRR —— 橙 / 暗橙
 *  series 级 itemStyle.color 同时决定图例色，必须与柱子主色一致。
 *  X 轴方案名用 rich 文本按方案序号上色，颜色与左侧市值折线一一对应，
 *  否则两张图只能靠先后顺序猜哪个方案是哪条线。
 *
 *  @param {import("../types.js").DcaPayload} payload 回测结果
 *  @returns {Record<string, unknown>} ECharts option
 */
export function buildBarOption(payload) {
  const labels = payload.plans.map((p) => p.label);
  /** rich 样式名 -> 与左侧折线完全相同的方案色。 @type {Record<string, unknown>} */
  const labelStyles = {};
  payload.plans.forEach((_, i) => {
    labelStyles["plan" + i] = { color: PALETTE[i % PALETTE.length], fontWeight: 600 };
  });
  /**
   * @param {string} name 系列名
   * @param {string} key 取哪个字段（returnRate / annualized）
   * @param {{up: string, down: string}} palette 正负配色
   */
  const make = (name, key, palette) => ({
    name,
    type: "bar",
    barMaxWidth: 26,
    itemStyle: { color: palette.up },
    data: payload.plans.map((p) => {
      const val = n(/** @type {Record<string, unknown>} */ (p)[key]);
      return {
        value: val,
        itemStyle: { color: val === null ? "#c9d2dd" : (val >= 0 ? palette.up : palette.down) }
      };
    }),
    label: {
      show: true, position: "top", fontSize: 10,
      /** @param {{value: number|null}} x 柱子数据 */
      formatter: (x) => (x.value === null ? "—" : x.value + "%")
    }
  });
  return {
    animation: false,
    grid: { left: 58, right: 18, top: 44, bottom: 92 },
    legend: { top: 6, left: "center", textStyle: { fontSize: 11 } },
    tooltip: {
      trigger: "axis", axisPointer: { type: "shadow" },
      formatter: function (/** @type {unknown} */ params) {
        const list = /** @type {Array<{name?: string, seriesName?: string, value?: number|null}>} */ (
          Array.isArray(params) ? params : [params]
        );
        const head = list[0];
        let html = '<div style="font-weight:700;margin-bottom:4px">' + esc(head ? head.name : "") + "</div>";
        for (const p of list) {
          // 缺失（null/undefined）一律显示「—」：极值是 null 时不能拼成 "undefined%"
          const text = p.value === null || p.value === undefined ? "—" : p.value + "%";
          html += '<div style="display:flex;justify-content:space-between;gap:16px">'
            + "<span>" + esc(p.seriesName) + "</span><span>" + text + "</span></div>";
        }
        return html;
      }
    },
    xAxis: {
      type: "category", data: labels,
      axisLabel: {
        fontSize: 10, rotate: 28, interval: 0,
        /** @param {string} value @param {number} index */
        formatter: (value, index) => {
          const i = payload.plans.length ? index % payload.plans.length : 0;
          return "{plan" + i + "|" + shortRichLabel(value) + "}";
        },
        rich: labelStyles
      }
    },
    yAxis: {
      type: "value", name: "%",
      nameTextStyle: { fontSize: 10, color: "#6b7686" },
      axisLabel: { fontSize: 10 }, splitLine: { lineStyle: { color: "#edf1f6", type: "dashed" } }
    },
    series: [
      make("总收益率", "returnRate", { up: "#c0392b", down: "#12813f" }),
      make("年化 XIRR", "annualized", { up: "#e0962f", down: "#b8791f" })
    ]
  };
}
