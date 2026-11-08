/* 定投回测图表 option（纯函数）。 */

import { PALETTE } from "./constants.js";

function esc(v) {
  return String(v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
function n(v) {
  // Number(null) === 0，会把「年化缺失」误画成「零收益」，必须先挡掉。
  if (v === null || v === undefined || v === "") return null;
  const x = Number(v);
  return Number.isFinite(x) ? x : null;
}

/** 各方案「持仓市值」曲线 + 一条累计投入基准线（time 轴，方案采样日不同也能叠加）。 */
export function buildCurveOption(payload) {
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
  if (payload.plans.length) {
    const base = payload.plans[0];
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
 *  series 级 itemStyle.color 同时决定图例色，必须与柱子主色一致。 */
export function buildBarOption(payload) {
  const labels = payload.plans.map((p) => p.label);
  const make = (name, key, palette) => ({
    name,
    type: "bar",
    barMaxWidth: 26,
    itemStyle: { color: palette.up },
    data: payload.plans.map((p) => {
      const val = n(p[key]);
      return {
        value: val,
        itemStyle: { color: val === null ? "#c9d2dd" : (val >= 0 ? palette.up : palette.down) }
      };
    }),
    label: { show: true, position: "top", fontSize: 10, formatter: (x) => (x.value === null ? "—" : x.value + "%") }
  });
  return {
    animation: false,
    grid: { left: 58, right: 18, top: 44, bottom: 92 },
    legend: { top: 6, left: "center", textStyle: { fontSize: 11 } },
    tooltip: {
      trigger: "axis", axisPointer: { type: "shadow" },
      formatter: function (params) {
        const list = Array.isArray(params) ? params : [params];
        let html = '<div style="font-weight:700;margin-bottom:4px">' + esc(list[0] ? list[0].name : "") + "</div>";
        for (const p of list) {
          html += '<div style="display:flex;justify-content:space-between;gap:16px">'
            + "<span>" + esc(p.seriesName) + "</span><span>" + (p.value === null ? "—" : p.value + "%") + "</span></div>";
        }
        return html;
      }
    },
    xAxis: {
      type: "category", data: labels,
      axisLabel: { fontSize: 10, rotate: 28, interval: 0, width: 110, overflow: "truncate" }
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
