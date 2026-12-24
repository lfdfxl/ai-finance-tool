/* ===========================================================================
   大盘数据 —— 图表配置（纯函数，不触碰 DOM）
   作者: WorkBuddy   创建/更新时间: 2026-11-27
   职责: 由接口 data 段生成 ECharts option：当日分时 / 近 N 日日 K + 成交量。
         保持纯函数是为了能在 Node 里直接断言 option 结构，不必起浏览器。

   口径:
     - 分时以**昨收**为基准画虚线，涨跌幅按 (点位 - 昨收) / 昨收 计算；
     - 日 K 用蜡烛图，A 股习惯**红涨绿跌**（color=阳线、color0=阴线）；
     - 成交量单位是亿手，轴标签直接带「亿手」，不再做换算
       （两个数据源都有成交量，成交额只有东财有，故副图统一用成交量）；
     - Y 轴范围显式计算：把昨收纳入区间并留 8% 余量，否则窄幅震荡会被压成直线。
   =========================================================================== */

import { UI_COLOR } from "../chart/constants.js";

/**
 * @typedef {import("./types.js").MarketIntraday} MarketIntraday
 * @typedef {import("./types.js").MarketDaily} MarketDaily
 */

/** 大盘图表配色（与 app.css 的涨跌色一致）。 */
export const MARKET_COLOR = Object.freeze({
  price: "#2f6fed",
  avg: "#e8890c",
  up: "#e5484d",
  down: "#16a34a",
  bar: "#9db4d0"
});

const FONT = '"PingFang SC", "Microsoft YaHei", system-ui, -apple-system, sans-serif';

/**
 * 把数字格式化成两位小数；非数字给占位符。
 *
 * @param {number|null|undefined} value 数值
 * @param {string} [suffix] 后缀，如 "%"
 * @returns {string} 展示文本
 */
function fmt(value, suffix) {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return value.toFixed(2) + (suffix || "");
}

/**
 * 生成当日分时图。
 *
 * @param {MarketIntraday} intraday 分时数据
 * @returns {Record<string, unknown>} ECharts option
 */
export function buildIntradayOption(intraday) {
  const points = intraday.points || [];
  const times = points.map((p) => p.time);
  const prices = points.map((p) => p.price);
  // 腾讯/新浪备份源不提供均价线；全为空时不要画一条空图例误导用户
  const hasAvg = points.some((p) => typeof p.avgPrice === "number");
  const averages = points.map((p) => (p.avgPrice === null ? "-" : p.avgPrice));
  const preClose = intraday.preClose;

  // Y 轴必须把昨收算进去：只按价格算范围时，基准线会跑到画布外，
  // 用户就看不到「现在相对昨天是涨还是跌」。
  const numeric = prices.slice();
  points.forEach((p) => {
    if (typeof p.avgPrice === "number") numeric.push(p.avgPrice);
  });
  if (typeof preClose === "number") numeric.push(preClose);

  let min = 0;
  let max = 1;
  if (numeric.length > 0) {
    min = Math.min.apply(null, numeric);
    max = Math.max.apply(null, numeric);
    const pad = Math.max((max - min) * 0.08, max * 0.002);
    // 取整到点位：指数刻度带三位小数既难读，也会让 ECharts 在端点挤出 3,728.754 这种值
    min = Math.floor(min - pad);
    max = Math.ceil(max + pad);
  }

  return {
    animation: false,
    textStyle: { fontFamily: FONT },
    grid: { left: 64, right: 22, top: 34, bottom: 34 },
    legend: {
      // 两条线一条是实时点位、一条是当日成交均价，必须给图例，
      // 否则用户只看到"蓝线 + 橙虚线"根本分不清含义
      top: 0,
      left: 0,
      itemWidth: 16,
      itemHeight: 8,
      itemGap: 14,
      textStyle: { color: UI_COLOR.text2, fontSize: 11 }
    },
    tooltip: {
      trigger: "axis",
      backgroundColor: UI_COLOR.tooltipBg,
      borderColor: UI_COLOR.axis,
      textStyle: { color: UI_COLOR.text, fontSize: 12 },
      formatter: function (/** @type {any} */ params) {
        const list = Array.isArray(params) ? params : [params];
        if (!list.length) return "";
        const idx = list[0].dataIndex;
        const point = points[idx];
        if (!point) return "";
        const pct =
          typeof preClose === "number" && preClose !== 0
            ? ((point.price - preClose) / preClose) * 100
            : null;
        return [
          "<b>" + point.time + "</b>",
          "指数：" + fmt(point.price),
          "当日均价：" + fmt(point.avgPrice),
          "涨跌：" + (pct === null ? "—" : (pct >= 0 ? "+" : "") + pct.toFixed(2) + "%")
        ].join("<br/>");
      }
    },
    xAxis: {
      type: "category",
      data: times,
      boundaryGap: false,
      axisLine: { lineStyle: { color: UI_COLOR.axis } },
      axisTick: { show: false },
      axisLabel: {
        color: UI_COLOR.text3,
        fontSize: 11,
        // 241 个点全画会糊成一片，按 1 小时间隔挑着标
        interval: 59
      }
    },
    yAxis: {
      type: "value",
      min: min,
      max: max,
      splitNumber: 4,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: {
        color: UI_COLOR.text3,
        fontSize: 11,
        formatter: function (/** @type {any} */ value) { return Number(value).toFixed(0); }
      },
      splitLine: { lineStyle: { color: UI_COLOR.split } }
    },
    series: [
      {
        name: "指数",
        type: "line",
        data: prices,
        showSymbol: false,
        lineStyle: { width: 2, color: MARKET_COLOR.price },
        itemStyle: { color: MARKET_COLOR.price },
        areaStyle: {
          color: {
            type: "linear",
            x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [
              { offset: 0, color: "rgba(47,111,237,.22)" },
              { offset: 1, color: "rgba(47,111,237,.02)" }
            ]
          }
        },
        markLine:
          typeof preClose === "number"
            ? {
                silent: true,
                symbol: "none",
                lineStyle: { color: UI_COLOR.text3, type: "dashed", width: 1 },
                label: {
                  formatter: "昨收 " + preClose.toFixed(2),
                  color: UI_COLOR.text3,
                  fontSize: 11,
                  position: "insideEndTop"
                },
                data: [{ yAxis: preClose }]
              }
            : undefined
      },
      {
        name: "当日均价",
        type: "line",
        data: averages,
        showSymbol: false,
        lineStyle: { width: 1.2, color: MARKET_COLOR.avg, type: "dashed" },
        itemStyle: { color: MARKET_COLOR.avg }
      }
    ].slice(0, hasAvg ? 2 : 1)
  };
}

