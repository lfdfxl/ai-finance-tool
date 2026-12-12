/* ===========================================================================
   单元测试 —— 响应校验与归一化
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: node:test, node:assert, ../assets/chart/validate.js

   覆盖点: 结构不对时必须在入口抛 ChartPayloadError; 契约允许的「只增字段」
           必须兼容; 缺失的可选字段补默认值。
   =========================================================================== */

import test from "node:test";
import assert from "node:assert/strict";

import "./helpers/load-decimal.js";
import { ChartPayloadError } from "../assets/chart/errors.js";
import { validateChartPayload } from "../assets/chart/validate.js";
import { A_SHARE, copy } from "./helpers/fixtures.js";

test("合法响应通过校验并归一化为冻结对象", () => {
  const payload = validateChartPayload(copy(A_SHARE));
  assert.equal(payload.stock.code, "600519");
  assert.equal(payload.points.length, 4);
  assert.equal(payload.meta.adjustLabel, "前复权");
  assert.ok(Object.isFrozen(payload));
});

test("缺失的可选 meta 字段补默认口径", () => {
  const raw = copy(A_SHARE);
  delete raw.meta.peDefinition;
  delete raw.meta.pbDefinition;
  const payload = validateChartPayload(raw);
  assert.equal(payload.meta.peDefinition, "TTM");
  assert.equal(payload.meta.pbDefinition, "MRQ");
});

test("契约允许只增字段: 未知字段被忽略而不是报错", () => {
  const raw = copy(A_SHARE);
  raw.meta.brandNewField = "future";
  raw.points[0].anotherNewField = 1;
  const payload = validateChartPayload(raw);
  assert.equal(payload.points.length, 4);
});

test("points 为 null 时按空序列处理(不崩)", () => {
  const raw = copy(A_SHARE);
  raw.points = null;
  const payload = validateChartPayload(raw);
  assert.deepEqual(payload.points, []);
});

test("结构不合法时抛 ChartPayloadError", () => {
  const cases = [
    ["顶层不是对象", null],
    ["缺少 stock", { points: [], bands: {}, meta: { adjustLabel: "前复权" } }],
    ["market 非法", (function () { const r = copy(A_SHARE); r.stock.market = "US"; return r; })()],
    ["currency 非法(小写)", (function () { const r = copy(A_SHARE); r.stock.currency = "rmb"; return r; })()],
    ["currency 非法(长度不足)", (function () { const r = copy(A_SHARE); r.stock.currency = "CN"; return r; })()],
    ["currency 非法(非字符串)", (function () { const r = copy(A_SHARE); r.stock.currency = 156; return r; })()],
    ["points 不是数组", (function () { const r = copy(A_SHARE); r.points = {}; return r; })()],
    ["日期格式错", (function () { const r = copy(A_SHARE); r.points[0].date = "2024/01/02"; return r; })()],
    ["数值字段是数字而非字符串", (function () { const r = copy(A_SHARE); r.points[0].price = 1685.01; return r; })()],
    ["缺少 meta", (function () { const r = copy(A_SHARE); delete r.meta; return r; })()],
    ["meta.adjustLabel 为空", (function () { const r = copy(A_SHARE); r.meta.adjustLabel = ""; return r; })()]
  ];
  for (const [label, input] of cases) {
    assert.throws(
      function () { validateChartPayload(input); },
      ChartPayloadError,
      "应当抛错: " + label
    );
  }
});

test("bands 缺失时补成空估值线, 而不是崩", () => {
  const raw = copy(A_SHARE);
  delete raw.bands;
  const payload = validateChartPayload(raw);
  assert.equal(payload.bands.pe.sampleSize, 0);
  assert.equal(payload.bands.pe.high, null);
});

test("错误信息里带字段路径, 便于定位", () => {
  const raw = copy(A_SHARE);
  raw.points[2].pb = { bad: true };
  try {
    validateChartPayload(raw);
    assert.fail("应当抛错");
  } catch (err) {
    assert.ok(err instanceof ChartPayloadError);
    assert.ok(String(err.message).includes("points[2].pb"), "实际信息: " + err.message);
  }
});

test("估值带的统计字段被保留, 缺失时归一化为 null", () => {
  const raw = copy(A_SHARE);
  raw.bands.pe.current = "22.07";
  raw.bands.pe.currentPercentile = "0.63";
  raw.bands.pe.zScore = "-0.42";
  const payload = validateChartPayload(raw);
  assert.equal(payload.bands.pe.current, "22.07");
  assert.equal(payload.bands.pe.currentPercentile, "0.63");
  assert.equal(payload.bands.pe.zScore, "-0.42");
  assert.equal(payload.bands.pb.current, null);
  assert.equal(payload.bands.pb.currentPercentile, null);
});

test("meta 透传算法与口径说明, 缺失时回落到分位数法", () => {
  const raw = copy(A_SHARE);
  raw.meta.bandMethod = "NORMAL";
  raw.meta.bandNote = "参考区间即所选区间（250 个交易日）";
  const payload = validateChartPayload(raw);
  assert.equal(payload.meta.bandMethod, "NORMAL");
  assert.equal(payload.meta.bandNote, "参考区间即所选区间（250 个交易日）");

  const plain = validateChartPayload(copy(A_SHARE));
  assert.equal(plain.meta.bandMethod, "QUANTILE");
  assert.equal(plain.meta.bandNote, null);
});
