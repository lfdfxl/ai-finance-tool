/* ===========================================================================
   AI金融数据工具 —— Y 轴：范围推导与轴配置
   作者: WorkBuddy   创建/更新时间: 2026-09-15（2026-09-16 增加参考折线的隐藏轴）
   依赖: ./constants.js, ./decimal.js, ./metrics.js, ./types.js(仅类型)

   用途:
     全图共有三根 Y 轴(每指标一根, 见 constants.METRIC_AXIS_INDEX), 但
     **任一时刻只有一根可见** —— 也就是当前激活指标那一根。它的取值范围由
     该指标自己的数值单独决定。

   为什么每根轴的 min/max 都必须自己算:
     ECharts 默认按挂在同一根轴上的所有 series 的极值算范围。三条折线量纲不同
     (股价上千、PE/PB 十几), 混在一根轴上算出来的范围会把 PE/PB 压成贴底的
     直线 —— 这正是要修掉的毛病。因此:
       - 激活指标的轴: 由该指标的折线 + 它的三条估值线推导, 可见, 承载唯一刻度;
       - 另外两个指标的轴: 各自由**该指标自己的折线**推导, 一律 show:false,
         只用来把参考折线按各自区间缩放, 让走势可读。
     参考折线因此不与可见刻度对齐(需求明确允许): 不裁剪数据、不改轴、
     也不改写折线数值, 悬停仍能读到真实数值(tooltip 取的是数据, 不是轴)。

   精度:
     范围、步长、上下界全部在 Decimal 上推导; 只有在最后交给 ECharts 时
     才转成 JS number(渲染器内部就是浮点, 这一步无法避免)。轴刻度文案由
     Decimal 重新格式化, 因此不会出现 1699.9999999999998 这类脏刻度。
   =========================================================================== */

import { AXIS_PAD_RATIO, AXIS_TARGET_TICKS, EMPTY_AXIS_RANGE, UI_COLOR } from "./constants.js";
import {
  alignCeil,
  alignFloor,
  formatFixed,
  getDecimal,
  maxOf,
  minOf,
  niceStep,
  toDecimalOrNull
} from "./decimal.js";
import { metricAxisName, metricColor, metricDecimals } from "./metrics.js";

/**
 * @typedef {import("./types.js").MetricId} MetricId
 * @typedef {import("./types.js").MetricContext} MetricContext
 * @typedef {import("./types.js").BandKind} BandKind
 *
 * @typedef {object} AxisRange
 * @property {Decimal} min 下界(已对齐到步长)
 * @property {Decimal} max 上界(已对齐到步长)
 * @property {Decimal} step 刻度步长
 * @property {boolean} isEmpty 当前指标是否没有可用数据(此时为占位范围)
 */

/**
 * 由当前激活指标的数值推导 Y 轴范围。
 *
 * 同一个函数既用于可见轴, 也用于参考折线的隐藏轴 —— 两边口径一致, 参考折线
 * 才会和激活折线一样"按自己的区间铺满绘图区", 走势可直接对比。
 *
 * @param {ReadonlyArray<Decimal>} values 该指标的可展示数值
 * @param {ReadonlyArray<Decimal|null>} bandValues 该指标的三条估值线(参考折线传空数组)
 * @returns {AxisRange} 对齐后的范围; 无可用数据时返回占位范围且 isEmpty=true
 *
 * @example
 *   // 股价 1400~1900 -> { min: 1400, max: 1900, step: 100, isEmpty: false }
 *   computeAxisRange([new Decimal("1400"), new Decimal("1900")], []);
 */