/**
 * 生成近 N 日日 K 图（上：蜡烛，下：成交量）。
 *
 * @param {MarketDaily} daily 日线数据
 * @returns {Record<string, unknown>} ECharts option
 */
export function buildDailyOption(daily) {
  const bars = daily.bars || [];
  const dates = bars.map((b) => b.date);
  // ECharts 蜡烛图的顺序是 [open, close, low, high]
  const candles = bars.map((b) => [b.open, b.close, b.low, b.high]);
  const volumes = bars.map((b) => (typeof b.volume === "number" ? b.volume : 0));

  return {
    animation: false,
    textStyle: { fontFamily: FONT },
    axisPointer: { link: [{ xAxisIndex: "all" }], label: { backgroundColor: "#5b6676" } },
    legend: {
      // 蜡烛与下方柱子是两个 grid，没有图例时用户不知道下面那条是成交量
      top: 0,
      left: 0,
      itemWidth: 16,
      itemHeight: 8,
      itemGap: 14,
      textStyle: { color: UI_COLOR.text2, fontSize: 11 }
    },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "cross" },
      backgroundColor: UI_COLOR.tooltipBg,
      borderColor: UI_COLOR.axis,
      textStyle: { color: UI_COLOR.text, fontSize: 12 },
      formatter: function (/** @type {any} */ params) {
        const list = Array.isArray(params) ? params : [params];
        const candle = list.filter(function (p) { return p.seriesType === "candlestick"; })[0];
        if (!candle) return "";
        const idx = candle.dataIndex;
        const bar = bars[idx];
        if (!bar) return "";
        const prev = idx > 0 ? bars[idx - 1] : null;
        const pct =
          prev && prev.close ? ((bar.close - prev.close) / prev.close) * 100 : null;
        const pctText =
          pct === null ? "—" : (pct >= 0 ? "+" : "") + pct.toFixed(2) + "%";
        return [
          "<b>" + bar.date + "</b>",
          "开：" + fmt(bar.open) + "　收：" + fmt(bar.close),
          "高：" + fmt(bar.high) + "　低：" + fmt(bar.low),
          "涨跌：" + pctText,
          "成交量：" + fmt(bar.volume, " 亿手")
        ].join("<br/>");
      }
    },
    grid: [
      { left: 64, right: 22, top: 34, height: "52%" },
      { left: 64, right: 22, top: "76%", height: "14%" }
    ],
    xAxis: [
      {
        type: "category",
        data: dates,
        gridIndex: 0,
        axisLine: { lineStyle: { color: UI_COLOR.axis } },
        axisTick: { show: false },
        axisLabel: { show: false }
      },
      {
        type: "category",
        data: dates,
        gridIndex: 1,
        axisLine: { lineStyle: { color: UI_COLOR.axis } },
        axisTick: { show: false },
        axisLabel: { color: UI_COLOR.text3, fontSize: 11 }
      }
    ],
    yAxis: [
      {
        scale: true,
        gridIndex: 0,
        splitNumber: 4,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: {
          color: UI_COLOR.text3,
          fontSize: 11,
          formatter: function (/** @type {any} */ value) { return Number(value).toFixed(0); }
        },
        splitLine: { lineStyle: { color: UI_COLOR.split } }
      },
      {
        // 副图只表达"量能高低"，不需要精确读数：隐藏刻度让柱子成为唯一视觉元素，
        // 否则左侧会多出一条容易被误认成柱子的轴线残影。
        gridIndex: 1,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { show: false },
        splitLine: { show: false }
      }
    ],
    series: [
      {
        name: "日K",
        type: "candlestick",
        data: candles,
        xAxisIndex: 0,
        yAxisIndex: 0,
        itemStyle: {
          color: MARKET_COLOR.up,
          color0: MARKET_COLOR.down,
          borderColor: MARKET_COLOR.up,
          borderColor0: MARKET_COLOR.down
        }
      },
      {
        name: "成交量（亿手）",
        type: "bar",
        data: volumes,
        xAxisIndex: 1,
        yAxisIndex: 1,
        itemStyle: { color: MARKET_COLOR.bar, opacity: 0.85 }
      }
    ]
  };
}

