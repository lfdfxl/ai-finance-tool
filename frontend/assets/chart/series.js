/* ===========================================================================
   AI金融数据工具 —— 折线与估值线的 series 构造
   作者: WorkBuddy   创建/更新时间: 2026-09-15（2026-09-16 改为每指标一根轴）
   依赖: ./constants.js, ./metrics.js, ./types.js(仅类型)

   用途:
     把「三条折线 + 当前指标的估值线」构造成 ECharts series 数组。
     拆出来单独成模块的原因: 折线的激活/参考态、折线挂哪根轴、估值线的取舍规则
     是本页最核心的交互语义, 必须能脱离 DOM 直接做单元测试。

   两条硬约束(需求):
     1. 三条折线永远全部绘制, 谁都不能隐藏 —— 未激活的用**灰色 + 低透明度**
        作为参考, 而不是删掉。它们各自挂到本指标的 Y 轴上(见 METRIC_AXIS_INDEX),
        因此即使量纲差一到两个数量级, 走势也都看得见。
     2. 估值线只画**当前激活指标**的那三条 —— 不允许同时出现 9 条。
        估值线与激活折线同轴(PRICE/PE/PB 各自那根), 否则分位数会画错位置。

   系列 id:
     每条 series 都带稳定的 id(line-PRICE / band-high 之类)。ECharts 在
     setOption 合并更新时用 id 认系列, 这样切换指标只是改样式(以及轴的可见性),
     不会把整条线当成新系列重放一次「从左到右长出来」的入场动画 ——
     这就是需求里「平滑过渡, 不要闪屏」的实现要点。
     轴下标固定绑在指标上(不随激活变化), 也让合并更新更稳。
   =========================================================================== */

import { BAND_COLOR, BAND_KINDS, DIM_OPACITY, METRIC_AXIS_INDEX, METRIC_ORDER, TEXT } from "./constants.js";
import {
  bandLegendName,
  bandValue,
  buildSeriesData,
  curveHasValues,
  metricColor,
  metricLabel
} from "./metrics.js";

/**
 * @typedef {import("./types.js").MetricId} MetricId
 * @typedef {import("./types.js").ChartPoint} ChartPoint
 * @typedef {import("./types.js").BandSet} BandSet
 * @typedef {import("./types.js").ChartMeta} ChartMeta
 * @typedef {import("./types.js").BandKind} BandKind
 */

/** 折线线宽: 激活态更粗, 参考态更细。 */
const LINE_WIDTH_ACTIVE = 2.2;
const LINE_WIDTH_DIM = 1.4;

/** 估值线线宽。 */
const BAND_WIDTH = 1.5;

/** 折线层级: 参考线在下, 激活线在上, 估值线夹在中间。 */
const Z_DIM = 1;
const Z_BAND = 2;
const Z_ACTIVE = 3;

/**
 * 构造三条折线 series。
 *
 * 三条折线**各自用固定本色**(蓝/橙/紫), 未激活的只是压低透明度 ——
 * 旧版把未激活线统一压成灰色, 用户反馈三条线颜色几乎无法区分;
 * 本色 + 半透明既保留主次, 又能一眼认出哪条是 PE 哪条是 PB。
 * 连 itemStyle 一起改的原因: ECharts 的 emphasis(悬停高亮)会回升 itemStyle,
 * 若不改会出现「平时是半透明本色, 一悬停又变回全透明度」的观感割裂。
 *
 * @param {ReadonlyArray<ChartPoint>} points 数据点序列
 * @param {MetricId} activeMetric 当前激活指标
 * @returns {Array<Record<string, unknown>>} 长度恒为 3, 顺序固定为 股价 / PE / PB
 */
export function buildLineSeries(points, activeMetric) {
  return METRIC_ORDER.map(function (metric) {
    const isActive = metric === activeMetric;
    const color = metricColor(metric);          // 本色恒定, 不随激活变化
    const opacity = isActive ? 1 : DIM_OPACITY; // 未激活压透明度, 但保留颜色可辨
    return {
      // 稳定 id: 合并更新时 ECharts 靠它认系列, 避免重放入场动画
      id: "line-" + metric,
      name: metricLabel(metric),
      type: "line",
      // 每指标一根轴: 激活指标那根可见(承载唯一刻度), 另外两根不可见, 只负责
      // 把参考折线按它自己的区间缩放。轴下标固定绑在指标上, 不随激活状态变。
      yAxisIndex: METRIC_AXIS_INDEX[metric],
      showSymbol: false,
      symbol: "circle",
      symbolSize: 6,
      smooth: false,
      // 空点断线, 不补零(需求: 空值不得显示为 0)
      connectNulls: false,
      sampling: "lttb",
      // 折线值始终落在自己那根轴的范围里(由 axis.js 按同一套规则推导),
      // 因此参考折线不会被裁掉; clip 仍保留, 用于兜住异常数据。
      clip: true,
      z: isActive ? Z_ACTIVE : Z_DIM,
      lineStyle: {
        width: isActive ? LINE_WIDTH_ACTIVE : LINE_WIDTH_DIM,
        color: color,
        opacity: opacity
      },
      itemStyle: { color: color, opacity: opacity },
      emphasis: {
        focus: "series",
        lineStyle: { width: isActive ? 2.8 : 2, opacity: 1, color: color },
        itemStyle: { color: color, opacity: 1 }
      },
      data: buildSeriesData(points, metric)
    };
  });
}