export function computeAxisRange(values, bandValues) {
  const DecimalCtor = getDecimal();

  /** @type {Decimal[]} */
  const samples = [];
  for (const value of values) samples.push(value);
  // 估值线是同指标的分位数, 按定义不会超出数据极值, 纳入计算只是让范围推导
  // 对「只剩估值线、折线全空」这类异常数据也保持稳健。
  for (const value of bandValues) {
    if (value !== null) samples.push(value);
  }

  if (samples.length === 0) {
    const placeholderMin = toDecimalOrNull(EMPTY_AXIS_RANGE.min) || new DecimalCtor(0);
    const placeholderMax = toDecimalOrNull(EMPTY_AXIS_RANGE.max) || new DecimalCtor(1);
    return {
      min: placeholderMin,
      max: placeholderMax,
      step: placeholderMax.minus(placeholderMin),
      isEmpty: true
    };
  }

  let low = minOf(samples);
  let high = maxOf(samples);

  if (low.eq(high)) {
    // 只有一个点, 或区间内所有值相同: 以自身为基准撑开, 否则跨度为零算不出步长。
    // 基准取绝对值, 0 则退化为 1, 保证涨开量恒为正。
    const base = low.abs().isZero() ? new DecimalCtor(1) : low.abs();
    const delta = base.times("0.05");
    low = low.minus(delta);
    high = high.plus(delta);
  } else {
    const pad = high.minus(low).times(AXIS_PAD_RATIO);
    low = low.minus(pad);
    high = high.plus(pad);
  }

  const rawStep = high.minus(low).div(AXIS_TARGET_TICKS);
  const step = rawStep.lte(0) ? new DecimalCtor(1) : niceStep(rawStep);
  return {
    min: alignFloor(low, step),
    max: alignCeil(high, step),
    step: step,
    isEmpty: false
  };
}

/**
 * 构造非激活指标的「参考折线专用」隐藏 Y 轴。
 *
 * 它的唯一职责是把**该指标自己的数值区间**映射到绘图区高度, 让参考折线以
 * 可辨认的走势出现在图上。它必须什么都不画 —— 因此除了 show:false, 还要把
 * axisLine / axisTick / axisLabel / splitLine / axisPointer 全部显式关掉:
 * ECharts 对 value 轴的 splitLine 默认是**开**的, 不关就会多出一套网格线,
 * 看起来像又出现了第二根轴的刻度。
 *
 * 刻意不接受 metric / ctx: 隐藏轴不显示轴名与刻度文案, 也就不需要小数位与
 * 币种口径 —— 少几个参数就不可能出现"参考轴用了别人的口径"这类错误。
 *
 * @param {AxisRange} range 该指标自己的范围(由 computeAxisRange 推导)
 * @returns {Record<string, unknown>} ECharts yAxis 配置(隐藏, 仅用于缩放)
 */
export function buildReferenceYAxis(range) {
  return {
    type: "value",
    show: false,
    min: Number(range.min.toString()),
    max: Number(range.max.toString()),
    interval: Number(range.step.toString()),
    axisLine: { show: false },
    axisTick: { show: false },
    axisLabel: { show: false },
    splitLine: { show: false },
    axisPointer: { show: false }
  };
}

/**
 * 构造轴刻度文案格式化函数。
 *
 * 轴刻度值是 ECharts 用浮点算出来的, 可能是 19.999999999999996 这种值;
 * 统一用 Decimal 重新做定点格式化把它还原成 20.00。
 *
 * @param {number} dp 小数位
 * @returns {(value: number|string) => string} 格式化函数
 */
export function makeAxisLabelFormatter(dp) {
  return function (value) {
    const parsed = toDecimalOrNull(value === null || value === undefined ? null : String(value));
    if (parsed === null) return String(value);
    return formatFixed(parsed, dp);
  };
}

/**
 * 构造**可见** Y 轴配置(激活指标那一根)。
 *
 * 它是图上唯一承载刻度的轴: 轴名、刻度文案、分割线都只由它提供。
 * 与之配对的另外两根轴由 buildReferenceYAxis 生成, 一律不可见。
 *
 * @param {MetricId} metric 当前激活指标
 * @param {MetricContext} ctx 渲染上下文
 * @param {AxisRange} range 已推导的范围
 * @returns {Record<string, unknown>} ECharts yAxis 配置(可见的那一根)
 */
export function buildYAxis(metric, ctx, range) {
  const dp = metricDecimals(metric, ctx);
  return {
    type: "value",
    name: metricAxisName(metric, ctx),
    nameLocation: "end",
    nameGap: 14,
    nameTextStyle: {
      color: metricColor(metric),
      fontSize: 11.5,
      fontWeight: 600,
      padding: [0, 0, 4, 0]
    },
    position: "left",
    // 显式上下界 + 步长: 三者都由 Decimal 推导, 保证刻度落在整齐的数值上。
    min: Number(range.min.toString()),
    max: Number(range.max.toString()),
    interval: Number(range.step.toString()),
    axisLine: { show: true, lineStyle: { color: UI_COLOR.axis } },
    axisTick: { show: false },
    axisLabel: {
      color: UI_COLOR.text3,
      fontSize: 11.5,
      formatter: makeAxisLabelFormatter(dp)
    },
    splitLine: { lineStyle: { color: UI_COLOR.split } }
  };
}
