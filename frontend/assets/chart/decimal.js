/* ===========================================================================
   AI金融数据工具 —— 十进制运算工具
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: ./errors.js, 全局 Decimal(vendor/decimal.min.js)

   用途:
     图表侧所有数值运算的唯一入口。项目硬性要求金额 / 价格 / PE / PB 一律走
     decimal.js, 禁止原生浮点 —— 因为 Y 轴范围要靠「除 10 逐步缩放」和
     「按步长对齐」来推导, 用 float 会出现 0.1+0.2 这类误差, 反映到刻度上就是
     1699.9999999998 这种脏数字。

   为什么不直接用 Math.log10 求数量级:
     浮点 log 在 10 的整数次幂附近有精度抖动, 可能把 0.9999999 判成 1 的数量级,
     导致步长整体错一档。这里改用十进制除法逐步缩放, 在 decimal.js 上是精确的。

   示例:
     const step = niceStep(toDecimalOrNull("137") ?? ONE);  // -> 200
     const lo = alignFloor(toDecimalOrNull("-3.2"), step);   // -> -200
   =========================================================================== */

import { DecimalParseError, DecimalUnavailableError } from "./errors.js";
import { MAX_SCALE_STEPS } from "./constants.js";

/**
 * 单次查询里常量 1, 避免反复 new。
 * 注意: 必须惰性获取 Decimal 后再构造, 因此这里用函数而不是模块级常量
 * —— 模块级 `new Decimal(1)` 会在 vendor 尚未加载时直接抛错。
 * @returns {Decimal}
 */
export function one() {
  return new (getDecimal())(1);
}

/**
 * 取得全局 Decimal 构造器。
 *
 * @returns {typeof Decimal} decimal.js 的构造器
 * @throws {DecimalUnavailableError} 运行环境没有加载 vendor/decimal.min.js
 */
export function getDecimal() {
  if (typeof Decimal === "undefined") throw new DecimalUnavailableError();
  return Decimal;
}

/**
 * 把后端下发的十进制字符串解析成 Decimal。
 *
 * @param {string|null|undefined} raw 十进制字符串; null / undefined / 空串视为缺失
 * @returns {Decimal|null} 缺失时返回 null, 不返回 0(需求: 空值不得显示为 0)
 * @throws {DecimalParseError} 非空但无法解析, 或解析结果非有限数
 */
export function toDecimalOrNull(raw) {
  if (raw === null || raw === undefined) return null;
  const text = String(raw).trim();
  if (text === "") return null;
  let value;
  try {
    value = new (getDecimal())(text);
  } catch (e) {
    throw new DecimalParseError("无法解析为十进制数值：" + text, { raw: text });
  }
  if (!value.isFinite()) {
    throw new DecimalParseError("十进制数值不是有限数：" + text, { raw: text });
  }
  return value;
}

/**
 * 解析一批十进制字符串, 跳过缺失项。
 *
 * @param {ReadonlyArray<string|null|undefined>} raws 原始字符串数组
 * @returns {Decimal[]} 仅含成功解析且存在的数据
 * @throws {DecimalParseError} 任一项非空但无法解析(不静默丢弃脏数据)
 */
export function toDecimals(raws) {
  /** @type {Decimal[]} */
  const out = [];
  for (const raw of raws) {
    const value = toDecimalOrNull(raw);
    if (value !== null) out.push(value);
  }
  return out;
}

/**
 * 按固定小数位格式化。这里的 dp 必须是整数, 由调用方按指标与币种决定。
 *
 * @param {Decimal} value 数值
 * @param {number} dp 小数位数
 * @returns {string} 定点字符串
 */
export function formatFixed(value, dp) {
  const digits = Number.isInteger(dp) && dp >= 0 && dp <= 8 ? dp : 2;
  return value.toFixed(digits);
}