/**
 * 生成日 / 周 / 月历史图（参考同花顺、东方财富、雪球）：
 * 主图 K 线或收盘价折线 + MA5/MA10/MA20，副图红涨绿跌成交量，支持缩放。
 *
 * @param {Array<{date:string, open:number, close:number, high:number, low:number, volume:number|null}>} bars K 线序列
 * @param {{period?:string, style?:string}} [options] 周期与展示样式
 * @returns {Record<string, unknown>} ECharts option
 */
export function buildKlineOption(bars, options) {
  const period = (options && options.period) || "day";
  const style = (options && options.style) || "candle";
  const periodName = period === "week" ? "周K" : period === "month" ? "月K" : "日K";
  const dates = bars.map((b) => b.date);
  const closes = bars.map((b) => b.close);
  const candles = bars.map((b) => [b.open, b.close, b.low, b.high]);
  const volumes = bars.map((b, i) => {
    const prev = i > 0 ? bars[i - 1] : null;
    const up = !prev || b.close >= prev.close;
    const value = typeof b.volume === "number" ? b.volume : 0;
    return {
      value: value,
      itemStyle: { color: up ? MARKET_COLOR.up : MARKET_COLOR.down, opacity: 0.75 }
    };
  });

  /** 计算 N 周期简单移动均线；不足 N 根时给空占位 */
  const ma = function (/** @type {number} */ n) {
    return closes.map(function (_, i) {
      if (i + 1 < n) return "-";
      let sum = 0;
      for (let k = i + 1 - n; k <= i; k++) sum += closes[k] || 0;
      return Number((sum / n).toFixed(2));
    });
  };
  const maColors = ["#e8890c", "#2f6fed", "#9333ea"];

  /** @type {any[]} */
  const mainSeries = [];
  if (style === "close") {
    mainSeries.push({
      name: "收盘价",
      type: "line",
      data: closes,
      showSymbol: false,
      lineStyle: { width: 2, color: MARKET_COLOR.price },
      itemStyle: { color: MARKET_COLOR.price },
      areaStyle: {
        color: {
          type: "linear",
          x: 0, y: 0, x2: 0, y2: 1,
          colorStops: [
            { offset: 0, color: "rgba(47,111,237,.18)" },
            { offset: 1, color: "rgba(47,111,237,.01)" }
          ]
        }
      }
    });
  } else {
    mainSeries.push({
      name: periodName,
      type: "candlestick",
      data: candles,
      itemStyle: {
        color: MARKET_COLOR.up,
        color0: MARKET_COLOR.down,
        borderColor: MARKET_COLOR.up,
        borderColor0: MARKET_COLOR.down
      }
    });
  }
  [5, 10, 20].forEach(function (n, idx) {
    mainSeries.push({
      name: "MA" + n,
      type: "line",
      data: ma(n),
      showSymbol: false,
      smooth: true,
      lineStyle: { width: 1, color: maColors[idx], opacity: 0.9 },
      itemStyle: { color: maColors[idx] }
    });
  });
  mainSeries.push({
    name: "成交量（亿手）",
    type: "bar",
    data: volumes,
    xAxisIndex: 1,
    yAxisIndex: 1
  });

  return {
    animation: false,
    textStyle: { fontFamily: FONT },
    axisPointer: { link: [{ xAxisIndex: "all" }], label: { backgroundColor: "#5b6676" } },
    legend: {
      top: 0,
      left: 0,
      itemWidth: 14,
      itemHeight: 8,
      itemGap: 12,
      textStyle: { color: UI_COLOR.text2, fontSize: 11 }
    },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "cross" },
      backgroundColor: UI_COLOR.tooltipBg,
      borderColor: UI_COLOR.axis,
      textStyle: { color: UI_COLOR.text, fontSize: 12 },
      formatter: function (/** @type {any} */ params) {
        const list = Array.isArray(params) ? params : [params];
        const anchor = list[0];
        if (!anchor) return "";
        const idx = anchor.dataIndex;
        const bar = bars[idx];
        if (!bar) return "";
        const prev = idx > 0 ? bars[idx - 1] : null;
        const pct = prev && prev.close ? ((bar.close - prev.close) / prev.close) * 100 : null;
        return [
          "<b>" + bar.date + "</b>",
          "开：" + fmt(bar.open) + "　收：" + fmt(bar.close),
          "高：" + fmt(bar.high) + "　低：" + fmt(bar.low),
          "涨跌：" + (pct === null ? "—" : (pct >= 0 ? "+" : "") + pct.toFixed(2) + "%"),
          "成交量：" + fmt(bar.volume, " 亿手")
        ].join("<br/>");
      }
    },
    grid: [
      { left: 64, right: 22, top: 32, height: "48%" },
      { left: 64, right: 22, top: "72%", height: "12%" }
    ],
    xAxis: [
      {
        type: "category",
        data: dates,
        gridIndex: 0,
        boundaryGap: style !== "close",
        axisLine: { lineStyle: { color: UI_COLOR.axis } },
        axisTick: { show: false },
        axisLabel: { show: false }
      },
      {
        type: "category",
        data: dates,
        gridIndex: 1,
        axisLine: { lineStyle: { color: UI_COLOR.axis } },
        axisTick: { show: false },
        axisLabel: { show: false }
      }
    ],
    yAxis: [
      {
        scale: true,
        gridIndex: 0,
        splitNumber: 4,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: {
          color: UI_COLOR.text3,
          fontSize: 11,
          formatter: function (/** @type {any} */ value) { return Number(value).toFixed(0); }
        },
        splitLine: { lineStyle: { color: UI_COLOR.split } }
      },
      {
        gridIndex: 1,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { show: false },
        splitLine: { show: false }
      }
    ],
    dataZoom: [
      { type: "inside", xAxisIndex: [0, 1], start: 0, end: 100 },
      {
        type: "slider",
        xAxisIndex: [0, 1],
        bottom: 4,
        height: 16,
        borderColor: UI_COLOR.axis,
        fillerColor: "rgba(47,111,237,.12)",
        handleStyle: { color: MARKET_COLOR.price },
        textStyle: { color: UI_COLOR.text3, fontSize: 10 }
      }
    ],
    series: mainSeries
  };
}

