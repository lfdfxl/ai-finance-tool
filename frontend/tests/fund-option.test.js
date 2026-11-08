/* 基金模块纯函数单测：响应校验 + ECharts option 构建。 */

import test from "node:test";
import assert from "node:assert/strict";

import { BAND_LABEL, DEFAULT_NAV_TYPE, NAV_FIELD, NAV_TYPE_ORDER, TEXT } from "../assets/fund/constants.js";
import { buildFundOption, describeFundState } from "../assets/fund/option.js";
import { validateFundPayload, validateFundHits, FundPayloadError } from "../assets/fund/validate.js";

function makePayload(overrides = {}) {
  const base = {
    fund: { code: "110022", name: "测试基金", category: "股票型" },
    points: [
      { date: "2026-01-05", unit: "1.0000", cumulative: "1.1000", adjusted: "1.1200", ma120: null, ma250: null },
      { date: "2026-01-06", unit: "1.0500", cumulative: "1.1500", adjusted: "1.1800", ma120: "1.1200", ma250: null },
      { date: "2026-01-07", unit: "1.1000", cumulative: "1.2000", adjusted: "1.2400", ma120: "1.1400", ma250: null }
    ],
    bands: { high: "1.1800", avg: "1.1500", low: "1.1200", sampleSize: 3, filteredOut: 0 },
    position: {
      currentPercentile: "83.33", zone: "HIGH", zoneLabel: "历史偏高位置",
      latestValue: "1.2000", note: "位置分位只说明相对过去的位置"
    },
    meta: {
      navType: "CUMULATIVE", navTypeLabel: "累计净值",
      highPercentile: "0.8", lowPercentile: "0.2",
      source: "tiantianfund:pingzhongdata", sources: {},
      fromCache: true, isSample: false,
      start: "2026-01-05", end: "2026-01-07", pointCount: 3,
      dataDate: "2026-01-07", inceptionDate: "2010-08-20",
      maWindows: { ma120: 120, ma250: 250 }, warnings: []
    },
    disclaimer: "不是基本面估值"
  };
  return { ...base, ...overrides };
}

test("常量与后端 DTO 取值一致", () => {
  assert.equal(DEFAULT_NAV_TYPE, "CUMULATIVE");
  assert.deepEqual(NAV_TYPE_ORDER, ["CUMULATIVE", "UNIT", "ADJUSTED"]);
  assert.equal(NAV_FIELD.UNIT, "unit");
  assert.equal(NAV_FIELD.ADJUSTED, "adjusted");
  assert.equal(TEXT.notValuation, "位置分位 ≠ 估值");
});

test("validateFundPayload 接受合法结构并补齐默认值", () => {
  const p = validateFundPayload(makePayload());
  assert.equal(p.fund.code, "110022");
  assert.equal(p.points.length, 3);
  assert.equal(p.points[0].ma120, null);
  assert.equal(p.bands.sampleSize, 3);
  assert.equal(p.position.zone, "HIGH");
  assert.equal(p.meta.fromCache, true);
});

test("validateFundPayload 拒绝 number 型净值（契约要求 Decimal 字符串）", () => {
  const raw = makePayload();
  raw.points[0].cumulative = 1.1;
  assert.throws(() => validateFundPayload(raw), FundPayloadError);
});

test("validateFundPayload 拒绝缺少 points / fund", () => {
  assert.throws(() => validateFundPayload({ fund: {} }), FundPayloadError);
  assert.throws(() => validateFundPayload(makePayload({ points: null })), FundPayloadError);
});

test("validateFundPayload 未知 zone 收敛为 UNKNOWN", () => {
  const raw = makePayload();
  raw.position.zone = "SOMETHING_ELSE";
  const p = validateFundPayload(raw);
  assert.equal(p.position.zone, "UNKNOWN");
});

test("validateFundHits 过滤缺字段条目", () => {
  const out = validateFundHits({
    items: [
      { code: "110022", name: "测试基金", category: "股票型", pinyin: "CSJJ" },
      { code: "", name: "坏数据" },
      null
    ],
    warnings: ["上游降级"]
  });
  assert.equal(out.items.length, 1);
  assert.deepEqual(out.warnings, ["上游降级"]);
});

test("buildFundOption 生成 6 条 series 且分位线是水平线", () => {
  const p = validateFundPayload(makePayload());
  const option = buildFundOption(p, "CUMULATIVE");
  assert.equal(option.series.length, 6);
  const high = option.series.find((s) => s.name === BAND_LABEL.high);
  assert.ok(high);
  assert.deepEqual(high.data, [1.18, 1.18, 1.18]);
  assert.equal(high.lineStyle.type, "dashed");
  assert.equal(high.silent, true);
});

test("buildFundOption 按口径切换主折线字段", () => {
  const p = validateFundPayload(makePayload());
  const cumulative = buildFundOption(p, "CUMULATIVE");
  const unit = buildFundOption(p, "UNIT");
  assert.deepEqual(cumulative.series[0].data, [1.1, 1.15, 1.2]);
  assert.deepEqual(unit.series[0].data, [1, 1.05, 1.1]);
  assert.equal(unit.series[0].name, "单位净值");
});

test("buildFundOption 空值断线而不是补零", () => {
  const p = validateFundPayload(makePayload());
  const option = buildFundOption(p, "CUMULATIVE");
  const ma250 = option.series.find((s) => s.name === TEXT.ma250);
  assert.ok(ma250.data.every((v) => v === null));
  assert.equal(option.series[0].connectNulls, false);
});

test("tooltip 展示原始字符串值并转义", () => {
  const raw = makePayload();
  raw.fund.name = "<script>";
  const p = validateFundPayload(raw);
  const option = buildFundOption(p, "CUMULATIVE");
  const html = option.tooltip.formatter([{ dataIndex: 1 }]);
  assert.ok(html.includes("2026-01-06"));
  assert.ok(html.includes("1.1500"));
  assert.ok(!html.includes("<script>"));
});

test("describeFundState 透传缓存标记与告警", () => {
  const p = validateFundPayload(makePayload({ meta: { ...makePayload().meta, warnings: ["测试告警"] } }));
  const s = describeFundState(p);
  assert.equal(s.pointCount, 3);
  assert.equal(s.hasBands, true);
  assert.equal(s.fromCache, true);
  assert.deepEqual(s.warnings, ["测试告警"]);
});
