/* ===========================================================================
   同业对比 —— 表格模型（纯函数，可脱离浏览器单测）
   作者: WorkBuddy   创建/更新时间: 2026-10-27
   职责: 把 /api/v1/stocks/peer-compare 的 data 段转成「行 × 列」的渲染模型。
         不做任何 DOM 操作、不发请求，因此可直接用 node --test 断言。
   =========================================================================== */

/** 指标分组的展示顺序与中文名。 */
/** @type {Readonly<Record<string, string>>} */
export const GROUP_LABELS = Object.freeze({
  quote: "行情",
  scale: "规模",
  valuation: "估值",
  profit: "盈利",
  growth: "成长",
  solvency: "财务结构"
});

/** 分组顺序（与后端 METRIC_SPECS 的分组一致）。 */
/** @type {ReadonlyArray<string>} */
export const GROUP_ORDER = Object.freeze([
  "quote", "scale", "valuation", "profit", "growth", "solvency"
]);

/**
 * @typedef {import("./types.js").PeerPayload} PeerPayload
 * @typedef {import("./types.js").PeerRank} PeerRank
 */

/**
 * 表格的一列（一只股票）。
 *
 * @typedef {object} TableColumn
 * @property {string} code 代码
 * @property {string} name 简称
 * @property {string} industryName 行业名
 * @property {string} industryCode 板块代码
 * @property {number} peerCount 行业成分股数
 * @property {string} reportPeriod 财报口径
 */

/**
 * 表格的一个单元格。
 *
 * @typedef {object} TableCell
 * @property {string} text 展示文本
 * @property {string} [sub] 次要说明
 * @property {string} [key] 指标键
 * @property {string|null} [value] 原始值
 * @property {string} [unit] 单位
 * @property {string} [rank] 排名徽标
 * @property {string|null} [percentile] 分位
 * @property {"up"|"down"|null} [tone] 涨跌色调
 * @property {boolean} [missing] 是否缺失
 * @property {string} [median] 所属行业中位数（无则为空串）
 */

/**
 * 一个指标行。
 *
 * @typedef {object} TableRow
 * @property {string} key 指标键
 * @property {string} label 中文名
 * @property {string} unit 单位
 * @property {string} direction 排名方向
 * @property {boolean} aggregatable 是否有行业基准
 * @property {TableCell[]} cells 各股票取值（cells[i].median 为该公司所属行业中位数）
 */

/**
 * 一个分组。
 *
 * @typedef {object} TableGroup
 * @property {string} key 分组键
 * @property {string} label 分组名
 * @property {TableRow[]} rows 指标行
 */

/**
 * 表格渲染模型。
 *
 * @typedef {object} TableModel
 * @property {TableColumn[]} columns 列
 * @property {Array<{label: string, cells: TableCell[]}>} metaRows 表头信息行
 * @property {TableGroup[]} groups 指标分组
 * @property {boolean} multiIndustry 是否跨行业
 * @property {boolean} hasIndustry 是否有行业数据
 */

/** 涨跌着色方向：这些指标按正负号着色（涨红跌绿）。 */
const SIGNED_KEYS = new Set(["changePct", "revenueGrowth", "profitGrowth"]);

/**
 * 把数值字符串格式化为展示文本。
 *
 * @param {string|null|undefined} value 接口下发的字符串
 * @param {string} unit 单位
 * @returns {string} 展示文本（缺失为「—」）
 */
/**
 * @param {string|null|undefined} value 接口下发的字符串
 * @param {string} unit 单位
 * @returns {string} 展示文本
 */
export function formatValue(value, unit) {
  if (value === null || value === undefined || value === "") return "—";
  return unit ? `${value}${unit}` : String(value);
}

/**
 * 判断单元格的涨跌色调。
 *
 * @param {string} key 指标键
 * @param {string|null} value 数值字符串
 * @returns {"up"|"down"|null} up=红 / down=绿 / null=不著色
 */
/**
 * @param {string} key 指标键
 * @param {string|null|undefined} value 数值字符串
 * @returns {"up"|"down"|null} 涨跌色调
 */
export function toneOf(key, value) {
  if (!SIGNED_KEYS.has(key) || value === null || value === undefined) return null;
  const num = Number(value);
  if (!Number.isFinite(num) || num === 0) return null;
  return num > 0 ? "up" : "down";
}

/**
 * 排名徽标文案。
 *
 * @param {{rank:number,total:number}|undefined} rank 排名对象
 * @returns {string} 如 ``5/14``；无排名返回空串
 */
/**
 * @param {PeerRank|undefined} rank 排名
 * @returns {string} 如 ``5/14``
 */
export function rankText(rank) {
  if (!rank || !rank.rank || !rank.total) return "";
  return `${rank.rank}/${rank.total}`;
}