/**
 * 叠加个股的折线颜色（青色，与主图的蓝/橙区分）。
 */
export const OVERLAY_COLOR = "#0e7490";

/**
 * 生成沪深两市量能图：成交额 + 成交量双折线，可选叠加个股成交额。
 *
 * 三条线三个轴：成交额与个股成交额量级差 2–3 个数量级（万亿 vs 十亿），
 * 同轴会把个股压成贴地直线，所以个股单独挂第三根轴。
 *
 * @param {import("./types.js").TurnoverPoint[]} points 逐日序列
 * @param {string} overlayLabel 叠加个股名称；空串表示不叠加
 * @returns {Record<string, unknown>} ECharts option
 */
export function buildTurnoverOption(points, overlayLabel) {
  const dates = points.map((p) => p.date);
  const amounts = points.map((p) => (typeof p.amount === "number" ? p.amount : null));
  const volumes = points.map((p) => (typeof p.volume === "number" ? p.volume : null));
  const overlays = points.map((p) =>
    typeof p.overlayAmount === "number" ? p.overlayAmount : null
  );
  const hasOverlay = Boolean(overlayLabel) && overlays.some((v) => v !== null);

  /** @type {any[]} */
  const series = [
    {
      name: "两市成交额",
      type: "line",
      data: amounts,
      showSymbol: false,
      connectNulls: false,
      lineStyle: { width: 2, color: MARKET_COLOR.price },
      itemStyle: { color: MARKET_COLOR.price },
      yAxisIndex: 0,
      z: 3
    },
    {
      name: "两市成交量",
      type: "line",
      data: volumes,
      showSymbol: false,
      connectNulls: false,
      lineStyle: { width: 1.6, color: MARKET_COLOR.avg },
      itemStyle: { color: MARKET_COLOR.avg },
      yAxisIndex: 1,
      z: 2
    }
  ];
  if (hasOverlay) {
    series.push({
      name: overlayLabel + "成交额",
      type: "line",
      data: overlays,
      showSymbol: false,
      connectNulls: false,
      lineStyle: { width: 1.5, color: OVERLAY_COLOR, type: "dashed" },
      itemStyle: { color: OVERLAY_COLOR },
      yAxisIndex: 2,
      z: 1
    });
  }

  /** @type {any[]} */
  const yAxis = [
    {
      type: "value",
      name: "成交额（亿）",
      nameTextStyle: { color: UI_COLOR.text3, fontSize: 11, align: "left" },
      position: "left",
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: {
        color: UI_COLOR.text3,
        fontSize: 11,
        formatter: function (/** @type {any} */ value) {
          return Number(value).toFixed(0);
        }
      },
      splitLine: { lineStyle: { color: UI_COLOR.split } }
    },
    {
      type: "value",
      name: "成交量（亿手）",
      nameTextStyle: { color: UI_COLOR.text3, fontSize: 11, align: "right" },
      position: "right",
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: UI_COLOR.text3, fontSize: 11 },
      splitLine: { show: false }
    }
  ];
  if (hasOverlay) {
    yAxis.push({
      type: "value",
      name: overlayLabel + "（亿）",
      nameTextStyle: { color: OVERLAY_COLOR, fontSize: 10, align: "right" },
      position: "right",
      offset: 58,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: OVERLAY_COLOR, fontSize: 10 },
      splitLine: { show: false }
    });
  }

  return {
    animation: false,
    textStyle: { fontFamily: FONT },
    grid: { left: 64, right: hasOverlay ? 128 : 72, top: 44, bottom: 36 },
    legend: {
      // 居中：左右两侧都要放轴名（成交额 / 成交量 / 个股成交额），
      // 图例贴任一侧都会和轴名叠在一起
      top: 2,
      left: "center",
      itemWidth: 14,
      itemHeight: 8,
      textStyle: { color: UI_COLOR.text2, fontSize: 11 }
    },
    tooltip: {
      trigger: "axis",
      backgroundColor: UI_COLOR.tooltipBg,
      borderColor: UI_COLOR.axis,
      textStyle: { color: UI_COLOR.text, fontSize: 12 },
      formatter: function (/** @type {any} */ params) {
        const list = Array.isArray(params) ? params : [params];
        if (!list.length) return "";
        const idx = list[0].dataIndex;
        const point = points[idx];
        if (!point) return "";
        const lines = ["<b>" + point.date + "</b>"];
        lines.push("两市成交额：" + fmt(point.amount, " 亿"));
        lines.push("两市成交量：" + fmt(point.volume, " 亿手"));
        if (hasOverlay) {
          lines.push(overlayLabel + "成交额：" + fmt(point.overlayAmount, " 亿"));
          if (typeof point.amount === "number" && typeof point.overlayAmount === "number" && point.amount > 0) {
            lines.push(
              "占两市：" + ((point.overlayAmount / point.amount) * 100).toFixed(3) + "%"
            );
          }
        }
        return lines.join("<br/>");
      }
    },
    // 5 年 1200+ 个点，允许滚轮缩放查看细节
    dataZoom: [{ type: "inside", throttle: 60 }],
    xAxis: {
      type: "category",
      data: dates,
      boundaryGap: false,
      axisLine: { lineStyle: { color: UI_COLOR.axis } },
      axisTick: { show: false },
      axisLabel: { color: UI_COLOR.text3, fontSize: 11, hideOverlap: true }
    },
    yAxis: yAxis,
    series: series
  };
}

