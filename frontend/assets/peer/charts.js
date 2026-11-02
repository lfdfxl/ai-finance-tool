/* ===========================================================================
   同业对比 —— 图表配置（纯函数，可脱离浏览器单测）
   作者: WorkBuddy   创建/更新时间: 2026-10-27
   职责: 由接口 data 段生成 ECharts option：雷达图 / 估值散点 / 归一化走势。
         不触碰 DOM，因此可在 Node 里用 ECharts SSR 渲染并断言。

   口径:
     - 雷达图的「分位」来自后端 ranks[key].percentile（0=同业最低，100=最高）；
       估值维度要反过来（越便宜分越高），故用 100 - percentile；
     - 散点图只用 PE>0 的标的（亏损股 PE 为负，画上去没有意义）；
     - 走势图以每只股票区间内**首个有效收盘价**为 100 做归一化。
   =========================================================================== */

/**
 * @typedef {import("./types.js").PeerPayload} PeerPayload
 * @typedef {import("./types.js").PeerStock} PeerStock
 */

/**
 * 股票配色（最多 6 只）。
 *
 * @type {ReadonlyArray<string>}
 */
export const STOCK_COLORS = Object.freeze([
  "#2f6fed", "#e8890c", "#8b5cf6", "#0e9f6e", "#d64550", "#0e7490"
]);

const FONT = '"PingFang SC", "Microsoft YaHei", system-ui, -apple-system, sans-serif';

/**
 * 雷达图的四个维度（每个维度由若干指标的分位合成）。
 *
 * @type {ReadonlyArray<{key: string, label: string, keys: string[], invert: boolean}>}
 */
export const RADAR_AXES = Object.freeze([
  { key: "valuation", label: "估值（便宜）", keys: ["peTtm", "pb"], invert: true },
  { key: "profit", label: "盈利能力", keys: ["roe", "netMargin", "grossMargin"], invert: false },
  { key: "growth", label: "成长性", keys: ["revenueGrowth", "profitGrowth"], invert: false },
  { key: "scale", label: "规模", keys: ["totalMarketCap"], invert: false }
]);

/**
 * 取某只股票某指标的同业分位。
 *
 * @param {PeerStock} stock 股票对象
 * @param {string} key 指标键
 * @returns {number|null} 0..100；无排名时 null
 */
function percentileOf(stock, key) {
  const rank = stock.ranks ? stock.ranks[key] : undefined;
  if (!rank || rank.percentile === undefined || rank.percentile === null) return null;
  const num = Number(rank.percentile);
  return Number.isFinite(num) ? num : null;
}

/**
 * 求若干分位的均值（忽略缺失）。
 *
 * @param {Array<number|null>} values 分位列表
 * @returns {number|null} 均值
 */
function meanOf(values) {
  // 不用 filter + reduce：strict 模式下 filter 不会自动把 null 收窄成 number，
  // 这里用显式累加，类型与运行时都更直白。
  let sum = 0;
  let count = 0;
  for (const v of values) {
    if (v === null || !Number.isFinite(v)) continue;
    sum += v;
    count += 1;
  }
  return count ? sum / count : null;
}

/**
 * 计算某只股票在某雷达维度上的得分。
 *
 * @param {PeerStock} stock 股票对象
 * @param {{keys: string[], invert: boolean}} axis 维度定义
 * @returns {number|null} 0..100
 */
export function radarScore(stock, axis) {
  const parts = axis.keys.map((k) => {
    const p = percentileOf(stock, k);
    if (p === null) return null;
    return axis.invert ? 100 - p : p;
  });
  const mean = meanOf(parts);
  return mean === null ? null : Math.round(mean * 10) / 10;
}

/**
 * 构造雷达图 option。
 *
 * @param {PeerPayload} payload 接口 data 段
 * @returns {Record<string, unknown>} ECharts option
 */
