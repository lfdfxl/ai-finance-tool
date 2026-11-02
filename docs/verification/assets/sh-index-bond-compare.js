/**
 * 上证指数月K × 二级债基净值 —— 对照图 option 构造（纯函数，可脱离浏览器）。
 *
 * 职责: 根据 PAYLOAD 构造 ECharts option，**不触碰 DOM**，
 *       因此可在 Node 里用 ECharts SSR（renderer:"svg", ssr:true）渲染并断言。
 *
 * ⚠ 结构要点（踩过坑，勿改）:
 *   ECharts 要求**同一系列绑定的 xAxis 与 yAxis 必须属于同一个 grid**。
 *   本图有 3 段 grid，因此有 3 个 xAxis，系列必须按 grid 绑定：
 *     grid0 → xAxisIndex:0 / yAxisIndex:0   （月K + 大底标记）
 *     grid1 → xAxisIndex:1 / yAxisIndex:1   （债基净值 + 指数月内最低）
 *     grid2 → xAxisIndex:2 / yAxisIndex:2   （贴合度）
 *   三段用 axisPointer.link（按类目值同步）与同一 dataZoom 保持对齐。
 *
 * 模块: sh-index-bond-compare.js
 * 依赖: echarts.min.js（全局 echarts）
 */
(function (root) {
  "use strict";

  var FONT =
    'ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Microsoft YaHei",sans-serif';
  var UP = "#dc2626";   // 涨红
  var DOWN = "#16a34a"; // 跌绿
  var FUND_COLOR = {
    "202101": "#7c3aed",
    "161902": "#0891b2",
    "110007": "#ea580c",
    "420002": "#16a34a",
    "217003": "#64748b",
    "090002": "#94a3b8",
    "070005": "#475569"
  };
  var DEFAULT_ON = ["161902", "202101"];
  var FUND_ORDER = [
    "202101", "161902", "110007", "420002", "217003", "090002", "070005"
  ];

  function fundCodes(payload) {
    var all = Object.keys(payload.funds);
    return FUND_ORDER.filter(function (c) { return all.indexOf(c) >= 0; });
  }

  function legendItems(payload) {
    return fundCodes(payload).map(function (c) {
      var f = payload.funds[c];
      return {
        name: f.name + "（" + f.lvl + "·" + f.issb.slice(0, 7) + "）",
        code: c
      };
    });
  }

  function legendName(payload, code) {
    var it = legendItems(payload).filter(function (l) { return l.code === code; })[0];
    return it ? it.name : code;
  }

  /** 债基累计净值×1000 序列，基金成立前为 null。 */
  function fundSeries(payload, code) {
    var m = payload.funds[code].data;
    return payload.dates.map(function (d) {
      return m[d] == null ? null : m[d];
    });
  }

  /** 上证指数「月内最低点位」序列 —— 与"大底点位"口径一致，用于中格对照。 */
  function indexLowSeries(payload) {
    return payload.dates.map(function (d, i) { return payload.ohlc[i][2]; });
  }

  /**
   * 贴合度 = 指数月内最低点位 ÷ (债基累计净值×1000)。
   * 1.0 表示数值上完全重合；>1 表示指数点位高于净值×1000。
   */
  function ratioSeries(payload, code) {
    var m = payload.funds[code].data;
    return payload.dates.map(function (d, i) {
      if (m[d] == null) return null;
      return +(payload.ohlc[i][2] / m[d]).toFixed(3);
    });
  }

  function markScatter(payload, months, color, size) {
    return payload.dates
      .map(function (d, i) { return months.indexOf(d) >= 0 ? [i, payload.ohlc[i][2]] : null; })
      .filter(Boolean)
      .map(function (p) {
        return { value: p, symbol: "triangle", symbolSize: size, symbolOffset: [0, 6],
                 itemStyle: { color: color } };
      });
  }

  /**
   * 构造完整 option。
   *
   * @param {object} payload {dates, ohlc:[开,收,低,高], majors, allTroughs, funds}
   * @param {string[]} [onCodes] 需要显示的基金代码。
   * @returns {object} ECharts option。
   */
  function buildOption(payload, onCodes) {
    var D = payload.dates;
    var on = onCodes || DEFAULT_ON;
    var series = [];

    // ---------- 格 1：上证指数月K ----------
    series.push({
      name: "上证指数",
      type: "candlestick",
      xAxisIndex: 0,
      yAxisIndex: 0,
      data: payload.ohlc,
      itemStyle: { color: UP, color0: DOWN, borderColor: UP, borderColor0: DOWN },
      z: 4
    });
    series.push({
      name: "历史大底",
      type: "scatter",
      xAxisIndex: 0,
      yAxisIndex: 0,
      data: markScatter(payload, payload.majors, UP, 11),
      z: 8
    });
    var minor = payload.allTroughs.filter(function (m) {
      return payload.majors.indexOf(m) < 0;
    });
    series.push({
      name: "一般谷底",
      type: "scatter",
      xAxisIndex: 0,
      yAxisIndex: 0,
      data: markScatter(payload, minor, "#f59e0b", 9),
      z: 7
    });

    // ---------- 格 2：指数月内最低点位（投影） + 债基净值 ----------
    series.push({
      name: "上证指数月内最低点位",
      type: "line",
      xAxisIndex: 1,
      yAxisIndex: 1,
      data: indexLowSeries(payload),
      showSymbol: false,
      lineStyle: { width: 1.6, color: "#94a3b8", type: "dashed" },
      itemStyle: { color: "#94a3b8" },
      z: 3
    });
    series.push({
      name: "大底线",
      type: "line",
      xAxisIndex: 1,
      yAxisIndex: 1,
      data: D.map(function () { return null; }),
      z: 2,
      markLine: {
        silent: true,
        symbol: "none",
        data: payload.majors.map(function (m) {
          return {
            xAxis: m,
            lineStyle: { color: "rgba(220,38,38,.28)", width: 1, type: "dashed" },
            label: { show: false }
          };
        })
      }
    });
    on.forEach(function (code) {
      var nm = legendName(payload, code);
      series.push({
        name: nm,
        type: "line",
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: fundSeries(payload, code),
        showSymbol: false,
        connectNulls: false,
        lineStyle: { width: 2, color: FUND_COLOR[code] },
        itemStyle: { color: FUND_COLOR[code] },
        z: 6,
        emphasis: { focus: "series" }
      });
    });

    // ---------- 格 3：贴合度 ----------
    on.forEach(function (code) {
      var nm = legendName(payload, code);
      series.push({
        name: nm + "·贴合度",
        type: "line",
        xAxisIndex: 2,
        yAxisIndex: 2,
        data: ratioSeries(payload, code),
        showSymbol: false,
        connectNulls: false,
        lineStyle: { width: 1.8, color: FUND_COLOR[code], opacity: 0.95 },
        itemStyle: { color: FUND_COLOR[code] },
        z: 6,
        emphasis: { focus: "series" }
      });
    });
    series.push({
      name: "完全重合线",
      type: "line",
      xAxisIndex: 2,
      yAxisIndex: 2,
      data: D.map(function () { return 1.0; }),
      showSymbol: false,
      lineStyle: { width: 1.4, color: UP, type: "dashed" },
      itemStyle: { color: UP },
      z: 5,
      silent: true
    });

    var selected = {};
    legendItems(payload).forEach(function (l) {
      selected[l.name] = on.indexOf(l.code) >= 0;
    });

    return {
      backgroundColor: "#fff",
      animation: false,
      title: [
        { text: "上证指数 月K线（对数刻度，🔺 = 历史大底）", left: 14, top: 8,
          textStyle: { fontSize: 13, fontWeight: 600, color: "#111827" } },
        { text: "债基累计净值×1000（实线） vs 上证指数月内最低点位（灰虚线）", left: 14, top: "50%",
          textStyle: { fontSize: 13, fontWeight: 600, color: "#111827" } },
        { text: "贴合度 = 指数月内最低 ÷ (债基净值×1000)　　红色虚线 1.0 = 完全重合", left: 14, top: "72%",
          textStyle: { fontSize: 13, fontWeight: 600, color: "#111827" } }
      ],
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "cross", link: [{ xAxisIndex: "all" }],
                       label: { fontFamily: FONT } },
        backgroundColor: "rgba(255,255,255,.97)",
        borderColor: "#d1d5db",
        borderWidth: 1,
        textStyle: { color: "#111827", fontFamily: FONT, fontSize: 12 },
        formatter: function (ps) {
          if (!ps || !ps.length) return "";
          var i = ps[0].dataIndex;
          var d = D[i];
          var o = payload.ohlc[i][0], c = payload.ohlc[i][1];
          var lo = payload.ohlc[i][2], hi = payload.ohlc[i][3];
          var prev = i > 0 ? payload.ohlc[i - 1][1] : null;
          var chg = prev != null ? (c / prev - 1) * 100 : null;
          var s = "<b style=\"font-size:13px\">" + d + "</b>";
          s += "<br><span style=\"color:" + (chg != null && chg < 0 ? DOWN : UP) + "\">指数 开 "
             + o.toFixed(2) + "　收 " + c.toFixed(2) + "　高 " + hi.toFixed(2)
             + "　低 " + lo.toFixed(2)
             + (chg != null ? "　" + (chg >= 0 ? "+" : "") + chg.toFixed(2) + "%" : "")
             + "</span>";
          s += "<br><span style=\"color:#6b7280\">—— 债基累计净值×1000 / 贴合比 ——</span>";
          fundCodes(payload).forEach(function (code) {
            var v = payload.funds[code].data[d];
            if (v == null) return;
            var ratio = lo / v;
            var dev = Math.abs(ratio - 1) * 100;
            var isOn = on.indexOf(code) >= 0;
            s += "<br><span style=\"color:" + (isOn ? FUND_COLOR[code] : "#9ca3af")
               + (isOn ? "" : ";opacity:.55") + "\">● " + payload.funds[code].name
               + "　净值 " + v.toFixed(0) + "　贴合比 " + ratio.toFixed(3)
               + "　（偏离 " + dev.toFixed(0) + "%）</span>";
          });
          if (payload.majors.indexOf(d) >= 0) {
            s += "<br><span style=\"color:" + UP + "\">▲ 历史大底</span>";
          } else if (payload.allTroughs.indexOf(d) >= 0) {
            s += "<br><span style=\"color:#f59e0b\">● 一般谷底</span>";
          }
          return s;
        }
      },
      legend: {
        type: "scroll",
        top: 30,
        left: 14,
        right: 14,
        itemGap: 14,
        itemWidth: 16,
        itemHeight: 9,
        textStyle: { fontSize: 11.5, color: "#374151", fontFamily: FONT },
        data: legendItems(payload).map(function (l) { return l.name; }),
        selected: selected
      },
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      grid: [
        { left: 66, right: 24, top: 56, height: "40%" },
        { left: 66, right: 24, top: "51.5%", height: "19%" },
        { left: 66, right: 24, top: "73.5%", height: "13%" }
      ],
      xAxis: [
        { type: "category", data: D, gridIndex: 0, boundaryGap: true,
          axisLine: { lineStyle: { color: "#d1d5db" } }, axisLabel: { show: false },
          axisTick: { show: false }, splitLine: { show: false },
          axisPointer: { label: { show: false } } },
        { type: "category", data: D, gridIndex: 1, boundaryGap: true,
          axisLine: { lineStyle: { color: "#d1d5db" } }, axisLabel: { show: false },
          axisTick: { show: false }, splitLine: { show: false },
          axisPointer: { label: { show: false } } },
        { type: "category", data: D, gridIndex: 2, boundaryGap: true,
          axisLine: { lineStyle: { color: "#d1d5db" } },
          axisLabel: { fontSize: 10.5, color: "#6b7280", fontFamily: FONT },
          axisTick: { show: false }, splitLine: { show: false },
          axisPointer: { label: { show: false } } }
      ],
      yAxis: [
        { type: "log", gridIndex: 0, scale: true, name: "点位",
          nameTextStyle: { fontSize: 11, color: "#6b7280" },
          axisLine: { show: false }, axisTick: { show: false },
          axisLabel: { fontSize: 10.5, color: "#6b7280", fontFamily: FONT },
          splitLine: { lineStyle: { color: "#f0f3f7" } } },
        { type: "value", gridIndex: 1, scale: true,
          axisLine: { show: false }, axisTick: { show: false },
          axisLabel: { fontSize: 10.5, color: "#6b7280", fontFamily: FONT },
          splitLine: { lineStyle: { color: "#f0f3f7" } } },
        { type: "value", gridIndex: 2, scale: false, min: 0, max: 4,
          axisLine: { show: false }, axisTick: { show: false },
          axisLabel: { fontSize: 10.5, color: "#6b7280", fontFamily: FONT,
                       formatter: function (v) { return v.toFixed(1); } },
          splitLine: { lineStyle: { color: "#f0f3f7" } } }
      ],
      dataZoom: [
        { type: "inside", xAxisIndex: [0, 1, 2], start: 0, end: 100 },
        { type: "slider", xAxisIndex: [0, 1, 2], bottom: 8, height: 20, start: 0, end: 100,
          borderColor: "#e5e7eb", fillerColor: "rgba(37,99,235,.10)",
          handleStyle: { color: "#2563eb" },
          textStyle: { fontSize: 10.5, color: "#6b7280" } }
      ],
      series: series
    };
  }

  var api = {
    buildOption: buildOption,
    fundSeries: fundSeries,
    ratioSeries: ratioSeries,
    indexLowSeries: indexLowSeries,
    fundCodes: fundCodes,
    legendItems: legendItems,
    DEFAULT_ON: DEFAULT_ON,
    FUND_COLOR: FUND_COLOR
  };

  root.CompareChart = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
