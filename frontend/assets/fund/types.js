/* ===========================================================================
   基金模块 —— 类型定义（仅 JSDoc typedef，无运行时代码）
   作者: WorkBuddy   创建/更新时间: 2026-11-08

   说明: 与后端 app/dto/fund.py、app/dto/dca.py 的字段一一对应。
         前端一律按这套结构做类型检查；字段若与后端脱节，tsc 会直接报错
         （契约测试之外的第二道保险）。
   =========================================================================== */

/**
 * 净值口径。取值与后端 FundNavChartQuery.navType 完全一致。
 * @typedef {"CUMULATIVE"|"UNIT"|"ADJUSTED"} NavType
 */

/**
 * 历史位置分区。
 * @typedef {"LOW"|"MID"|"HIGH"|"UNKNOWN"} ZoneKey
 */

/**
 * 净值序列上的一个点。净值一律是 Decimal 字符串，缺失为 null（**不补零**）。
 *
 * @typedef {object} FundPoint
 * @property {string} date 交易日 YYYY-MM-DD
 * @property {string|null} unit 单位净值
 * @property {string|null} cumulative 累计净值
 * @property {string|null} adjusted 复权净值
 * @property {string|null} ma120 120 日均线
 * @property {string|null} ma250 250 日均线
 */

/**
 * 历史位置带（P80 / 中位 / P20，中位取高低轨中点以保证三条线等距）。
 *
 * @typedef {object} FundBands
 * @property {string|null} high P80 偏高线
 * @property {string|null} avg 中位线（高低轨中点）
 * @property {string|null} low P20 偏低线
 * @property {number} sampleSize 参与计算的样本数
 * @property {number} filteredOut 被剔除的样本数
 */

/**
 * 当前净值在历史区间中的位置。
 *
 * @typedef {object} FundPosition
 * @property {string|null} currentPercentile 分位（0~100）
 * @property {ZoneKey} zone 分区
 * @property {string} zoneLabel 分区文案
 * @property {string|null} latestValue 最新值
 * @property {string} note 口径提示
 */

/**
 * 走势图元信息。
 *
 * @typedef {object} FundMeta
 * @property {NavType} navType 当前口径
 * @property {string} navTypeLabel 口径中文名
 * @property {string} highPercentile P80 阈值
 * @property {string} lowPercentile P20 阈值
 * @property {string} source 主数据源
 * @property {Record<string, unknown>} sources 各字段来源
 * @property {boolean} fromCache 是否来自本地缓存
 * @property {boolean} isSample 是否示例数据
 * @property {string} start 区间起
 * @property {string} end 区间止
 * @property {number} pointCount 点数
 * @property {string|null} dataDate 最新净值日
 * @property {string|null} inceptionDate 成立日
 * @property {Record<string, unknown>} maWindows 均线窗口
 * @property {string[]} warnings 告警
 */

/**
 * 净值走势接口的 data 段（validateFundPayload 之后）。
 *
 * @typedef {object} FundPayload
 * @property {{code: string, name: string, category: string}} fund 基金
 * @property {FundPoint[]} points 净值序列
 * @property {FundBands} bands 分位带
 * @property {FundPosition} position 当前位置
 * @property {FundMeta} meta 元信息
 * @property {string} disclaimer 免责声明
 */

/**
 * 搜索命中的一只基金（validateFundHits 之后）。
 *
 * @typedef {object} FundHit
 * @property {string} code 代码
 * @property {string} name 名称
 * @property {string} category 分类
 * @property {string} pinyin 拼音
 * @property {string} matchType 命中方式
 */

/**
 * 搜索接口的 data 段。
 *
 * @typedef {object} FundHits
 * @property {FundHit[]} items 命中列表
 * @property {number} total 命中总数（可能大于 items.length）
 * @property {string[]} warnings 告警
 */

/**
 * 当前选中的基金（本地状态，只留渲染要用的三个字段）。
 *
 * @typedef {object} FundSelection
 * @property {string} code 代码
 * @property {string} name 名称
 * @property {string} category 分类
 */

/**
 * 档案卡里的一个键值对。
 *
 * @typedef {object} FundProfileItem
 * @property {string} k 键
 * @property {string} v 值（缺失为「—」，绝不补零）
 * @property {string} tone 涨跌配色（"up" / "down" / ""）
 */

/**
 * 档案卡的一组。
 *
 * @typedef {object} FundProfileSection
 * @property {string} title 组标题
 * @property {FundProfileItem[]} items 键值对
 */

/**
 * 档案卡展示模型（buildProfileModel 的返回值）。
 *
 * @typedef {object} FundProfileModel
 * @property {string} name 基金名
 * @property {string} sub 副标题
 * @property {{nav: string, growth: string|null, tone: string, date: string|null}} headline 摘要行
 * @property {FundProfileSection[]} sections 分组
 * @property {string[]} holdings 前十大重仓股代码
 * @property {string} note 脚注
 */