/* ===========================================================================
   板块视图（大盘的二级视图）
   ---------------------------------------------------------------------------
   两张图的分工:
     1) 同框对比图：板块指数 / 大盘指数 / 个股价格 / 个股 PE、PB /
        板块平均 PE、PB / 加权 PE、PB 共 9 条线，**按各自首个有效值归一化到 100**
        再共用一个比例尺 —— 点位、股价、PE、PB 量级差几个数量级，不归一化没法同框。
        图例可点击开关，默认只开「板块指数 / 大盘指数 / 个股股价」。
     2) 单指标图：指数、平均 PE/PB、加权 PE/PB 各一张，画自己的折线
        和三条参考线（高估 P80 / 中位 / 低估 P20，等距），与股价 PE/PB 页面同标准。
   =========================================================================== */

/** 板块图配色。 */
export const SECTOR_COLOR = Object.freeze({
  index: "#2f6fed",
  avgPe: "#e8890c",
  avgPb: "#7c3aed",
  weightedPe: "#0e7490",
  weightedPb: "#b45309",
  market: "#64748b",
  stock: "#db2777",
  // 个股 PE/PB 必须与「板块平均 PE/PB」区分开：同框图里四个都默认关闭，
  // 用户勾选后如果颜色相同，根本分不清哪条是个股、哪条是板块平均。
  stockPe: "#a21caf",
  stockPb: "#65a30d",
  high: "#e5484d",
  mid: "#8b95a5",
  low: "#16a34a"
});