/**
 * 取数量级: 返回 10^k, 使 |x| / 10^k 落在 [1, 10)。
 *
 * @param {Decimal} x 数值
 * @returns {Decimal} 10 的整数次幂
 * @throws {DecimalParseError} 迭代次数超过 MAX_SCALE_STEPS(数值异常)
 */
export function magnitudeOf(x) {
  const DecimalCtor = getDecimal();
  if (x.isZero()) return new DecimalCtor(1);

  let magnitude = new DecimalCtor(1);
  let scaled = x.abs();
  let steps = 0;

  while (scaled.gte(10)) {
    scaled = scaled.div(10);
    magnitude = magnitude.times(10);
    if (++steps > MAX_SCALE_STEPS) {
      throw new DecimalParseError("数量级缩放次数超限，数值可能异常", { value: x.toString() });
    }
  }
  while (scaled.lt(1)) {
    scaled = scaled.times(10);
    magnitude = magnitude.div(10);
    if (++steps > MAX_SCALE_STEPS) {
      throw new DecimalParseError("数量级缩放次数超限，数值可能异常", { value: x.toString() });
    }
  }
  return magnitude;
}

/** niceStep 的候选倍率。只含 1/2/2.5/5/10 —— 都能被十进制整除, 对齐时无误差。 */
const NICE_MULTIPLIERS = Object.freeze(["1", "2", "2.5", "5", "10"]);

/**
 * 把任意步长收敛到「好看的刻度步长」: 取不小于 rawStep 的最小 1/2/2.5/5/10 × 10^k。
 *
 * @param {Decimal} rawStep 原始步长(必须为正)
 * @returns {Decimal} 收敛后的步长; rawStep 非正时回退为 1
 */
export function niceStep(rawStep) {
  const DecimalCtor = getDecimal();
  if (rawStep.lte(0)) return new DecimalCtor(1);
  const magnitude = magnitudeOf(rawStep);
  for (const multiplier of NICE_MULTIPLIERS) {
    const candidate = magnitude.times(multiplier);
    if (candidate.gte(rawStep)) return candidate;
  }
  return magnitude.times(10);
}

/**
 * 向下对齐到步长的整数倍。
 *
 * @param {Decimal} value 数值
 * @param {Decimal} step 步长(必须为正)
 * @returns {Decimal} 不大于 value 的最大 step 整数倍
 */
export function alignFloor(value, step) {
  if (step.lte(0)) return value;
  return value.div(step).floor().times(step);
}

/**
 * 向上对齐到步长的整数倍。
 *
 * @param {Decimal} value 数值
 * @param {Decimal} step 步长(必须为正)
 * @returns {Decimal} 不小于 value 的最小 step 整数倍
 */
export function alignCeil(value, step) {
  if (step.lte(0)) return value;
  return value.div(step).ceil().times(step);
}

/**
 * 求最小值。
 *
 * @param {ReadonlyArray<Decimal>} values 非空数组
 * @returns {Decimal} 最小值
 * @throws {DecimalParseError} 数组为空
 */
export function minOf(values) {
  if (values.length === 0) throw new DecimalParseError("minOf 收到空数组");
  /** @type {Decimal} */
  let acc = /** @type {Decimal} */ (values[0]);
  for (let i = 1; i < values.length; i += 1) {
    const current = /** @type {Decimal} */ (values[i]);
    if (current.lt(acc)) acc = current;
  }
  return acc;
}

/**
 * 求最大值。
 *
 * @param {ReadonlyArray<Decimal>} values 非空数组
 * @returns {Decimal} 最大值
 * @throws {DecimalParseError} 数组为空
 */
export function maxOf(values) {
  if (values.length === 0) throw new DecimalParseError("maxOf 收到空数组");
  /** @type {Decimal} */
  let acc = /** @type {Decimal} */ (values[0]);
  for (let i = 1; i < values.length; i += 1) {
    const current = /** @type {Decimal} */ (values[i]);
    if (current.gt(acc)) acc = current;
  }
  return acc;
}
