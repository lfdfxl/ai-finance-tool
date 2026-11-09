/* 基金对比走势图 option（纯函数）。

   归一化累计收益率曲线的要点：
   - x 轴用 time，各条曲线点数可以不同（基准与基金交易日未必完全一致）；
   - 0% 位置画一条基准线，方便一眼看出谁在赚钱谁在亏钱；
   - 基准用灰色虚线，基金用各自颜色；涨红跌绿只用于数值表格，不用于折线配色
     （折线颜色是「区分标的」，不是「表示涨跌」）。
*/

/** @param {unknown} v @returns {number|null} */
function n(v) {
  if (v === null || v === undefined || v === "") return null;
  const x = Number(v);
  return Number.isFinite(x) ? x : null;
}

/** @param {unknown} v @returns {string} */
function esc(v) {
  return String(v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/**
 * @param {import("./validate.js").ComparePayload} payload
 * @returns {object} ECharts option
 */
export function buildCompareOption(payload) {
  /** @type {any[]} */
  const series = payload.series.map((s) => ({
    name: s.name,
    type: "line",
    showSymbol: false,
    smooth: false,
    connectNulls: true,
    sampling: "lttb",
    z: s.isBenchmark ? 1 : 3,
    lineStyle: {
      width: s.isBenchmark ? 1.4 : 2,
      color: s.color,
      type: s.isBenchmark ? "dashed" : "solid"
    },
    itemStyle: { color: s.color },
    emphasis: { focus: "series" },
    data: s.points.map((p) => [p.date, n(p.value)])
  }));

  // 0% 基准线，用第一条基金曲线做 markLine 的载体
  if (series.length) {
    series[0].markLine = {
      silent: true,
      symbol: "none",
      label: { show: true, formatter: "0%", fontSize: 10, color: "#6b7686", position: "insideEndTop" },
      lineStyle: { color: "#c9d2dd", width: 1, type: "solid" },
      data: [{ yAxis: 0 }]
    };
  }

  return {
    animation: false,
    grid: { left: 62, right: 24, top: 46, bottom: 54 },
    legend: { top: 6, left: "center", type: "scroll", itemWidth: 18, itemHeight: 8, textStyle: { fontSize: 11 } },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "line", lineStyle: { color: "#9aa6b5", type: "dashed" } },
      /** @param {any} params */
      formatter: function (params) {
        const list = Array.isArray(params) ? params : [params];
        let html = '<div style="font-weight:700;margin-bottom:4px">'
          + esc(list[0] ? list[0].axisValueLabel || list[0].name : "") + "</div>";
        for (const p of list) {
          const value = p.value && Array.isArray(p.value) ? p.value[1] : p.value;
          html += '<div style="display:flex;justify-content:space-between;gap:18px">'
            + '<span><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:'
            + esc(p.color || "#888") + ';margin-right:6px"></span>' + esc(p.seriesName) + "</span>"
            + "<span>" + (value === null || value === undefined ? "—" : Number(value).toFixed(2) + "%") + "</span></div>";
        }
        return html;
      }
    },
    xAxis: { type: "time", axisLabel: { fontSize: 10 }, splitLine: { show: false } },
    yAxis: {
      type: "value", scale: true, name: "累计收益率 %",
      nameTextStyle: { fontSize: 10, color: "#6b7686" },
      axisLabel: { fontSize: 10, formatter: "{value}%" },
      splitLine: { lineStyle: { color: "#edf1f6", type: "dashed" } }
    },
    series
  };
}
