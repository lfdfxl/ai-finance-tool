/* ===========================================================================
   单元测试 —— 同业对比表格模型
   作者: WorkBuddy   创建/更新时间: 2026-10-27
   依赖: node:test, node:assert, ../assets/peer/table.js

   覆盖点: 分组顺序、单元格取值与缺失、涨跌着色、排名徽标、
           行业基准列按「各自所属行业」取值、跨行业标记。
   =========================================================================== */

import test from "node:test";
import assert from "node:assert/strict";

import {
  buildTableModel,
  formatValue,
  industrySummary,
  isPreOpenSnapshot,
  rankText,
  toneOf
} from "../assets/peer/table.js";

/** 构造一份最小可用的 payload。 */
function payload() {
  return {
    asOf: "2026-10-27",
    metrics: [
      { key: "price", label: "最新价", unit: "元", group: "quote", direction: "none", aggregatable: false },
      { key: "changePct", label: "涨跌幅", unit: "%", group: "quote", direction: "none", aggregatable: true },
      { key: "peTtm", label: "PE(TTM)", unit: "倍", group: "valuation", direction: "asc", aggregatable: true },
      { key: "roe", label: "ROE(加权)", unit: "%", group: "profit", direction: "desc", aggregatable: true }
    ],
    stocks: [
      {
        code: "600519", name: "贵州茅台",
        industry: { boardCode: "1277", name: "白酒Ⅱ", parentName: "食品饮料", level: 2 },
        reportPeriod: "2026中报", quoteTime: "2026-10-26 15:00:00",
        metrics: { price: "1349.98", changePct: "1.12", peTtm: "20.72", roe: "16.75" },
        ranks: {
          peTtm: { rank: 5, total: 14, percentile: "30.77" },
          roe: { rank: 1, total: 19, percentile: "100.00" }
        },
        sources: {}, warnings: []
      },
      {
        code: "601398", name: "工商银行",
        industry: { boardCode: "475", name: "银行Ⅱ", parentName: "银行", level: 2 },
        reportPeriod: "2026中报", quoteTime: "2026-10-26 15:00:00",
        metrics: { price: "8.58", changePct: "-0.35", peTtm: "8.17", roe: null },
        ranks: { peTtm: { rank: 2, total: 42, percentile: "4.88" } },
        sources: {}, warnings: []
      }
    ],
    industries: [
      {
        boardCode: "1277", name: "白酒Ⅱ", parentName: "食品饮料",
        peerCount: 19, sampled: 19,
        medians: { changePct: "2.10", peTtm: "25.11", roe: "4.95" },
        means: {}, members: []
      },
      {
        boardCode: "475", name: "银行Ⅱ", parentName: "银行",
        peerCount: 42, sampled: 42,
        medians: { changePct: "0.12", peTtm: "6.30", roe: "9.80" },
        means: {}, members: []
      }
    ],
    primaryIndustryCode: "1277",
    warnings: [],
    sources: {},
    disclaimer: "测试用"
  };
}

test("formatValue：缺失一律「—」，有单位则拼接", () => {
  assert.equal(formatValue(null, "%"), "—");
  assert.equal(formatValue(undefined, "%"), "—");
  assert.equal(formatValue("", "%"), "—");
  assert.equal(formatValue("20.72", ""), "20.72");
  assert.equal(formatValue("1.12", "%"), "1.12%");
  // 注意：0 是合法值，不能当缺失
  assert.equal(formatValue("0.00", "%"), "0.00%");
});

test("toneOf：只有涨跌类指标按正负着色（涨红跌绿）", () => {
  assert.equal(toneOf("changePct", "1.12"), "up");
  assert.equal(toneOf("changePct", "-0.35"), "down");
  assert.equal(toneOf("changePct", "0.00"), null);
  // 非涨跌类不着色
  assert.equal(toneOf("peTtm", "20.72"), null);
  assert.equal(toneOf("roe", "-3.00"), null);
  assert.equal(toneOf("changePct", null), null);
});

test("rankText：无排名返回空串，有则 a/b", () => {
  assert.equal(rankText({ rank: 5, total: 14, percentile: "30.77" }), "5/14");
  assert.equal(rankText(undefined), "");
  assert.equal(rankText(null), "");
  assert.equal(rankText({ rank: 0, total: 14, percentile: "0" }), "");
});

test("buildTableModel：列、分组顺序与表头信息", () => {
  const model = buildTableModel(payload());
  assert.deepEqual(model.columns.map((c) => c.code), ["600519", "601398"]);
  assert.equal(model.columns[0].industryName, "白酒Ⅱ");
  assert.equal(model.columns[1].peerCount, 42);
  // 分组只保留有指标的分组，且顺序固定
  assert.deepEqual(model.groups.map((g) => g.key), ["quote", "valuation", "profit"]);
  assert.equal(model.groups[0].label, "行情");
  // 表头两行：所属行业 / 财报口径
  assert.equal(model.metaRows.length, 2);
  assert.equal(model.metaRows[0].label, "所属行业");
  assert.equal(model.metaRows[0].cells[0].text, "白酒Ⅱ");
  assert.equal(model.metaRows[0].cells[0].sub, "19 只");
});