/**
 * 构造当前激活指标的估值线 series。
 *
 * 数量恒为 3(高估 / 平均 / 低估), 且只来自当前激活指标 —— 需求不允许出现
 * 「9 条估值线同时显示」。取不到有效值的估值线用全 null 的 data 占位,
 * 视觉上不画线, 且不会出现在图例里(图例项由实际有值的种类决定),
 * 由角标的「该指标无有效估值线」提示接管。
 *
 * 两种形态:
 *   - **股价**: 有 PE Band 曲线时用曲线(逐点不同)。曲线 = 各时点每股收益 ×
 *     区间 PE 的 P80/P50/P20, 在财报披露日台阶移动。水平分位线在趋势股上
 *     没有判别力(整段永远「低估」或整段永远「高估」), 曲线才回答得了
 *     「现在这个倍数该值多少钱」。
 *   - **PE / PB**: 仍是水平分位线。这两个指标本身有均值回归含义,
 *     水平线的「高于即偏贵」成立。
 *
 * 之所以保留空占位而不是直接少返回几条: ECharts 用 id 匹配系列做合并更新,
 * 系列数量变化会让它重放一次入场动画, 切换指标时就会闪一下。
 *
 * @param {ReadonlyArray<string>} dates 横轴日期(与 points 等长)
 * @param {BandSet} bands 估值带集合
 * @param {MetricId} activeMetric 当前激活指标
 * @param {ChartMeta} meta 元信息(提供分位数值用于图例名)
 * @param {import("./types.js").BandCurve|null} [priceBands] 股价空间的 PE Band 曲线
 * @returns {Array<Record<string, unknown>>} 长度恒为 3, 仅含当前激活指标的估值线
 */
export function buildBandSeries(dates, bands, activeMetric, meta, priceBands) {
  /** @type {Array<Record<string, unknown>>} */
  const out = [];
  const curve = activeMetric === "PRICE" ? priceBands || null : null;
  for (const kind of BAND_KINDS) {
    const value = bandValue(bands, activeMetric, kind);
    const flatValue = value === null ? null : Number(value.toString());
    const isCurve = curveHasValues(curve, kind);
    out.push({
      id: "band-" + kind,
      name: bandLegendName(kind, meta, isCurve),
      type: "line",
      // 估值线是激活指标的分位数, 必须与激活折线同轴 —— 挂错轴等于把 P80 画到
      // 别人的量纲上, 位置就全错了。
      yAxisIndex: METRIC_AXIS_INDEX[activeMetric],
      showSymbol: false,
      // silent: 估值线不参与悬停高亮, 避免挡住折线的 emphasis
      silent: true,
      animation: false,
      // 曲线在亏损年份会整段为空(PE<=0 时 EPS 无意义), 必须断开而不是
      // 把缺口两端连成一条直线 —— 那条直线会横穿整个绘图区, 严重误导读数。
      connectNulls: !isCurve,
      clip: true,
      z: Z_BAND,
      lineStyle: { width: BAND_WIDTH, type: "dashed", color: BAND_COLOR[kind] },
      itemStyle: { color: BAND_COLOR[kind] },
      data: isCurve
        ? curve[kind].map(function (raw) {
            return raw === null ? null : Number(raw);
          })
        : dates.map(function () {
            return flatValue;
          })
    });
  }
  return out;
}

/**
 * 构造图例的 data 项。
 *
 * @param {MetricId} activeMetric 当前激活指标
 * @param {ChartMeta} meta 元信息
 * @param {ReadonlyArray<BandKind>} availableBandKinds 实际生成的估值线种类
 * @param {import("./types.js").BandCurve|null} [priceBands] 股价空间的 PE Band 曲线
 * @returns {string[]} 图例项名称(折线 3 项 + 实际存在的估值线)
 */
export function buildLegendData(activeMetric, meta, availableBandKinds, priceBands) {
  /** @type {string[]} */
  const names = METRIC_ORDER.map(function (metric) {
    return metricLabel(metric);
  });
  const curve = activeMetric === "PRICE" ? priceBands || null : null;
  for (const kind of availableBandKinds) {
    names.push(bandLegendName(kind, meta, curveHasValues(curve, kind)));
  }
  return names;
}

/**
 * 构造图例文案格式化函数: 激活指标的折线标注「（当前 Y 轴）」, 另外两条标注
 * 「（参考）」。两个后缀都来自 constants.TEXT。
 *
 * 之所以必须有「（参考）」: 参考折线是按各自区间缩放后绘制的, 与左侧刻度并不同
 * 量纲。图例上不加标记, 用户很容易误以为三条线共用一套刻度。
 *
 * 只改显示文案、不改 series.name —— 若去改 name, ECharts 会认为系列变了,
 * 合并更新时会重新走入场动画(正是要避免的闪屏), 图例与系列的绑定也会断。
 *
 * @param {MetricId} activeMetric 当前激活指标
 * @returns {(name: string) => string} 图例文案格式化函数
 */
export function makeLegendFormatter(activeMetric) {
  const activeName = metricLabel(activeMetric);
  return function (name) {
    if (name === activeName) return name + TEXT.axisActiveSuffix;
    // 估值线(如「高估线 P80」)不属于任何折线, 不加后缀
    const isLine = METRIC_ORDER.some(function (metric) {
      return metricLabel(metric) === name;
    });
    return isLine ? name + TEXT.axisReferenceSuffix : name;
  };
}