/**
 * 单指标折线图（带高估/均值/低估三条参考线）。
 *
 * @param {Array<Record<string, any>>} points 板块数据点
 * @param {string} key 取值字段：close / avgPe / avgPb / weightedPe / weightedPb
 * @param {{high:number|null, avg:number|null, low:number|null, sampleSize:number}} band 估值带
 * @param {{name:string, color:string, digits?:number}} opts 展示配置
 * @returns {Record<string, unknown>} ECharts option
 */
export function buildSectorMetricOption(points, key, band, opts) {
  const rows = points || [];
  const dates = rows.map((p) => p.date);
  const values = rows.map((p) => (typeof p[key] === "number" ? p[key] : null));
  const digits = opts && typeof opts.digits === "number" ? opts.digits : 2;
  const color = (opts && opts.color) || SECTOR_COLOR.index;

  /** @type {number[]} */
  const numeric = values.filter((v) => typeof v === "number");
  /** @type {Array<{key: "high"|"avg"|"low", value: number}>} */
  const lineValues = [];
  /** @type {Array<"high"|"avg"|"low">} */
  const bandKeys = ["high", "avg", "low"];
  bandKeys.forEach((k) => {
    const v = band ? band[k] : null;
    if (typeof v === "number" && Number.isFinite(v)) {
      numeric.push(v);
      lineValues.push({ key: k, value: v });
    }
  });

  // 显式给 min/max 而不是交给 ECharts：估值带是 markLine，不会自动把轴撑开，
  // 参考线可能跑到画布外。但直接写死数据极值又会让端点刻度变成 44.1 / 922.1
  // 这种毛边值，所以先按 1/2/2.5/5 量级对齐到整齐刻度。
  const bounds = niceBounds(numeric, 5);
  // 小数位必须跟着**步长**走：step=0.25 用 1 位会显示成 0.3，step=2.5 用 0 位
  // 会把 42.5 显示成 43，刻度标签和实际网格线全都对不上。
  const axisDecimals = decimalsOf(bounds.step);

  const bandStyle = {
    high: { color: SECTOR_COLOR.high, label: "高估线" },
    avg: { color: SECTOR_COLOR.mid, label: "中位线" },
    low: { color: SECTOR_COLOR.low, label: "低估线" }
  };

  return {
    animation: false,
    textStyle: { fontFamily: FONT },
    grid: { left: 62, right: 74, top: 18, bottom: 30 },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "line" },
      formatter: function (/** @type {any} */ params) {
        const first = params && params[0];
        if (!first) return "";
        const idx = first.dataIndex;
        const point = rows[idx];
        const lines = ["<b>" + (point ? point.date : "") + "</b>"];
        lines.push((opts && opts.name ? opts.name : key) + "：" + fmt(values[idx], ""));
        if (band && typeof band.high === "number") {
          lines.push(
            "高估 " + band.high.toFixed(digits) + " · 中位 " +
              (typeof band.avg === "number" ? band.avg.toFixed(digits) : "—") +
              " · 低估 " + (typeof band.low === "number" ? band.low.toFixed(digits) : "—")
          );
        }
        return lines.join("<br/>");
      }
    },
    xAxis: {
      type: "category",
      data: dates,
      boundaryGap: false,
      axisLine: { lineStyle: { color: UI_COLOR.axis } },
      axisTick: { show: false },
      axisLabel: { color: UI_COLOR.text3, fontSize: 11, hideOverlap: true }
    },
    yAxis: {
      type: "value",
      min: bounds.min,
      max: bounds.max,
      interval: bounds.step,
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { lineStyle: { color: UI_COLOR.split, type: "dashed" } },
      axisLabel: {
        color: UI_COLOR.text3,
        fontSize: 11,
        formatter: function (/** @type {any} */ v) {
          return Number(v).toFixed(axisDecimals);
        }
      }
    },
    series: [
      {
        name: (opts && opts.name) || key,
        type: "line",
        data: values,
        showSymbol: false,
        connectNulls: false,
        lineStyle: { width: 1.6, color: color },
        itemStyle: { color: color },
        areaStyle: { color: color, opacity: 0.06 },
        markLine: {
          silent: true,
          symbol: "none",
          animation: false,
          label: {
            position: "end",
            fontSize: 10,
            formatter: function (/** @type {any} */ item) {
              return item.name;
            }
          },
          data: lineValues.map(function (item) {
            const style = bandStyle[item.key];
            return {
              name: style.label,
              yAxis: item.value,
              lineStyle: { color: style.color, type: "dashed", width: 1, opacity: 0.85 },
              label: { color: style.color }
            };
          })
        }
      }
    ]
  };
}