/**
 * 构造表格模型。
 *
 * 行分三类：
 *   1. ``meta``：所属行业、财报口径等表头信息；
 *   2. ``group``：分组标题；
 *   3. ``metric``：指标行，cells 与 columns 一一对应。
 *
 * @param {object} payload 接口 data 段
 * @returns {{
 *   columns: Array<object>,
 *   metaRows: Array<object>,
 *   groups: Array<object>,
 *   multiIndustry: boolean,
 *   hasIndustry: boolean
 * }} 渲染模型
 */
/**
 * @param {PeerPayload} payload 接口 data 段
 * @returns {TableModel} 渲染模型
 */
export function buildTableModel(payload) {
  const specs = payload.metrics || [];
  const stocks = payload.stocks || [];
  const industries = payload.industries || [];
  const byBoard = new Map(industries.map((i) => [i.boardCode, i]));

  const columns = stocks.map((s) => {
    const board = s.industry ? byBoard.get(s.industry.boardCode) : null;
    return {
      code: s.code,
      name: s.name,
      industryName: s.industry ? s.industry.name : "—",
      industryCode: s.industry ? s.industry.boardCode : "",
      peerCount: board ? board.peerCount : 0,
      reportPeriod: s.reportPeriod || "—"
    };
  });

  const multiIndustry = new Set(
    columns.map((c) => c.industryCode).filter(Boolean)
  ).size > 1;

  const metaRows = [
    {
      label: "所属行业",
      cells: columns.map((c) => ({ text: c.industryName, sub: c.peerCount ? `${c.peerCount} 只` : "" }))
    },
    {
      label: "财报口径",
      cells: columns.map((c) => ({ text: c.reportPeriod }))
    }
  ];

  const groups = [];
  for (const groupKey of GROUP_ORDER) {
    const rows = specs
      .filter((spec) => spec.group === groupKey)
      .map((spec) => {
        // 行业中位数**直接跟着个股值**：形如 20.72（25.11）。
        // 理由：放表格底部时用户要来回扫视才能比较；并排一眼就能看出贵/便宜、好在哪。
        // 每只股票用它**自己所属行业**的中位数，跨行业对比时也不会串味。
        const cells = stocks.map((s) => {
          const value = s.metrics ? s.metrics[spec.key] : null;
          const rank = s.ranks ? s.ranks[spec.key] : undefined;
          const board =
            spec.aggregatable && s.industry ? byBoard.get(s.industry.boardCode) : null;
          const medianRaw = board ? board.medians[spec.key] : null;
          return {
            key: spec.key,
            value: value === undefined ? null : value,
            text: formatValue(value, ""),
            unit: spec.unit || "",
            rank: rankText(rank),
            percentile: rank ? rank.percentile : null,
            tone: toneOf(spec.key, value),
            missing: value === null || value === undefined,
            median:
              medianRaw === null || medianRaw === undefined ? "" : String(medianRaw)
          };
        });

        return {
          key: spec.key,
          label: spec.label,
          unit: spec.unit || "",
          direction: spec.direction,
          aggregatable: !!spec.aggregatable,
          cells
        };
      });
    if (rows.length) groups.push({ key: groupKey, label: GROUP_LABELS[groupKey] || groupKey, rows });
  }

  return {
    columns,
    metaRows,
    groups,
    multiIndustry,
    hasIndustry: industries.length > 0
  };
}

/**
 * 判断是否为「非交易时段快照」。
 *
 * 盘前（集合竞价开始前）腾讯返回的行情里，最新价等于昨收、涨跌幅为 0，
 * 成交额/换手率/量比也都是 0。若不提示，用户会以为数据取错了。
 *
 * @param {PeerPayload} payload 接口 data 段
 * @returns {boolean} 所有标的的成交额与换手率都为 0 时返回 true
 */
export function isPreOpenSnapshot(payload) {
  const stocks = payload.stocks || [];
  if (!stocks.length) return false;
  return stocks.every((s) => {
    const m = s.metrics || {};
    const amount = m.amount === null || m.amount === undefined ? null : Number(m.amount);
    const turnover =
      m.turnoverRate === null || m.turnoverRate === undefined ? null : Number(m.turnoverRate);
    /** @param {number|null} v 数值 */
    const zero = (v) => v === null || v === 0;
    return zero(amount) && zero(turnover);
  });
}

/**
 * 生成「行业概览」文案。
 *
 * @param {object} payload 接口 data 段
 * @returns {Array<{name:string, text:string}>} 每个行业一行
 */
/**
 * @param {PeerPayload} payload 接口 data 段
 * @returns {Array<{name: string, text: string}>} 行业概览
 */
export function industrySummary(payload) {
  return (payload.industries || []).map((ind) => {
    const parts = [`${ind.peerCount} 只成分股`];
    if (ind.medians && ind.medians.peTtm) parts.push(`PE 中位 ${ind.medians.peTtm}`);
    if (ind.medians && ind.medians.pb) parts.push(`PB 中位 ${ind.medians.pb}`);
    if (ind.medians && ind.medians.changePct) parts.push(`涨跌中位 ${ind.medians.changePct}%`);
    return { name: ind.name, text: parts.join(" · ") };
  });
}
