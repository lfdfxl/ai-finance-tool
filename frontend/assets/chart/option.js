/* ===========================================================================
   AI金融数据工具 —— ECharts option 组装（纯函数）
   作者: WorkBuddy   创建/更新时间: 2026-09-15（2026-09-16 改为每指标一根轴）
   依赖: ./axis.js, ./series.js, ./tooltip.js, ./metrics.js, ./constants.js

   用途:
     把「已校验的响应 + 当前激活指标」组装成完整的 ECharts option。
     本模块不碰 DOM、不碰 state, 同样的入参永远得到同样的出参 ——
     这让「只有一根可见轴 / 三条折线各挂各的轴 / 只有三条估值线 /
     tooltip 恒显三值」这些硬性约束可以用普通单元测试直接断言 option 结构,
     不必依赖浏览器。

   本模块集中体现本期改动的四条约束:
     1. yAxis 恒为 3 项, 与 METRIC_ORDER 一一对应, 且**恰好一根可见**
        (show !== false) —— 即当前激活指标那根, 图上永远只有一套权威刻度;
     2. 三条折线的 yAxisIndex 各自等于本指标的轴下标; 估值线跟激活指标同轴;
     3. 估值线只来自当前激活指标, 不允许出现 9 条;
     4. tooltip 与激活指标无关, 永远展示股价 / PE / PB 三值。
   =========================================================================== */

import { BAND_KINDS, METRIC_AXIS_INDEX, METRIC_ORDER, UI_COLOR } from "./constants.js";
import {
  bandSampleSize,
  bandStat,
  bandValue,
  curveHasValues,
  displayValuesOf,
  metricHintText
} from "./metrics.js";
import { computeAxisRange, buildYAxis, buildReferenceYAxis } from "./axis.js";
import { toDecimalOrNull } from "./decimal.js";
import {
  buildBandSeries,
  buildLegendData,
  buildLineSeries,
  makeLegendFormatter
} from "./series.js";
import { buildTooltipHtml } from "./tooltip.js";

/**
 * @typedef {import("./types.js").MetricId} MetricId
 * @typedef {import("./types.js").ChartPayload} ChartPayload
 * @typedef {import("./types.js").ChartPoint} ChartPoint
 * @typedef {import("./types.js").MetricContext} MetricContext
 * @typedef {import("./types.js").BandKind} BandKind
 *
 * @typedef {object} ChartState
 * @property {MetricContext} ctx 渲染上下文
 * @property {string} hint 图表角标文案
 * @property {boolean} noData 当前激活指标在范围内无可用数据
 * @property {boolean} noBand 当前激活指标无有效估值线
 * @property {number} bandCount 实际绘制的估值线条数(0 ~ 3)
 * @property {number} lineCount 实际绘制的折线条数(恒为 3)
 * @property {number} referenceCount 另外两个指标里**确实有数据**的条数(0 ~ 2)
 * @property {number} pointCount 数据点总数
 * @property {number} visiblePointCount 当前激活指标可展示的点数
 * @property {number} bandSampleSize 当前激活指标估值线的有效样本数
 * @property {string|null} bandCurrent 统计口径指标的最后一个有效值
 * @property {string|null} bandPercentile 该值在样本中的分位(0~1)
 * @property {string|null} bandZScore 该值相对样本均值的标准差倍数
 * @property {MetricId} bandStatMetric 上面三个统计量取自哪个指标
 */

/**
 * 取角标统计量应使用的指标。
 *
 * 股价 tab 画的是 PE Band 曲线, 曲线完全由 PE 的水平决定; 若角标仍报股价分位,
 * 用户会拿一个与曲线无关的数字去对照曲线位置。因此股价 tab 改为报 PE 的
 * 当前值与分位 —— 那才是「现在处在什么估值水平」的直接答案。
 *
 * @param {MetricId} activeMetric 当前激活指标
 * @param {ChartPayload} payload 已校验的响应
 * @returns {MetricId} 统计量来源指标
 */
function bandStatMetricOf(activeMetric, payload) {
  return activeMetric === "PRICE" && payload.priceBands ? "PE" : activeMetric;
}