/**
 * 多指标同框对比图（各序列归一化到 100）。
 *
 * @param {Array<Record<string, any>>} points 板块数据点
 * @param {{stock?: any, market?: any}} overlay 叠加数据
 * @returns {Record<string, unknown>} ECharts option
 */
export function buildSectorOverlayOption(points, overlay) {
  const rows = points || [];
  const stock = overlay && overlay.stock ? overlay.stock : null;
  const market = overlay && overlay.market ? overlay.market : null;

  /**
   * 各序列：date -> 原始值。
   *
   * color 必须显式声明为 string：SECTOR_COLOR 是 Object.freeze 的，属性类型被收窄成
   * 字面量（"#2f6fed"），数组按首元素推断后其它颜色就赋不进去（TS2322）。
   * @type {Array<{key:string, name:string, color:string, selected:boolean, map:Map<string, number>}>}
   */
  const defs = [
    {
      key: "sectorIndex",
      name: "板块指数",
      color: SECTOR_COLOR.index,
      selected: true,
      map: toDateMap(rows, "close")
    }
  ];
  if (market) {
    defs.push({
      key: "marketIndex",
      name: market.name || "大盘指数",
      color: SECTOR_COLOR.market,
      selected: true,
      map: toDateMap(market.points || [], "close")
    });
  }
  if (stock) {
    defs.push({
      key: "stockPrice",
      name: (stock.name || stock.code) + " 股价",
      color: SECTOR_COLOR.stock,
      selected: true,
      map: toDateMap(stock.points || [], "close")
    });
    defs.push({
      key: "stockPe",
      name: (stock.name || stock.code) + " PE",
      color: SECTOR_COLOR.stockPe,
      selected: false,
      map: toDateMap(stock.points || [], "pe")
    });
    defs.push({
      key: "stockPb",
      name: (stock.name || stock.code) + " PB",
      color: SECTOR_COLOR.stockPb,
      selected: false,
      map: toDateMap(stock.points || [], "pb")
    });
  }
  defs.push(
    { key: "avgPe", name: "板块平均 PE", color: SECTOR_COLOR.avgPe, selected: false, map: toDateMap(rows, "avgPe") },
    { key: "avgPb", name: "板块平均 PB", color: SECTOR_COLOR.avgPb, selected: false, map: toDateMap(rows, "avgPb") },
    {
      key: "weightedPe",
      name: "板块加权 PE",
      color: SECTOR_COLOR.weightedPe,
      selected: false,
      map: toDateMap(rows, "weightedPe")
    },
    {
      key: "weightedPb",
      name: "板块加权 PB",
      color: SECTOR_COLOR.weightedPb,
      selected: false,
      map: toDateMap(rows, "weightedPb")
    }
  );

  // 横轴取所有序列日期的并集：个股停牌日板块照常交易，用各自日期会错位
  const dateSet = new Set(rows.map((p) => p.date));
  [stock, market].forEach(function (/** @type {any} */ series) {
    if (!series || !series.points) return;
    series.points.forEach(function (/** @type {any} */ p) {
      dateSet.add(p.date);
    });
  });
  const dates = Array.from(dateSet).sort();

  /** @type {Record<string, boolean>} */
  const selectedMap = {};
  const series = defs.map(function (def) {
    /** @type {number|null} */
    let base = null;
    const values = dates.map(function (day) {
      const raw = def.map.get(day);
      if (typeof raw !== "number" || !Number.isFinite(raw) || raw <= 0) return null;
      if (base === null) base = raw;
      return Number(((raw / base) * 100).toFixed(2));
    });
    selectedMap[def.name] = def.selected;
    return {
      name: def.name,
      type: "line",
      data: values,
      showSymbol: false,
      connectNulls: false,
      lineStyle: { width: 1.6, color: def.color },
      itemStyle: { color: def.color }
    };
  });

  const usable = series.filter(function (s) {
    return s.data.some(function (v) {
      return typeof v === "number";
    });
  });

  return {
    animation: false,
    textStyle: { fontFamily: FONT },
    grid: { left: 52, right: 20, top: 56, bottom: 62 },
    legend: {
      type: "scroll",
      top: 0,
      left: 0,
      right: 0,
      itemWidth: 16,
      itemHeight: 8,
      textStyle: { color: UI_COLOR.text2, fontSize: 11 },
      selected: selectedMap
    },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "line" },
      formatter: function (/** @type {any} */ params) {
        if (!params || !params.length) return "";
        const lines = ["<b>" + params[0].axisValue + "</b>"];
        params.forEach(function (/** @type {any} */ item) {
          if (typeof item.data !== "number") return;
          lines.push(item.marker + item.seriesName + "：" + item.data.toFixed(2));
        });
        lines.push('<span style="color:#8b95a5">首日 = 100，仅比走势不比绝对值</span>');
        return lines.join("<br/>");
      }
    },
    dataZoom: [{ type: "inside", throttle: 60 }],
    xAxis: {
      type: "category",
      data: dates,
      boundaryGap: false,
      axisLine: { lineStyle: { color: UI_COLOR.axis } },
      axisTick: { show: false },
      axisLabel: { color: UI_COLOR.text3, fontSize: 11, hideOverlap: true }
    },
    yAxis: {
      type: "value",
      scale: true,
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { lineStyle: { color: UI_COLOR.split, type: "dashed" } },
      axisLabel: {
        color: UI_COLOR.text3,
        fontSize: 11,
        formatter: function (/** @type {any} */ v) {
          return Number(v).toFixed(0);
        }
      }
    },
    series: usable
  };
}

