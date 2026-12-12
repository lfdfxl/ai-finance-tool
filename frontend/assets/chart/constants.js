/* ===========================================================================
   AI金融数据工具 —— 图表常量与可调参数
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: ./types.js(仅类型)

   用途:
     图表渲染用到的配色、指标标识、坐标轴算法参数、以及少数需要显式开关的
     业务判定, 全部集中在这里。渲染逻辑不得再散落魔法数字。

   注意:
     METRIC 的取值必须与后端 app/domain/enums.py 的 Metric 枚举完全一致,
     前端不新增、不改名, 以免破坏接口契约。
   =========================================================================== */

/** 指标标识。取值与后端 Metric 枚举一一对应。 */
export const METRIC = Object.freeze({
  /** 股价(复权收盘价) */
  PRICE: "PRICE",
  /** 市盈率(TTM) */
  PE: "PE",
  /** 市净率(MRQ) */
  PB: "PB"
});

/**
 * 图例与折线的固定顺序: 股价、PE、PB。渲染时顺序不变, 便于 ECharts 原地更新系列。
 * @type {readonly import("./types.js").MetricId[]}
 */
export const METRIC_ORDER = Object.freeze(["PRICE", "PE", "PB"]);

/**
 * 默认激活指标。
 * 需求明确: 进入页面、切换股票 / 复权方式 / 时间范围后都重置为「股价」。
 * @type {import("./types.js").MetricId}
 */
export const DEFAULT_METRIC = "PRICE";

/**
 * 指标 -> Y 轴下标。**每个指标固定占一根轴, 下标不随激活状态变化。**
 *
 * 为什么需要三根轴(而不是一根):
 *   股价(上千)、PE / PB(十几) 量纲差一到两个数量级。若把三条折线塞进同一根轴,
 *   非激活折线会整条落到可视区之外 —— 画了等于没画。因此让每条折线用**自己**的
 *   轴, 各自按自身区间缩放, 三条线的走势才都能看清。
 *
 * 为什么下标记在指标上而不是「激活的排第 0」:
 *   固定下标让 series 的 yAxisIndex 在切换指标时保持不变, ECharts 走合并更新时
 *   不必把系列重新挂到另一根轴上, 切换更稳。
 *
 * 重要约束(由 option.js 与单元测试共同保证):
 *   任一时刻**只有激活指标那一根轴可见**(show !== false), 另外两根一律 show:false,
 *   不渲染轴名 / 刻度 / 分割线 / axisPointer。因此图上永远只有一套权威刻度,
 *   不会出现「双 Y 轴各说各话」的误导。
 * @type {Readonly<Record<import("./types.js").MetricId, number>>}
 */
export const METRIC_AXIS_INDEX = Object.freeze({ PRICE: 0, PE: 1, PB: 2 });

/**
 * 折线配色。每个指标一个固定色, 不随激活状态变化 ——
 * 变化的是「激活时用本色, 未激活时统一压成灰色低透明度」。
 */
export const LINE_COLOR = Object.freeze({
  PRICE: "#2f6fed", // 蓝
  PE: "#e8890c",    // 橙
  PB: "#8b5cf6"     // 紫
});

/**
 * 非激活折线的不透明度。
 * 未激活折线**保留各自本色**(蓝/橙/紫), 只压透明度 —— 用户反馈统一灰色
 * 无法区分三条线。0.45 是「能认出颜色、又不抢当前指标」的平衡点。
 */
export const DIM_OPACITY = 0.45;

/** 估值线配色。三条估值线只服务于当前激活指标, 因此不按指标变色。 */
export const BAND_COLOR = Object.freeze({
  high: "#e5484d", // 高估 红
  avg: "#8b96a5",  // 平均 灰
  low: "#16a34a"   // 低估 绿
});

/**
 * 估值线种类与顺序: 高估、平均、低估。
 * @type {readonly import("./types.js").BandKind[]}
 */
export const BAND_KINDS = Object.freeze(["high", "avg", "low"]);