/**
 * 由响应里的标的信息与口径元信息构造渲染上下文。
 *
 * @param {ChartPayload} payload 已校验的响应
 * @returns {MetricContext} 渲染上下文
 */
export function buildContext(payload) {
  return {
    currency: payload.stock.currency,
    adjustLabel: payload.meta.adjustLabel,
    peDefinition: payload.meta.peDefinition,
    pbDefinition: payload.meta.pbDefinition
  };
}

/**
 * 取当前激活指标的估值线值, 用于范围推导。
 *
 * 股价 tab 若存在 PE Band 曲线, 必须把**曲线上每一个点**纳入范围 ——
 * 曲线在财报台阶上可能远超折线的极值(尤其 EPS 低而倍数高的年份),
 * 只取三条常数的位置会让曲线顶部被裁掉。
 *
 * @param {ChartPayload} payload 已校验的响应
 * @param {MetricId} activeMetric 当前激活指标
 * @returns {Array<Decimal|null>} 参与范围推导的估值线数值
 */
function collectBandValues(payload, activeMetric) {
  const curve = activeMetric === "PRICE" ? payload.priceBands : null;
  if (curve) {
    const out = [];
    for (const kind of BAND_KINDS) {
      const list = curve[kind];
      if (!list) continue;
      for (const raw of list) {
        const parsed = toDecimalOrNull(raw);
        if (parsed !== null) out.push(parsed);
      }
    }
    return out;
  }
  return BAND_KINDS.map(function (kind) {
    return bandValue(payload.bands, activeMetric, kind);
  });
}

/**
 * 组装三根 Y 轴: 顺序与 METRIC_ORDER 一致, 下标 = METRIC_AXIS_INDEX[metric]。
 *
 *   - 激活指标那根: 可见, 承载唯一一套刻度(轴名 / 刻度文案 / 分割线);
 *   - 另外两根: show:false, 只把该指标的折线按它自己的区间铺满绘图区,
 *     让参考折线的走势看得清, 同时不产生任何刻度或网格。
 *
 * 每根轴的范围都由该指标**自己的**数值推导(激活轴额外纳入它的三条估值线),
 * 因此不存在"用别人的量纲算范围"的情况。
 *
 * @param {ChartPayload} payload 已校验的响应
 * @param {MetricId} activeMetric 当前激活指标
 * @returns {Array<Record<string, unknown>>} 长度恒为 3 的 yAxis 数组
 */
export function buildAxes(payload, activeMetric) {
  const ctx = buildContext(payload);
  return METRIC_ORDER.map(function (metric) {
    const isActive = metric === activeMetric;
    const range = computeAxisRange(
      displayValuesOf(payload.points, metric),
      // 估值线只画激活指标的三条, 因此也只有它的轴需要把估值线纳入范围
      isActive ? collectBandValues(payload, activeMetric) : []
    );
    return isActive ? buildYAxis(metric, ctx, range) : buildReferenceYAxis(range);
  });
}

/**
 * 取当前激活指标的轴(唯一可见的那根)。
 *
 * 测试与调试时常需要它; 放在这里可以避免各处重复写下标换算。
 *
 * @param {Array<Record<string, unknown>>} axes buildAxes 的结果
 * @param {MetricId} metric 指标
 * @returns {Record<string, unknown>} 该指标对应的轴配置
 */
export function axisOfMetric(axes, metric) {
  const index = METRIC_AXIS_INDEX[metric];
  const axis = axes[index];
  // 下标由 METRIC_AXIS_INDEX 与 buildAxes 的返回长度共同保证存在;
  // 这里显式兜一手(fail fast), 免得将来改成可变长度时静默返回 undefined。
  if (axis === undefined) {
    throw new Error("缺少指标 " + metric + " 的 Y 轴（下标 " + index + "）");
  }
  return axis;
}

/**
 * 取当前激活指标里实际有值的估值线种类。
 *
 * @param {ChartPayload} payload 已校验的响应
 * @param {MetricId} activeMetric 当前激活指标
 * @returns {BandKind[]} 有值的估值线种类
 */