test("buildTableModel：单元格带排名与色调，缺失标记正确", () => {
  const model = buildTableModel(payload());
  const peRow = model.groups
    .find((g) => g.key === "valuation")
    .rows.find((r) => r.key === "peTtm");
  assert.equal(peRow.cells[0].text, "20.72");
  assert.equal(peRow.cells[0].rank, "5/14");
  assert.equal(peRow.cells[0].missing, false);

  const roeRow = model.groups
    .find((g) => g.key === "profit")
    .rows.find((r) => r.key === "roe");
  assert.equal(roeRow.cells[1].text, "—");
  assert.equal(roeRow.cells[1].missing, true);
  assert.equal(roeRow.cells[0].rank, "1/19");
});

test("buildTableModel：行业中位数内联到个股单元格，且按各自所属行业取值", () => {
  const model = buildTableModel(payload());
  const peRow = model.groups
    .find((g) => g.key === "valuation")
    .rows.find((r) => r.key === "peTtm");
  // 茅台取白酒Ⅱ中位，工行取银行Ⅱ中位 —— 跨行业时不会串味
  assert.equal(peRow.cells[0].value, "20.72");
  assert.equal(peRow.cells[0].median, "25.11");
  assert.equal(peRow.cells[1].median, "6.30");
});

test("buildTableModel：不再产出独立的 medianCells 行（已内联）", () => {
  const model = buildTableModel(payload());
  for (const group of model.groups) {
    for (const row of group.rows) {
      assert.equal("medianCells" in row, false, row.key + " 不应再有 medianCells");
    }
  }
});

test("buildTableModel：不可聚合的指标不给行业中位数", () => {
  const model = buildTableModel(payload());
  const priceRow = model.groups[0].rows.find((r) => r.key === "price");
  assert.equal(priceRow.aggregatable, false);
  assert.equal(priceRow.cells[0].median, "");
});

test("buildTableModel：个股取值缺失时不再附带中位数", () => {
  const model = buildTableModel(payload());
  const roeRow = model.groups
    .find((g) => g.key === "profit")
    .rows.find((r) => r.key === "roe");
  // 工行 ROE 为 null，单元格应只有「—」，避免误读成「—（9.80）」
  assert.equal(roeRow.cells[1].missing, true);
  // 模型层仍保留 median 供渲染判断；渲染时会因 missing 而不显示
  assert.equal(roeRow.cells[0].median, "4.95");
});

test("buildTableModel：跨行业标记", () => {
  const model = buildTableModel(payload());
  assert.equal(model.multiIndustry, true);
  assert.equal(model.hasIndustry, true);

  const single = payload();
  single.stocks = [single.stocks[0]];
  single.industries = [single.industries[0]];
  const one = buildTableModel(single);
  assert.equal(one.multiIndustry, false);
});

test("buildTableModel：没有行业数据时不崩", () => {
  const data = payload();
  data.industries = [];
  data.stocks.forEach((s) => {
    s.industry = null;
    s.ranks = {};
  });
  const model = buildTableModel(data);
  assert.equal(model.hasIndustry, false);
  assert.equal(model.metaRows[0].cells[0].text, "—");
});

test("industrySummary：拼出成分股数与中位数", () => {
  const rows = industrySummary(payload());
  assert.equal(rows.length, 2);
  assert.match(rows[0].text, /19 只成分股/);
  assert.match(rows[0].text, /PE 中位 25\.11/);
  assert.match(rows[0].text, /涨跌中位 2\.10%/);
});

test("isPreOpenSnapshot：盘前（成交额/换手率全 0）应被识别", () => {
  const data = payload();
  data.stocks.forEach((s) => {
    s.metrics.amount = "0.00";
    s.metrics.turnoverRate = "0.00";
  });
  assert.equal(isPreOpenSnapshot(data), true);
});

test("isPreOpenSnapshot：只要有一只成交额>0 就不算盘前", () => {
  const data = payload();
  data.stocks.forEach((s) => {
    s.metrics.amount = "0.00";
    s.metrics.turnoverRate = "0.00";
  });
  data.stocks[1].metrics.amount = "12.34";
  assert.equal(isPreOpenSnapshot(data), false);
});

test("isPreOpenSnapshot：缺失值按 0 处理；空列表返回 false", () => {
  const data = payload();
  data.stocks.forEach((s) => {
    s.metrics.amount = null;
    s.metrics.turnoverRate = null;
  });
  assert.equal(isPreOpenSnapshot(data), true);

  const empty = payload();
  empty.stocks = [];
  assert.equal(isPreOpenSnapshot(empty), false);
});
