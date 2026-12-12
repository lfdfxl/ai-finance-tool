/* ===========================================================================
   AI金融数据工具 —— 图表共享类型
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: 无(纯类型声明, 无运行时导出)

   用途:
     把图表模块共用的 JSDoc 类型集中在一处。各模块用
     `@param {import("./types.js").MetricId}` 引用, 避免类型定义散落。
     本文件不含任何运行时代码, `export {}` 只是让它成为模块以便被 import。
   =========================================================================== */

export {};

/**
 * 指标标识。与后端契约 Metric 枚举同名同序, 前端不新增取值。
 * @typedef {"PRICE"|"PE"|"PB"} MetricId
 */

/**
 * 指标在 points[] 上对应的字段名。
 * @typedef {"price"|"pe"|"pb"} MetricField
 */

/**
 * 市场标识。与后端契约名字一致; 展示用「A股 / 港股」。
 * @typedef {"A_SHARE"|"HK"} MarketId
 */

/**
 * 估值线的种类。对应后端 BandValues 的三个字段。
 * @typedef {"high"|"avg"|"low"} BandKind
 */

/**
 * 图表标的信息。
 * @typedef {object} ChartStock
 * @property {MarketId} market 市场
 * @property {string} code 证券代码
 * @property {string} name 证券名称
 * @property {string} currency 币种, 如 CNY / HKD
 */

/**
 * 一个交易日的数据点。数值一律是十进制字符串, null 表示数据源缺失。
 * @typedef {object} ChartPoint
 * @property {string} date 交易日 YYYY-MM-DD
 * @property {string|null} price 复权收盘价
 * @property {string|null} pe PE(TTM)
 * @property {string|null} pb PB(MRQ)
 */

/**
 * 单个指标的三条估值线。
 * @typedef {object} BandValues
 * @property {string|null} high 高估线(P80)
 * @property {string|null} avg 平均线(P50)
 * @property {string|null} low 低估线(P20)
 * @property {number} sampleSize 参与计算的有效样本数
 * @property {number} filteredOut 被剔除的样本数(非正/缺失/抽样/极端值)
 * @property {string|null} current 区间内最后一个有效值
 * @property {string|null} currentPercentile 当前值在样本中的分位(0~1)
 * @property {string|null} zScore 当前值相对样本均值的标准差倍数
 */

/**
 * 三个指标各自的估值带。
 * @typedef {object} BandSet
 * @property {BandValues} price
 * @property {BandValues} pe
 * @property {BandValues} pb
 */

/**
 * 口径元信息。除 adjustLabel 外都用可选声明: 后端允许只增字段,
 * 前端必须能在旧响应缺字段时降级, 而不是抛异常。
 * @typedef {object} ChartMeta
 * @property {string} adjustLabel 复权方式中文文案
 * @property {string} peDefinition PE 口径, 默认 TTM
 * @property {string} pbDefinition PB 口径, 默认 MRQ
 * @property {string|null} [highPercentile] 高分位, 如 "0.8"
 * @property {string|null} [lowPercentile] 低分位, 如 "0.2"
 * @property {string} [bandMethod] QUANTILE / NORMAL
 * @property {string|null} [bandNote] 样本口径说明, 原样展示
 * @property {boolean} [isSample] 是否示例数据
 * @property {string} [peGranularity] DAILY / REPORT_PERIOD / UNAVAILABLE
 * @property {string} [pbGranularity] DAILY / REPORT_PERIOD / UNAVAILABLE
 * @property {boolean} [fromCache] 是否命中缓存
 * @property {string} [source] 数据来源标识
 * @property {string} [dataDate] 数据最新交易日
 */

/**
 * 股价空间的 PE Band 曲线, 与 points 等长, null 表示该点无有效 PE。
 * 与 BandSet 的区别: BandSet 是三条常数(区间分位), 这里是三条曲线。
 * @typedef {object} BandCurve
 * @property {ReadonlyArray<string|null>} high 高估倍数对应的价格
 * @property {ReadonlyArray<string|null>} avg 中位倍数对应的价格
 * @property {ReadonlyArray<string|null>} low 低估倍数对应的价格
 * @property {Record<string, string|null>} [peMultiples] 三条曲线所用的 PE 倍数
 */

/**
 * 校验并归一化之后的图表响应, 结构上等价于后端 ValuationChartData.data。
 * @typedef {object} ChartPayload
 * @property {ChartStock} stock
 * @property {ReadonlyArray<ChartPoint>} points
 * @property {BandSet} bands
 * @property {BandCurve|null} [priceBands] PE Band 曲线, 旧响应可能缺失
 * @property {ChartMeta} meta
 */

/**
 * 渲染指标文案所需的上下文。
 * @typedef {object} MetricContext
 * @property {string} currency 币种
 * @property {string} adjustLabel 复权方式中文文案
 * @property {string} peDefinition PE 口径
 * @property {string} pbDefinition PB 口径
 */