function availableBandKinds(payload, activeMetric) {
  /** @type {BandKind[]} */
  const out = [];
  const curve = activeMetric === "PRICE" ? payload.priceBands : null;
  for (const kind of BAND_KINDS) {
    // 股价 tab 只要有曲线数据就算「有估值线」: 曲线由 PE 分位换算而来,
    // 与价格序列自身的分位是否为空无关。
    const present = curve
      ? curveHasValues(curve, kind)
      : bandValue(payload.bands, activeMetric, kind) !== null;
    if (present) out.push(kind);
  }
  return out;
}

/**
 * 描述当前激活指标下的图表状态(角标文案、空态提示、系列条数)。
 *
 * 单独抽出来的原因: 空态与「无有效估值线」这两条边界是需求点名要求的行为,
 * 需要能直接断言, 而不用去解析 option 的样式。
 *
 * @param {ChartPayload} payload 已校验的响应
 * @param {MetricId} activeMetric 当前激活指标
 * @returns {ChartState} 图表状态描述
 *
 * @example
 *   // 全是亏损的 PE 序列
 *   describeChartState(payload, "PE").noData; // true
 *   describeChartState(payload, "PE").noBand; // true
 */
export function describeChartState(payload, activeMetric) {
  const ctx = buildContext(payload);
  const values = displayValuesOf(payload.points, activeMetric);
  const bandKinds = availableBandKinds(payload, activeMetric);
  const statMetric = bandStatMetricOf(activeMetric, payload);
  return {
    ctx: ctx,
    hint: metricHintText(activeMetric, ctx),
    noData: values.length === 0,
    noBand: bandKinds.length === 0,
    bandCount: bandKinds.length,
    lineCount: 3,
    // 参考折线的条数: 只有真有数据的指标才画得出线, 全为空的指标不该让角标
    // 去解释"按各自区间缩放"(图上根本没有那条线)。
    referenceCount: METRIC_ORDER.filter(function (metric) {
      return metric !== activeMetric && displayValuesOf(payload.points, metric).length > 0;
    }).length,
    pointCount: payload.points.length,
    visiblePointCount: values.length,
    bandSampleSize: bandSampleSize(payload.bands, statMetric),
    bandCurrent: bandStat(payload.bands, statMetric, "current"),
    bandPercentile: bandStat(payload.bands, statMetric, "currentPercentile"),
    bandZScore: bandStat(payload.bands, statMetric, "zScore"),
    bandStatMetric: statMetric
  };
}

/**
 * 构造 tooltip 回调。
 *
 * 回调里只取 dataIndex, 其余全部从 payload 现取 —— 这样「三条折线 + 若干估值线」
 * 谁先谁后都不影响 tooltip 内容, 也保证三值恒显与激活指标无关。
 *
 * @param {ChartPayload} payload 已校验的响应
 * @param {MetricId} activeMetric 当前激活指标
 * @param {MetricContext} ctx 渲染上下文
 * @returns {(params: unknown) => string} ECharts tooltip formatter
 */
export function makeTooltipFormatter(payload, activeMetric, ctx) {
  return function (params) {
    const index = firstDataIndex(params);
    if (index === null) return "";
    const point = payload.points[index];
    if (point === undefined) return "";
    return buildTooltipHtml({
      point: point,
      bands: payload.bands,
      meta: payload.meta,
      activeMetric: activeMetric,
      ctx: ctx,
      priceBands: payload.priceBands || null,
      index: index
    });
  };
}

/**
 * 从 ECharts 的 axis 触发器参数中取数据点下标。
 *
 * 入参声明为 unknown 是有意的: ECharts 的回调参数在类型上不可信,
 * 真实项目中遇到过 params 为空数组 / 元素为 null 的情况, 这里显式收窄,
 * 拿不到就返回空字符串而不是抛错, 避免一次悬停把整个页面搞崩。
 *
 * @param {unknown} params ECharts 回调参数
 * @returns {number|null} 合法下标, 否则 null
 */
function firstDataIndex(params) {
  if (!Array.isArray(params) || params.length === 0) return null;
  const first = params[0];
  if (typeof first !== "object" || first === null) return null;
  const raw = /** @type {Record<string, unknown>} */ (first)["dataIndex"];
  if (typeof raw !== "number" || !Number.isInteger(raw) || raw < 0) return null;
  return raw;
}

