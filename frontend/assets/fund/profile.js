/* ===========================================================================
   基金档案卡展示模型（纯函数，便于单测）
   把后端一堆 optional 字符串整理成分组的 key-value，并标注涨跌配色。
   A 股习惯：涨（正收益）红、跌（负收益）绿。
   =========================================================================== */

const DASH = "—";

/**
 * @param {unknown} v 原始值
 * @returns {string|null} 带 % 的文案；缺失返回 null（不补 0）
 */
function pct(v) {
  return v === null || v === undefined || v === "" ? null : v + "%";
}

/** 数值方向 -> CSS tone。非数值或 0 返回空串。
 *
 * @param {unknown} v 原始值
 * @returns {string} "up" / "down" / ""
 */
export function toneOf(v) {
  if (v === null || v === undefined || v === "") return "";
  const n = Number(v);
  if (!Number.isFinite(n) || n === 0) return "";
  return n > 0 ? "up" : "down";
}

/** 拼装档案卡模型。
 *
 * @param {import("./types.js").FundProfile} p 已收窄的档案
 * @returns {import("./types.js").FundProfileModel} 展示模型
 */
export function buildProfileModel(p) {
  /** @param {string} k 键 @param {unknown} v 值 @param {string} [tone] 配色 */
  const item = (k, v, tone) => ({
    k,
    v: v === null || v === undefined || v === "" ? DASH : String(v),
    tone: tone || ""
  });
  /** @param {string} k 键 @param {unknown} v 值 */
  const signed = (k, v) => item(k, pct(v), toneOf(v));

  const managerExtra = [
    p.managerStar ? p.managerStar + "星" : "",
    p.managerWorkTime || "",
    p.managerFundSize || ""
  ].filter(Boolean).join(" · ");

  const fee = p.currentFee !== null && p.currentFee !== ""
    ? p.currentFee + "%" + (p.originalFee ? "（原 " + p.originalFee + "%）" : "")
    : null;

  const sections = [
    {
      title: "基本信息",
      items: [
        item("基金代码", p.code),
        item("基金分类", p.category),
        item("成立日（首个净值日）", p.inceptionDate),
        item("最新净值日", p.latestNavDate),
        item("最新单位净值", p.unitNav),
        item("最新累计净值", p.cumulativeNav)
      ]
    },
    {
      title: "阶段收益（第三方快照，以基金公司公告为准）",
      items: [
        signed("近 1 月", p.return1m),
        signed("近 3 月", p.return3m),
        signed("近 6 月", p.return6m),
        signed("近 1 年", p.return1y),
        signed("最新日涨跌", p.dailyGrowth),
        item("业绩评价分", p.performanceScore)
      ]
    },
    {
      title: "规模与基金经理（最近报告期）",
      items: [
        item("基金规模", p.fundScale ? p.fundScale + " 亿元" : null),
        item("规模报告期", p.scaleAsOf),
        item("现任基金经理", p.manager),
        item("经理信息", managerExtra || null),
        item("最小申购金额", p.minPurchase ? p.minPurchase + " 元" : null),
        item("当前申购费率", fee)
      ]
    },
    {
      title: "资产配置与持有人结构（最近报告期）",
      items: [
        item("股票占净比", pct(p.stockRatio)),
        item("债券占净比", pct(p.bondRatio)),
        item("现金占净比", pct(p.cashRatio)),
        item("机构持有比例", pct(p.institutionRatio)),
        item("个人持有比例", pct(p.personalRatio)),
        item("数据来源", p.source)
      ]
    }
  ];

  return {
    name: p.name,
    sub: p.category ? p.category + " · 档案为第三方快照，非实时数据" : "档案为第三方快照，非实时数据",
    headline: { nav: p.unitNav || DASH, growth: pct(p.dailyGrowth), tone: toneOf(p.dailyGrowth), date: p.latestNavDate },
    sections,
    holdings: (p.topHoldings || []).slice(0, 10),
    note: [
      p.disclaimer || "基金档案为第三方公开数据快照，以基金公司公告为准。",
      p.fromCache ? "（本次读取本地缓存）" : "",
      ...(p.warnings || [])
    ].filter(Boolean).join(" ")
  };
}
