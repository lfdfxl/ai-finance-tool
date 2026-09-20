/* ===========================================================================
   单元测试 —— Y 轴范围推导（单轴方案的核心）
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: node:test, node:assert, ../assets/chart/axis.js

   覆盖点:
     1. 范围只由当前激活指标决定, 非激活指标不参与;
     2. 上下界与步长都是十进制精确值(用 0.25 这类步长验证无浮点误差);
     3. 无数据时返回占位范围;
     4. 单点 / 全等值不会退化出零跨度。
   =========================================================================== */

import test from "node:test";
import assert from "node:assert/strict";

import "./helpers/load-decimal.js";
import { computeAxisRange } from "../assets/chart/axis.js";
import { BAND_KINDS } from "../assets/chart/constants.js";
import { toDecimalOrNull } from "../assets/chart/decimal.js";
import { bandValue, displayValuesOf } from "../assets/chart/metrics.js";
import { validateChartPayload } from "../assets/chart/validate.js";
import { LOW_PRICE_HIGH_PE, A_SHARE } from "./helpers/fixtures.js";

/**
 * 按生产路径推导某指标的 Y 轴范围。
 *
 * @param {object} fixture 响应样本
 * @param {"PRICE"|"PE"|"PB"} metric 指标
 * @returns {import("../assets/chart/axis.js").AxisRange} 范围
 */
function rangeFor(fixture, metric) {
  const payload = validateChartPayload(fixture);
  const values = displayValuesOf(payload.points, metric);
  const bands = BAND_KINDS.map(function (kind) {
    return bandValue(payload.bands, metric, kind);
  });
  return computeAxisRange(values, bands);
}

test("股价激活: 范围只来自股价与股价估值线, 不含 PE/PB", () => {
  const range = rangeFor(A_SHARE, "PRICE");
  assert.equal(range.min.toString(), "1200");
  assert.equal(range.max.toString(), "2000");
  assert.equal(range.step.toString(), "200");
  assert.equal(range.isEmpty, false);
});

test("PE 激活: 范围切换到 PE 的数值体系", () => {
  const range = rangeFor(A_SHARE, "PE");
  assert.equal(range.min.toString(), "17.5");
  assert.equal(range.max.toString(), "32.5");
  assert.equal(range.step.toString(), "2.5");
});

test("PB 激活: 范围切换到 PB 的数值体系", () => {
  const range = rangeFor(A_SHARE, "PB");
  assert.equal(range.min.toString(), "7");
  assert.equal(range.max.toString(), "10");
  assert.equal(range.step.toString(), "1");
});

test("三个指标的范围互不相同 —— 证明轴确实跟着激活指标走", () => {
  const price = rangeFor(A_SHARE, "PRICE");
  const pe = rangeFor(A_SHARE, "PE");
  const pb = rangeFor(A_SHARE, "PB");
  const spans = [price.step.toString(), pe.step.toString(), pb.step.toString()];
  assert.equal(new Set(spans).size, 3);
  // 股价的量级与 PE/PB 完全不同
  assert.ok(price.min.gt(pe.max));
});

test("非激活指标超出范围时不改轴: 低价高 PE 场景下 Y 轴仍是股价量级", () => {
  const range = rangeFor(LOW_PRICE_HIGH_PE, "PRICE");
  assert.equal(range.min.toString(), "2.75");
  assert.equal(range.max.toString(), "4.25");
  // PE 高达 45.2, 远超股价轴的上界 —— 这是允许的, 轴不因此被撑大
  const peValue = toDecimalOrNull("45.20");
  assert.ok(peValue !== null);
  assert.ok(range.max.lt(peValue), "Y 轴上界不应被 PE 撑到 45.2 以上");
});

test("范围与步长都是十进制精确值, 不出现浮点脏数字", () => {
  // 取 10~11: 区间加 6% 边距后原始步长为 1.12/5 = 0.224, 收敛到 0.25。
  // 0.25 正是原生浮点最容易出错的步长 —— 若中间混入 float,
  // 这三个值会变成 9.749999999999998 / 11.250000000000002 / 0.24999999999999997 之类。
  const range = computeAxisRange([toDecimalOrNull("10"), toDecimalOrNull("11")], []);
  assert.equal(range.min.toString(), "9.75");
  assert.equal(range.max.toString(), "11.25");
  assert.equal(range.step.toString(), "0.25");
  // 上下界必须精确落在步长的整数倍上(这正是「脏数字」会破坏的性质)
  assert.ok(range.min.div(range.step).isInteger(), "下界应整除步长");
  assert.ok(range.max.div(range.step).isInteger(), "上界应整除步长");
});

test("指标无可用数据: 返回占位范围且 isEmpty=true", () => {
  const range = computeAxisRange([], []);
  assert.equal(range.isEmpty, true);
  assert.equal(range.min.toString(), "0");
  assert.equal(range.max.toString(), "1");
});

test("单点或全等值不会退化出零跨度", () => {
  const same = toDecimalOrNull("7.50");
  assert.ok(same !== null);
  const range = computeAxisRange([same, toDecimalOrNull("7.50")], []);
  assert.equal(range.isEmpty, false);
  assert.ok(range.max.gt(range.min), "跨度必须为正");
  assert.ok(range.step.gt(0), "步长必须为正");
});

test("步长只会落在 1/2/2.5/5/10 × 10^k 上", () => {
  const samples = ["3.44", "3.62", "1685.01", "1700", "0.00042", "91234.5"];
  for (const sample of samples) {
    const value = toDecimalOrNull(sample);
    assert.ok(value !== null);
    const range = computeAxisRange([value], []);
    const mantissa = Number(range.step.toString()) / Math.pow(10, Math.floor(Math.log10(Number(range.step.toString()))));
    assert.ok(
      [1, 2, 2.5, 5].some(function (allowed) { return Math.abs(mantissa - allowed) < 1e-9; }),
      "步长 " + range.step.toString() + " 的数量级不在允许集合内"
    );
  }
});
