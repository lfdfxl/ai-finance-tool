/* ===========================================================================
   decimal.js 的最小环境声明（仅类型，无运行时代码）
   作者: WorkBuddy   创建/更新时间: 2026-09-15

   背景:
     vendor/decimal.min.js 是 decimal.js v10.4.3 的 UMD 精简版, 且不是标准
     UMD —— 它不检查 module.exports, 而是直接把自己挂到调用时的 this 上。
     浏览器里以传统 <script src> 加载, 于是成为 window.Decimal。

     项目不便为前端引入任何 npm 依赖, 因此这里手写声明其用到的子集。
     只声明实际调用的成员; 新增用法时必须同步在此补充, 否则类型检查会报错
     —— 这正是我们想要的效果(声明与用法不会悄悄脱节)。

   加载方式:
     浏览器: index.html 里的 <script src="/vendor/decimal.min.js">
     Node 单测: tests/helpers/load-decimal.js 用 vm.runInThisContext 按传统脚本
               语义执行, 与浏览器行为一致。
   =========================================================================== */

declare class Decimal {
  /** @param {string|number|Decimal} value 十进制字面量或数值 */
  constructor(value: string | number | Decimal);

  abs(): Decimal;
  negated(): Decimal;
  plus(other: string | number | Decimal): Decimal;
  minus(other: string | number | Decimal): Decimal;
  times(other: string | number | Decimal): Decimal;
  div(other: string | number | Decimal): Decimal;
  floor(): Decimal;
  ceil(): Decimal;

  cmp(other: string | number | Decimal): number;
  eq(other: string | number | Decimal): boolean;
  gt(other: string | number | Decimal): boolean;
  gte(other: string | number | Decimal): boolean;
  lt(other: string | number | Decimal): boolean;
  lte(other: string | number | Decimal): boolean;

  isZero(): boolean;
  isNegative(): boolean;
  isFinite(): boolean;

  /** @param {number} [dp] 小数位 */
  toFixed(dp?: number): string;
  toString(): string;

  static max(...values: Array<string | number | Decimal>): Decimal;
  static min(...values: Array<string | number | Decimal>): Decimal;
}
