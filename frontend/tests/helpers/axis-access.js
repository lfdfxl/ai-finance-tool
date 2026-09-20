/* ===========================================================================
   测试辅助 —— 从 option 里取 Y 轴
   作者: WorkBuddy   创建/更新时间: 2026-09-16
   依赖: node:assert, ../../assets/chart/constants.js

   为什么需要它:
     本期起每图有 3 根 Y 轴(每指标一根, 下标见 METRIC_AXIS_INDEX), 但只有
     激活指标那根可见。断言"轴范围随激活指标切换"必须明确取的是**哪一根**,
     否则测试会退化成"数组里随便一个对象的 min"这种没意义的写法。

     同时把「恰好一根可见轴」这条约束收在一处: 它替代了旧的「yAxis 不是数组」,
     是本期"不出现双刻度"的结构保证。
   =========================================================================== */

import assert from "node:assert/strict";

import { METRIC_AXIS_INDEX, METRIC_ORDER } from "../../assets/chart/constants.js";

/**
 * 取全部 Y 轴。
 *
 * @param {Record<string, any>} option ECharts option
 * @returns {Array<Record<string, any>>} 长度恒为 3
 */
export function axesOf(option) {
  const axes = option["yAxis"];
  assert.ok(Array.isArray(axes), "yAxis 必须是数组（每指标一根轴）");
  assert.equal(axes.length, METRIC_ORDER.length, "轴数必须与指标数一致");
  return /** @type {Array<Record<string, any>>} */ (axes);
}

/**
 * 取当前**可见**的 Y 轴 —— 即激活指标那根, 且全图只允许有一根。
 *
 * @param {Record<string, any>} option ECharts option
 * @returns {Record<string, any>} 可见轴配置
 */
export function visibleAxisOf(option) {
  const visible = axesOf(option).filter(function (axis) {
    return axis["show"] !== false;
  });
  assert.equal(visible.length, 1, "任一时刻只允许一根可见轴（否则又出现了双刻度）");
  return visible[0];
}

/**
 * 取某指标对应的那根轴(可能不可见)。
 *
 * @param {Record<string, any>} option ECharts option
 * @param {"PRICE"|"PE"|"PB"} metric 指标
 * @returns {Record<string, any>} 该指标的轴
 */
export function axisOfMetric(option, metric) {
  return axesOf(option)[METRIC_AXIS_INDEX[metric]];
}

/**
 * 断言某根轴是"干净的隐藏轴": 不画任何刻度、网格、轴名, 也不参与 axisPointer。
 *
 * ECharts 对 value 轴的 splitLine 默认是开的, 漏关就会多出一套网格线,
 * 看起来像第二根轴的刻度 —— 所以这条断言必须逐项检查, 不能只看 show:false。
 *
 * @param {Record<string, any>} axis 轴配置
 * @param {string} label 断言失败时的标识
 * @returns {void}
 */
export function assertAxisHidden(axis, label) {
  assert.equal(axis["show"], false, label + " 必须是隐藏轴");
  assert.equal(axis["name"], undefined, label + " 不该有轴名");
  for (const key of ["axisLine", "axisTick", "axisLabel", "splitLine", "axisPointer"]) {
    assert.equal(axis[key]["show"], false, label + " 的 " + key + " 必须关闭");
  }
}