/**
 * 组装完整的 ECharts option。
 *
 * @param {ChartPayload} payload 已校验的响应
 * @param {MetricId} activeMetric 当前激活指标
 * @returns {Record<string, unknown>} ECharts option(纯数据, 可直接 setOption)
 *
 * @example
 *   const option = buildChartOption(payload, "PE");
 *   option["yAxis"].filter((a) => a["show"] !== false).length; // 1 —— 只有一根可见轴
 */
export function buildChartOption(payload, activeMetric) {
  const ctx = buildContext(payload);
  const points = payload.points;
  const dates = points.map(function (point) {
    return point.date;
  });

  const lineSeries = buildLineSeries(points, activeMetric);
  const bandSeries = buildBandSeries(
    dates,
    payload.bands,
    activeMetric,
    payload.meta,
    payload.priceBands || null
  );
  const legendData = buildLegendData(
    activeMetric,
    payload.meta,
    availableBandKinds(payload, activeMetric),
    payload.priceBands || null
  );

  return {
    // 入场动画 380ms, 指标切换的更新动画 340ms(略短于入场)。
    // 之所以更新比入场更短: 切换指标时用户正在主动操作, 要的是「立刻跟手」,
    // 而不是慢慢滑过去; 真正负责「不闪屏」的不是时长, 而是 series 的稳定 id
    // —— 它让 ECharts 走合并更新, 只改样式与轴的可见性, 不重放折线生长动画。
    animation: true,
    animationDuration: 380,
    animationDurationUpdate: 340,
    animationEasingUpdate: "cubicOut",
    // 绘图区宽度与单轴版保持一致: 隐藏轴不渲染刻度, 因此不需要额外留位置。
    // top 预留两行: 第 1 行图例(顶部居中), 第 2 行 Y 轴名称(贴着网格上沿)。
    grid: { left: 68, right: 32, top: 84, bottom: 62, containLabel: false },
    legend: {
      top: 6,
      left: "center",
      itemGap: 16,
      itemWidth: 20,
      itemHeight: 10,
      textStyle: { color: UI_COLOR.text2, fontSize: 12 },
      // 不指定全局 icon: 让折线用实线图例、估值线用虚线图例, 二者天然可区分。
      // 若写死 icon(如 roundRect), 虚实区分就丢了。
      formatter: makeLegendFormatter(activeMetric),
      data: legendData
    },
    tooltip: {
      trigger: "axis",
      confine: true,
      backgroundColor: UI_COLOR.tooltipBg,
      borderColor: UI_COLOR.axis,
      borderWidth: 1,
      padding: [10, 12],
      textStyle: { color: UI_COLOR.text, fontSize: 12.5 },
      axisPointer: {
        type: "line",
        lineStyle: { color: UI_COLOR.text3, width: 1, type: "dashed" }
      },
      formatter: makeTooltipFormatter(payload, activeMetric, ctx)
    },
    xAxis: {
      type: "category",
      boundaryGap: false,
      data: dates,
      axisLine: { lineStyle: { color: UI_COLOR.axis } },
      axisTick: { show: false },
      axisLabel: {
        color: UI_COLOR.text3,
        fontSize: 11.5,
        hideOverlap: true,
        formatter: formatMonthLabel
      },
      splitLine: { show: false }
    },
    // 三根轴(每指标一根), 但任一时刻只有激活指标那根可见。
    // 之所以不是单个对象: 参考折线必须有自己的量纲才能看清走势, 否则会整条
    // 落到可视区之外。隐藏轴不渲染轴名/刻度/分割线, 因此不存在第二套刻度。
    yAxis: buildAxes(payload, activeMetric),
    series: lineSeries.concat(bandSeries)
  };
}

/**
 * 横轴只显示年月, 减少刻度拥挤。
 *
 * @param {number|string} value 刻度原始值
 * @returns {string} YYYY-MM
 */
export function formatMonthLabel(value) {
  return String(value).slice(0, 7);
}