/** 估值线图例名的前缀文案。分位数值由 meta 提供, 不再写死 80/50/20。 */
export const BAND_LABEL = Object.freeze({
  high: "高估线",
  // 中位数, 不是算术平均 —— 位置由分布偏度决定, 不保证居中于 P20–P80
  avg: "中位线",
  low: "低估线"
});

/**
 * 股价 tab 用 PE Band 曲线时的轨道名。
 * 曲线是「EPS × 固定 PE 倍数」, 语义是三档倍数轨道, 不是分位线, 文案必须区分。
 */
export const BAND_BAND_LABEL = Object.freeze({
  high: "上轨",
  avg: "中轨",
  low: "下轨"
});

/** 界面文案。集中管理, 避免同一句话在多个文件里各写一遍。 */
export const TEXT = Object.freeze({
  /** 角落角标前缀 */
  hintPrefix: "当前指标：",
  /** 图例里给「当前 Y 轴」对应折线加的后缀 */
  axisActiveSuffix: "（当前 Y 轴）",
  /** 图例里给参考折线加的后缀(非激活指标) */
  axisReferenceSuffix: "（参考）",
  /**
   * 角标下的参考折线说明。
   * 必须保留: 参考折线按各自区间缩放后才能看清走势, 若不说明, 用户会以为
   * 三条线是同一套刻度, 从而误判「PE 和股价差不多高」。
   */
  referenceNote: "另两条为参考折线（按各自区间缩放，仅看走势）",
  /** 当前激活指标在范围内没有可用数据 */
  noData: "该指标暂无数据",
  /** 当前激活指标的估值线无法计算(样本全为非正值或被剔除) */
  noBand: "该指标无有效估值线",
  /** 空值占位符。需求明确: 空值显示该符号, 不显示 0。 */
  missing: "—"
});

/** 通用界面配色(与 app.css 的 CSS 变量保持一致)。 */
export const UI_COLOR = Object.freeze({
  text: "#1f2733",
  text2: "#5b6676",
  text3: "#8b96a5",
  axis: "#cdd5e0",
  split: "#eef1f5",
  tooltipBg: "rgba(255,255,255,.97)"
});

/**
 * 激活指标在范围内没有可用数据时, Y 轴使用的占位范围。
 * 需求要求「Y 轴保留占位」: 网格与坐标轴照常渲染, 保证参考折线仍可悬停读取,
 * 因此这里给一个稳定的中性区间, 而不是 [0, 0] 这种会触发 ECharts 退化的值。
 */
export const EMPTY_AXIS_RANGE = Object.freeze({ min: "0", max: "1" });

/** Y 轴期望的刻度行数。niceStep 会据此把步长收敛到 1/2/2.5/5/10 量级。 */
export const AXIS_TARGET_TICKS = 5;

/** Y 轴上下留白比例(相对数据跨度), 避免折线贴着网格上下沿。 */
export const AXIS_PAD_RATIO = "0.06";

/** 十进制定标的缩放步数上限, 防止异常数值导致 while 循环失控。 */
export const MAX_SCALE_STEPS = 40;

/**
 * 需要显式开关的业务判定。
 *
 * treatNonPositivePeAsMissing:
 *   PE ≤ 0 在估值语义上没有意义(亏损股), 需求要求这类值在 tooltip 显示「—」。
 *   为了让「折线走势 / Y 轴范围 / tooltip」三者始终一致(否则会出现线上有值、
 *   悬停却是「—」的矛盾), 这里把非正 PE 统一按「缺失」处理:
 *   折线断开、不参与 Y 轴范围、tooltip 显示「—」。原始字符串仍保留在
 *   payload.points 中, 未被改写, 需要改回「照原值绘制」时把此开关置 false 即可。
 *   仅对 PE 生效; PB 为负(净资产为负)是真实信息, 照常绘制与展示。
 */
export const SETTINGS = Object.freeze({
  treatNonPositivePeAsMissing: true
});
