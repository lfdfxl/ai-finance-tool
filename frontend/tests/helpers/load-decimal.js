/* ===========================================================================
   测试辅助 —— 加载 vendor/decimal.js
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: node:fs, node:vm, ../../vendor/decimal.min.js

   用途:
     让 Node 单测里也有全局 Decimal, 与浏览器保持一致。

   为什么用 vm.runInThisContext 而不是 import / require:
     decimal.min.js 不是标准 UMD —— 它不检查 module.exports, 而是把自己挂到
     执行时的 this 上(`!function(n){...}(this)`)。作为 ES module 导入时顶层
     this 是 undefined, 直接崩溃; 作为 CommonJS 引入又会受 package.json 的
     "type":"module" 影响。vm.runInThisContext 按「传统脚本」语义在全局作用域
     执行, 顶层 this 就是全局对象 —— 与浏览器 <script src> 的行为完全一致。
   =========================================================================== */

import { readFileSync } from "node:fs";
import vm from "node:vm";

const VENDOR_URL = new URL("../../vendor/decimal.min.js", import.meta.url);

/**
 * 确保全局 Decimal 可用。
 *
 * @returns {object} Decimal 构造器
 * @throws {Error} vendor 文件缺失, 或加载后仍未挂上全局
 */
export function loadDecimal() {
  if (typeof globalThis.Decimal !== "undefined") return globalThis.Decimal;
  const source = readFileSync(VENDOR_URL, "utf8");
  vm.runInThisContext(source, { filename: "decimal.min.js" });
  if (typeof globalThis.Decimal === "undefined") {
    throw new Error("decimal.min.js 执行后仍未挂上全局 Decimal，vendor 文件可能已损坏");
  }
  return globalThis.Decimal;
}

loadDecimal();