/**
 * 基金档案（validateFundProfile 之后）。
 *
 * @typedef {object} FundProfile
 * @property {string} code 代码
 * @property {string} name 名称
 * @property {boolean} fromCache 是否来自本地缓存
 * @property {string[]} topHoldings 前十大重仓股代码
 * @property {string[]} warnings 告警
 * @property {string|null} category 分类
 * @property {string|null} inceptionDate 成立日（首个净值日）
 * @property {string|null} latestNavDate 最新净值日
 * @property {string|null} unitNav 最新单位净值
 * @property {string|null} cumulativeNav 最新累计净值
 * @property {string|null} dailyGrowth 最新日涨跌
 * @property {string|null} return1m 近 1 月
 * @property {string|null} return3m 近 3 月
 * @property {string|null} return6m 近 6 月
 * @property {string|null} return1y 近 1 年
 * @property {string|null} fundScale 基金规模（亿元）
 * @property {string|null} scaleAsOf 规模报告期
 * @property {string|null} manager 现任基金经理
 * @property {string|null} managerStar 经理星级
 * @property {string|null} managerWorkTime 经理任职年限
 * @property {string|null} managerFundSize 经理管理规模
 * @property {string|null} originalFee 原申购费率
 * @property {string|null} currentFee 当前申购费率
 * @property {string|null} minPurchase 最小申购金额
 * @property {string|null} stockRatio 股票占净比
 * @property {string|null} bondRatio 债券占净比
 * @property {string|null} cashRatio 现金占净比
 * @property {string|null} institutionRatio 机构持有比例
 * @property {string|null} personalRatio 个人持有比例
 * @property {string|null} performanceScore 业绩评价分
 * @property {string|null} source 数据来源
 * @property {string|null} disclaimer 免责声明
 */

/* ------------------------------------------------------------------ 定投 */

/**
 * 回测曲线上的一个采样点。
 *
 * @typedef {object} DcaCurvePoint
 * @property {string} date 采样日
 * @property {string} invested 累计投入
 * @property {string} value 持仓市值
 */

/**
 * 方案编辑态的字段（前端表单状态）。金额是 number，便于输入框处理。
 *
 * @typedef {object} DcaPlanDraft
 * @property {string} id 方案 id
 * @property {string} frequency 频率
 * @property {string} strategy 扣款策略
 * @property {number} baseAmount 每期金额
 * @property {number} weekday 扣款周几
 * @property {number} dayOfMonth 扣款日（号）
 * @property {string} indexCode 参考指数
 * @property {number} maWindow 均线周期
 * @property {string} intensity 档位强度
 * @property {string} dividendMode 分红方式
 */

/**
 * 提交给回测接口的方案（金额已是 number）。
 *
 * @typedef {object} DcaPlanRequest
 * @property {string} id 方案 id
 * @property {string} frequency 频率
 * @property {string} strategy 策略
 * @property {number} baseAmount 每期金额
 * @property {number} weekday 扣款周几
 * @property {number} dayOfMonth 扣款日
 * @property {string} indexCode 参考指数
 * @property {number} maWindow 均线周期
 * @property {string} intensity 档位强度
 * @property {string} dividendMode 分红方式
 */

/**
 * 一个方案的回测结果。
 *
 * @typedef {object} DcaPlan
 * @property {string} id 方案 id
 * @property {string} label 展示名
 * @property {string} frequency 频率
 * @property {string} strategy 策略
 * @property {string} invested 累计投入
 * @property {string} finalValue 期末市值
 * @property {string} profit 总收益
 * @property {string} returnRate 总收益率（%）
 * @property {string|null} annualized 年化 XIRR（%），缺失为 null
 * @property {string} maxDrawdown 最大回撤（%）
 * @property {number} contributions 扣款期数
 * @property {string} avgAmount 单期均值
 * @property {string} minAmount 单期最小
 * @property {string} maxAmount 单期最大
 * @property {string} dividendCash 分红现金
 * @property {DcaCurvePoint[]} curve 曲线
 * @property {string[]} warnings 告警
 */

/**
 * 多起点稳健性统计。
 *
 * @typedef {object} DcaRobust
 * @property {number} windows 窗口数
 * @property {string} avgReturnRate 平均收益率
 * @property {string} bestRate 最好
 * @property {string} worstRate 最差
 * @property {string|null} winRateVsFixed 跑赢定额的比例
 */

/**
 * 机会成本基准。
 *
 * @typedef {object} DcaBenchmark
 * @property {string} annualRate 年化假设
 * @property {string} invested 投入
 * @property {string} finalValue 期末
 * @property {string} profit 收益
 * @property {string} returnRate 收益率
 * @property {string} note 说明
 */

/**
 * 资产状态（描述性指标，不是估值判断）。
 *
 * @typedef {object} DcaAssetState
 * @property {string|null} latestNav 最新复权净值
 * @property {string|null} currentDrawdown 距历史高点回撤
 * @property {string|null} aboveMa250 相对 250 日均线
 * @property {string|null} return1y 近 1 年
 * @property {string|null} return3y 近 3 年
 * @property {string|null} volatility1y 近 1 年年化波动
 * @property {boolean} trendLike 是否趋势型
 * @property {string} hint 提示
 */

/**
 * 回测元信息。
 *
 * @typedef {object} DcaMeta
 * @property {string} start 区间起
 * @property {string} end 区间止
 * @property {number} tradeDays 净值日数
 * @property {string} navField 计价序列
 * @property {string} navSource 净值来源
 * @property {string} indexSource 指数来源
 * @property {string[]} indexCodes 指数代码
 * @property {string} scheduleRule 扣款规则
 * @property {string} rateRule 费率规则
 * @property {string[]} warnings 告警
 */

/**
 * 定投回测接口的 data 段（validateDcaPayload 之后）。
 *
 * @typedef {object} DcaPayload
 * @property {{code: string, name: string, category: string}} fund 基金
 * @property {DcaMeta} meta 元信息
 * @property {DcaPlan[]} plans 方案结果
 * @property {Record<string, DcaRobust>} robust 稳健性统计
 * @property {DcaBenchmark|null} benchmark 机会成本基准
 * @property {DcaAssetState|null} assetState 资产状态
 * @property {{bestPlanId: string|null, note: string, disclaimer: string}} comparison 对比结论
 * @property {string} disclaimer 免责声明
 */

export {};
