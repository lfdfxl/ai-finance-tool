/* ===========================================================================
   同业对比 —— 类型定义（仅 JSDoc typedef，无运行时代码）
   作者: WorkBuddy   创建/更新时间: 2026-10-27
   说明: 与后端 dto/peer.py 的字段一一对应。前端全部按这套结构做类型检查，
         字段若与后端脱节，tsc 会直接报错（契约测试之外的第二道保险）。
   =========================================================================== */

/**
 * 指标元数据（对应后端 MetricSpec）。
 *
 * @typedef {object} PeerMetricSpec
 * @property {string} key 指标键
 * @property {string} label 中文名
 * @property {string} unit 单位
 * @property {string} group 分组
 * @property {"asc"|"desc"|"none"} direction 排名方向
 * @property {boolean} aggregatable 是否有行业基准
 * @property {string} [note] 口径提示
 */

/**
 * 同业排名（对应后端 MetricRank）。
 *
 * @typedef {object} PeerRank
 * @property {number} rank 名次（1 最优）
 * @property {number} total 参与排名的家数
 * @property {string} percentile 0..100，低于该股的同业占比
 */

/**
 * 个股所属行业（对应后端 IndustryBrief）。
 *
 * @typedef {object} PeerIndustryBrief
 * @property {string} boardCode 板块代码
 * @property {string} name 二级行业名
 * @property {string} parentName 一级行业名
 * @property {number} level 层级
 */

/**
 * 对比表中的一只股票（对应后端 PeerStock）。
 *
 * @typedef {object} PeerStock
 * @property {string} code 代码
 * @property {string} name 简称
 * @property {PeerIndustryBrief|null} industry 所属行业
 * @property {string|null} reportPeriod 财报口径
 * @property {string} quoteTime 行情时间
 * @property {Record<string, string|null>} metrics 指标值（字符串）
 * @property {Record<string, PeerRank>} ranks 指标排名
 * @property {Record<string, string>} sources 数据来源
 * @property {string[]} warnings 个股告警
 */

/**
 * 行业基准（对应后端 IndustryBenchmark）。
 *
 * @typedef {object} PeerIndustry
 * @property {string} boardCode 板块代码
 * @property {string} name 行业名
 * @property {string} parentName 一级行业名
 * @property {number} peerCount 成分股家数
 * @property {number} sampled 取到行情的家数
 * @property {Record<string, string|null>} medians 中位数
 * @property {Record<string, string|null>} means 均值
 * @property {string[]} members 成分股代码
 */

/**
 * 接口 data 段（对应后端 PeerCompareData）。
 *
 * @typedef {object} PeerPayload
 * @property {string} asOf 数据日期
 * @property {PeerMetricSpec[]} metrics 指标清单
 * @property {PeerStock[]} stocks 对比标的
 * @property {PeerIndustry[]} industries 行业基准
 * @property {string|null} primaryIndustryCode 主行业
 * @property {string[]} warnings 全局告警
 * @property {Record<string, string>} sources 来源
 * @property {string} disclaimer 免责声明
 * @property {boolean} [fromCache] 是否命中缓存
 */

/**
 * 已选标的。
 *
 * @typedef {object} SelectedStock
 * @property {string} code 代码
 * @property {string} name 简称
 */

export {};
