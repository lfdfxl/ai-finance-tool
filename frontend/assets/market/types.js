/* ===========================================================================
   大盘数据 —— 类型定义（纯 JSDoc，运行时无产物）
   作者: WorkBuddy   创建/更新时间: 2026-11-27

   字段与后端 app/dto/market.py 一一对应：
     - 卡片类展示值是**已格式化的字符串**，前端不再做算术；
     - 图表序列是数值，直接交给 ECharts。
   =========================================================================== */

/**
 * 一个指数的当日快照。
 *
 * @typedef {object} MarketIndexItem
 * @property {string} code 内部代码，如 SH000001
 * @property {string} name 指数名称
 * @property {string} price 最新点位
 * @property {string} change 涨跌点数（带正负号）
 * @property {string} changePct 涨跌幅百分数（带正负号，不含 %）
 * @property {string} open 今开
 * @property {string} high 最高
 * @property {string} low 最低
 * @property {string} preClose 昨收
 * @property {string} amplitude 振幅百分数
 * @property {string} volume 成交量（亿手）
 * @property {string} amount 成交额（亿元）
 * @property {"up"|"down"|"flat"} direction 涨跌方向
 */

/**
 * 分时图上的一个点。
 *
 * @typedef {object} MarketIntradayPoint
 * @property {string} time HH:MM
 * @property {number} price 点位
 * @property {number|null} avgPrice 均价
 * @property {number|null} volume 该分钟成交量（手）
 */

/**
 * 当日分时序列。
 *
 * @typedef {object} MarketIntraday
 * @property {string} date 交易日
 * @property {number|null} preClose 昨收
 * @property {MarketIntradayPoint[]} points 按时间升序
 */

/**
 * 一根指数日线。
 *
 * @typedef {object} MarketDailyBar
 * @property {string} date 交易日
 * @property {number} open 开
 * @property {number} close 收
 * @property {number} high 高
 * @property {number} low 低
 * @property {number|null} volume 成交量（亿手）
 */

/**
 * 近 N 日日线。
 *
 * @typedef {object} MarketDaily
 * @property {number} days 请求根数
 * @property {MarketDailyBar[]} bars 按日期升序
 */

/**
 * 指数横向汇总。
 *
 * @typedef {object} MarketSummary
 * @property {number} upCount 上涨个数
 * @property {number} downCount 下跌个数
 * @property {number} flatCount 平盘个数
 * @property {string} totalAmount 成交额合计（亿元）
 * @property {string|null} leaderCode 涨幅最大
 * @property {string|null} laggardCode 跌幅最大
 */

/**
 * 数据来源与口径。
 *
 * @typedef {object} MarketMeta
 * @property {string} asOf 取数时间
 * @property {string} tradeDate 分时交易日
 * @property {string} source 数据来源
 * @property {number} cacheTtlSeconds 进程内缓存秒数
 * @property {boolean} isSample 是否示例数据
 * @property {string[]} warnings 降级提示
 * @property {string} disclaimer 免责声明
 */

/**
 * 大盘数据接口的 data 段。
 *
 * @typedef {object} MarketPayload
 * @property {string} selected 当前选中指数代码
 * @property {MarketIndexItem[]} indexes 指数卡片
 * @property {MarketIntraday} intraday 当日分时
 * @property {MarketDaily} daily 近 N 日日线
 * @property {MarketSummary} summary 横向汇总
 * @property {MarketMeta} meta 来源与口径
 */

/**
 * 指数历史 K 线接口的 data 段（日 / 周 / 月）。
 *
 * @typedef {object} MarketKline
 * @property {string} code 指数代码
 * @property {string} name 指数名称
 * @property {"day"|"week"|"month"} period 周期
 * @property {number} limit 请求根数或区间模式取数上限
 * @property {string|null} start 请求的起始日期
 * @property {string|null} end 请求的结束日期
 * @property {string|null} rangeFrom 实际返回的首根日期
 * @property {string|null} rangeTo 实际返回的末根日期
 * @property {MarketDailyBar[]} bars 按日期升序
 * @property {object} meta 取数元信息
 * @property {string} meta.asOf 取数时间
 * @property {string} meta.source 实际命中的数据源
 * @property {string[]} meta.warnings 降级/缓存提示
 * @property {string} meta.disclaimer 免责声明
 */

export {};

/**
 * 量能图上的一个交易日。
 *
 * @typedef {object} TurnoverPoint
 * @property {string} date 交易日
 * @property {number|null} amount 沪深两市成交额，亿元；任一市场缺数据时为空
 * @property {number|null} volume 沪深两市成交量，亿手
 * @property {number|null} overlayAmount 叠加个股成交额，亿元
 */

/**
 * 量能序列接口的 data 段。
 *
 * @typedef {object} MarketTurnover
 * @property {TurnoverPoint[]} points 按日期升序
 * @property {string|null} overlayCode 叠加的个股代码
 * @property {object} meta 取数元信息
 * @property {string} meta.asOf 取数时间
 * @property {number} meta.years 年数
 * @property {string} meta.start 起始日
 * @property {string} meta.end 结束日
 * @property {string} meta.source 来源
 * @property {string[]} meta.indexCodes 参与合计的指数
 * @property {boolean} meta.fromCache 是否未回源
 * @property {string[]} meta.warnings 告警
 * @property {string} meta.disclaimer 免责声明
 */
