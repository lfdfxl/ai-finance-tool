/* 基金档案卡与模糊搜索校验的前端单测。 */

import test from "node:test";
import assert from "node:assert/strict";

import { buildProfileModel, toneOf } from "../assets/fund/profile.js";
import { validateFundHits, validateFundProfile, FundPayloadError } from "../assets/fund/validate.js";

function profile(overrides = {}) {
  return {
    code: "110022", name: "易方达消费行业股票", category: "股票型",
    inceptionDate: "2010-08-20", latestNavDate: "2026-11-06",
    unitNav: "3.0050", cumulativeNav: "3.0050", dailyGrowth: "-2.27",
    return1m: "7.71", return3m: "2.66", return6m: "-3.03", return1y: "-15.68",
    fundScale: "101.09", scaleAsOf: "2026-09-30",
    manager: "萧楠", managerStar: "4", managerWorkTime: "14年又44天",
    managerFundSize: "175.06亿(4只基金)",
    originalFee: "1.50", currentFee: "0.15", minPurchase: "10",
    stockRatio: "90.45", bondRatio: "2.04", cashRatio: "6.59",
    institutionRatio: "2.67", personalRatio: "97.33", performanceScore: "73.75",
    topHoldings: ["600519", "000333", "002594"],
    source: "tiantianfund:pingzhongdata", fromCache: false, warnings: [],
    disclaimer: "以基金公司公告为准",
    ...overrides
  };
}

test("涨跌方向遵循 A 股习惯：正=up(红)、负=down(绿)、零/空=无", () => {
  assert.equal(toneOf("7.71"), "up");
  assert.equal(toneOf("-15.68"), "down");
  assert.equal(toneOf("0"), "");
  assert.equal(toneOf(null), "");
});

test("档案卡按四组展示，收益与涨跌带方向色", () => {
  const m = buildProfileModel(profile());
  assert.equal(m.sections.length, 4);
  const returns = m.sections.find((s) => s.title.includes("阶段收益"));
  assert.ok(returns);
  const r1m = returns.items.find((i) => i.k === "近 1 月");
  assert.equal(r1m.v, "7.71%");
  assert.equal(r1m.tone, "up");
  const r1y = returns.items.find((i) => i.k === "近 1 年");
  assert.equal(r1y.v, "-15.68%");
  assert.equal(r1y.tone, "down");
});

test("档案卡把规模、经理、费率、资产占比拼成可读文案", () => {
  const m = buildProfileModel(profile());
  const all = m.sections.flatMap((s) => s.items);
  const find = (k) => all.find((i) => i.k === k).v;
  assert.equal(find("基金规模"), "101.09 亿元");
  assert.equal(find("规模报告期"), "2026-09-30");
  assert.equal(find("现任基金经理"), "萧楠");
  assert.equal(find("当前申购费率"), "0.15%（原 1.50%）");
  assert.equal(find("最小申购金额"), "10 元");
  assert.equal(find("股票占净比"), "90.45%");
  assert.equal(find("个人持有比例"), "97.33%");
});

test("缺失字段显示破折号，不补零", () => {
  const m = buildProfileModel(profile({ return1y: null, fundScale: null, manager: "" }));
  const all = m.sections.flatMap((s) => s.items);
  assert.equal(all.find((i) => i.k === "近 1 年").v, "—");
  assert.equal(all.find((i) => i.k === "基金规模").v, "—");
  assert.equal(all.find((i) => i.k === "现任基金经理").v, "—");
});

test("headline 与重仓股代码透传", () => {
  const m = buildProfileModel(profile({ fromCache: true, warnings: ["上游降级"] }));
  assert.equal(m.headline.nav, "3.0050");
  assert.equal(m.headline.growth, "-2.27%");
  assert.equal(m.headline.tone, "down");
  assert.equal(m.headline.date, "2026-11-06");
  assert.equal(m.holdings.length, 3);
  assert.ok(m.note.includes("本地缓存"));
  assert.ok(m.note.includes("上游降级"));
});

test("validateFundProfile 收窄字段并拒绝 number 型净值", () => {
  const p = validateFundProfile(profile());
  assert.equal(p.code, "110022");
  assert.equal(p.return1y, "-15.68");
  assert.deepEqual(p.topHoldings, ["600519", "000333", "002594"]);
  const bad = profile({ unitNav: 3.005 });
  assert.throws(() => validateFundProfile(bad), FundPayloadError);
});

test("validateFundHits 透传总命中数与命中方式", () => {
  const out = validateFundHits({
    items: [
      { code: "161725", name: "招商中证白酒指数A", category: "指数型-股票", matchType: "name" },
      { code: "", name: "坏数据" }
    ],
    total: 227, warnings: []
  });
  assert.equal(out.items.length, 1);
  assert.equal(out.total, 227, "宽泛词必须告诉用户还有更多结果");
  assert.equal(out.items[0].matchType, "name");
});