export function buildRadarOption(payload) {
  const stocks = payload.stocks || [];
  const indicators = RADAR_AXES.map((a) => ({ name: a.label, max: 100, min: 0 }));

  const seriesData = stocks.map((s, i) => {
    const values = RADAR_AXES.map((axis) => {
      const score = radarScore(s, axis);
      return score === null ? 0 : score;
    });
    return {
      name: s.name,
      value: values,
      itemStyle: { color: STOCK_COLORS[i % STOCK_COLORS.length] },
      lineStyle: { color: STOCK_COLORS[i % STOCK_COLORS.length], width: 2 },
      areaStyle: { color: STOCK_COLORS[i % STOCK_COLORS.length], opacity: 0.10 }
    };
  });

  return {
    animation: false,
    color: STOCK_COLORS.slice(),
    title: {
      text: "综合分位（同业对比，越高越好）",
      left: 8,
      top: 6,
      textStyle: { fontSize: 13, fontWeight: 600, color: "#1f2733" }
    },
    tooltip: {
      trigger: "item",
      textStyle: { fontFamily: FONT, fontSize: 12 }
    },
    legend: {
      bottom: 2,
      itemWidth: 14,
      itemHeight: 8,
      textStyle: { fontSize: 11.5, color: "#5b6676", fontFamily: FONT }
    },
    radar: {
      center: ["50%", "54%"],
      radius: "62%",
      indicator: indicators,
      axisName: { color: "#5b6676", fontSize: 11.5, fontFamily: FONT },
      splitLine: { lineStyle: { color: "#e3e8ef" } },
      splitArea: { areaStyle: { color: ["#ffffff", "#fafbfc"] } },
      axisLine: { lineStyle: { color: "#e3e8ef" } }
    },
    series: [{ type: "radar", data: seriesData, symbolSize: 5 }]
  };
}

/**
 * 构造估值散点 option：横轴 PE(TTM)、纵轴净利同比、气泡大小=总市值。
 *
 * @param {PeerPayload} payload 接口 data 段
 * @returns {Record<string, any>} ECharts option
 */
export function buildScatterOption(payload) {
  const stocks = payload.stocks || [];
  const industries = payload.industries || [];
  const singleIndustry = industries.length === 1;

  const series = stocks.map((s, i) => {
    const pe = s.metrics ? Number(s.metrics.peTtm) : NaN;
    const growth = s.metrics ? Number(s.metrics.profitGrowth) : NaN;
    const mcap = s.metrics ? Number(s.metrics.totalMarketCap) : NaN;
    const valid = Number.isFinite(pe) && pe > 0 && Number.isFinite(growth);
    const size = Number.isFinite(mcap) ? Math.max(14, Math.min(52, Math.sqrt(mcap) / 2)) : 18;
    return {
      name: s.name,
      type: "scatter",
      data: valid ? [{ value: [pe, growth], name: s.name }] : [],
      symbolSize: size,
      itemStyle: { color: STOCK_COLORS[i % STOCK_COLORS.length], opacity: 0.85 },
      label: {
        show: valid,
        formatter: s.name,
        position: "top",
        fontSize: 11,
        color: "#5b6676",
        fontFamily: FONT
      }
    };
  });

  /** @type {Record<string, any>} */
  const option = {
    animation: false,
    title: {
      text: "估值 vs 成长（气泡=总市值）",
      left: 8,
      top: 6,
      textStyle: { fontSize: 13, fontWeight: 600, color: "#1f2733" }
    },
    tooltip: {
      trigger: "item",
      textStyle: { fontFamily: FONT, fontSize: 12 },
      /** @param {any} p ECharts 回调参数 */
      formatter: (p) => {
        if (!p.value) return p.seriesName;
        return `${p.seriesName}<br/>PE(TTM) ${p.value[0].toFixed(2)}<br/>净利同比 ${p.value[1].toFixed(2)}%`;
      }
    },
    grid: { left: 58, right: 24, top: 46, bottom: 54 },
    xAxis: {
      type: "value",
      name: "PE(TTM)",
      nameLocation: "middle",
      nameGap: 26,
      nameTextStyle: { fontSize: 11, color: "#8b96a5", fontFamily: FONT },
      scale: true,
      axisLine: { lineStyle: { color: "#cdd5e0" } },
      axisLabel: { fontSize: 10.5, color: "#8b96a5", fontFamily: FONT },
      splitLine: { lineStyle: { color: "#f0f3f7" } }
    },
    yAxis: {
      type: "value",
      name: "净利同比 %",
      nameTextStyle: { fontSize: 11, color: "#8b96a5", fontFamily: FONT },
      scale: true,
      axisLine: { show: false },
      axisLabel: { fontSize: 10.5, color: "#8b96a5", fontFamily: FONT },
      splitLine: { lineStyle: { color: "#f0f3f7" } }
    },
    series
  };

  // 单一行业时画行业中位数十字线，便于判断"贵不贵/快不快"
  if (singleIndustry) {
    const first = industries[0];
    const medianPe = Number(first && first.medians ? first.medians.peTtm : NaN);
    const medianGrowth = Number(
      first && first.medians ? first.medians.profitGrowth : NaN
    );
    if (Number.isFinite(medianPe) || Number.isFinite(medianGrowth)) {
      option.series = option.series.concat([
        {
          name: "行业中位数",
          type: "line",
          // 必须给一个锚点：data 为空时 ECharts 会整条系列跳过，markLine 也不会绘制
          // （实测 SSR 渲染为空）。这里放一个不可见的点，只为承载 markLine。
          data: [[medianPe, medianGrowth]],
          symbolSize: 0,
          lineStyle: { opacity: 0 },
          silent: true,
          markLine: {
            symbol: "none",
            silent: true,
            lineStyle: { color: "#8b96a5", type: "dashed", width: 1 },
            label: { fontSize: 10, color: "#8b96a5", fontFamily: FONT },
            data: [
              Number.isFinite(medianPe)
                ? { xAxis: medianPe, label: { formatter: "PE 中位" } }
                : null,
              Number.isFinite(medianGrowth)
                ? { yAxis: medianGrowth, label: { formatter: "增速中位" } }
                : null
            ].filter(Boolean)
          }
        }
      ]);
    }
  }
  return option;
}