/**
 * 把 [{date, xxx}] 转成 date -> 数值 的映射（跳过空值）。
 *
 * @param {Array<Record<string, any>>} rows 数据行
 * @param {string} key 字段名
 * @returns {Map<string, number>} 映射
 */
function toDateMap(rows, key) {
  const map = new Map();
  (rows || []).forEach(function (row) {
    const value = row ? row[key] : null;
    if (typeof value === "number" && Number.isFinite(value)) map.set(row.date, value);
  });
  return map;
}

/**
 * 把数值区间扩到整齐刻度上（1/2/2.5/5 × 10^k）。
 *
 * 为什么不复用 chart/axis.js 的 computeAxisRange：那套基于 decimal.js，
 * 要求运行时存在全局 Decimal；板块图是纯展示折线，用原生数值即可，
 * 不必为此把图表模块和 Decimal 运行时绑在一起。
 *
 * @param {number[]} values 参与推导的数值
 * @param {number} [ticks] 期望刻度段数
 * @returns {{min:number, max:number, step:number}} 对齐后的范围与步长
 */
function niceBounds(values, ticks) {
  const usable = (values || []).filter((v) => typeof v === "number" && Number.isFinite(v));
  if (!usable.length) {
    return { min: 0, max: 1, step: 1 };
  }
  let low = Math.min.apply(null, usable);
  let high = Math.max.apply(null, usable);
  if (low === high) {
    const delta = Math.abs(low) * 0.05 || 1;
    low -= delta;
    high += delta;
  } else {
    const pad = (high - low) * 0.06;
    low -= pad;
    high += pad;
  }
  low = Math.max(0, low);
  const raw = (high - low) / (ticks || 5);
  const magnitude = Math.pow(10, Math.floor(Math.log10(raw || 1)));
  const norm = raw / magnitude;
  const nice = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10;
  // 2.5 × 0.1 之类在浮点里可能留下 0.25000000000000006，先抹平再交给 ECharts，
  // 否则刻度会按 interval 逐格累积误差。
  const step = Number((nice * magnitude).toFixed(6));
  // min/max 按步长取整后抹掉浮点毛边（17 × 2.5 可能得到 42.50000000000001），
  // 否则 ECharts 会把它当端点值原样显示。
  const digits = decimalsOf(step);
  return {
    min: Number((Math.floor(low / step) * step).toFixed(digits)),
    max: Number((Math.ceil(high / step) * step).toFixed(digits)),
    step: step
  };
}

/**
 * 一个步长需要几位小数才能精确显示。
 *
 * @param {number} step 步长
 * @returns {number} 小数位数（0~6）
 */
function decimalsOf(step) {
  if (!(step > 0) || !Number.isFinite(step)) return 0;
  let value = step;
  let digits = 0;
  while (digits < 6 && Math.abs(value - Math.round(value)) > 1e-9) {
    value *= 10;
    digits += 1;
  }
  return digits;
}