/**
 * 把接口的 points 归一化为「首日=100」的序列。
 *
 * @param {Array<{date:string, price:string|null}>} points 估值图表的 points
 * @returns {Array<{date:string, value:number}>} 归一化序列（跳过缺失）
 */
export function normalizePrices(points) {
  const out = [];
  let base = null;
  for (const p of points || []) {
    const raw = p.price === null || p.price === undefined ? NaN : Number(p.price);
    if (!Number.isFinite(raw) || raw <= 0) continue;
    if (base === null) base = raw;
    out.push({ date: p.date, value: Math.round((raw / base) * 10000) / 100 });
  }
  return out;
}

/**
 * 把多只股票的归一化序列对齐到同一组日期（取并集，缺失为 null）。
 *
 * @param {Array<{name:string, series:Array<{date:string,value:number}>}>} items 序列
 * @returns {{dates:Array<string>, series:Array<object>}} 对齐后的数据
 */
export function alignSeries(items) {
  const dates = Array.from(
    new Set(items.flatMap((it) => it.series.map((p) => p.date)))
  ).sort();

  const series = items.map((it, i) => {
    const map = new Map(it.series.map((p) => [p.date, p.value]));
    return {
      name: it.name,
      type: "line",
      data: dates.map((d) => (map.has(d) ? map.get(d) : null)),
      showSymbol: false,
      connectNulls: true,
      lineStyle: { width: 1.8, color: STOCK_COLORS[i % STOCK_COLORS.length] },
      itemStyle: { color: STOCK_COLORS[i % STOCK_COLORS.length] }
    };
  });
  return { dates, series };
}

/**
 * 构造归一化走势 option。
 *
 * @param {Array<{name:string, series:Array<{date:string,value:number}>}>} items 序列
 * @param {string} [rangeLabel] 区间文案
 * @returns {Record<string, unknown>} ECharts option
 */
export function buildPriceOption(items, rangeLabel) {
  const { dates, series } = alignSeries(items);
  return {
    animation: false,
    title: {
      text: `近一年走势（首日=100）${rangeLabel ? " · " + rangeLabel : ""}`,
      left: 8,
      top: 6,
      textStyle: { fontSize: 13, fontWeight: 600, color: "#1f2733" }
    },
    tooltip: {
      trigger: "axis",
      textStyle: { fontFamily: FONT, fontSize: 12 }
    },
    legend: {
      bottom: 2,
      itemWidth: 14,
      itemHeight: 8,
      textStyle: { fontSize: 11.5, color: "#5b6676", fontFamily: FONT }
    },
    grid: { left: 52, right: 24, top: 46, bottom: 56 },
    xAxis: {
      type: "category",
      data: dates,
      boundaryGap: false,
      axisLine: { lineStyle: { color: "#cdd5e0" } },
      axisLabel: { fontSize: 10.5, color: "#8b96a5", fontFamily: FONT },
      axisTick: { show: false }
    },
    yAxis: {
      type: "value",
      scale: true,
      axisLine: { show: false },
      axisLabel: { fontSize: 10.5, color: "#8b96a5", fontFamily: FONT },
      splitLine: { lineStyle: { color: "#f0f3f7" } }
    },
    series: series.concat([
      {
        name: "基准 100",
        type: "line",
        data: dates.map(() => 100),
        showSymbol: false,
        silent: true,
        lineStyle: { color: "#cdd5e0", type: "dashed", width: 1 },
        itemStyle: { color: "#cdd5e0" }
      }
    ])
  };
}
