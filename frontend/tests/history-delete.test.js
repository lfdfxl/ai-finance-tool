/* ===========================================================================
   集成测试 —— 搜索历史单条删除

   用途:
     历史标签原本是 <button>，用户无法手动删除单条记录。改成可删除后必须
     守住三件事：
       1. chip 用 span[role=button] 承载（HTML 不允许按钮嵌套按钮）；
       2. 每个 chip 内都有独立的 .history-del 圆钮；
       3. 删除走 DELETE 接口，且股票 / 基金各自对应自己的路径。
   =========================================================================== */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const APP = readFileSync(new URL("../assets/app.js", import.meta.url), "utf8");
const FUND = readFileSync(new URL("../assets/fund/view.js", import.meta.url), "utf8");
const CSS = readFileSync(new URL("../assets/app.css", import.meta.url), "utf8");

test("股票历史 chip 用 span 承载并带删除圆钮", () => {
  assert.match(APP, /class="history-chip" role="button" tabindex="0"/, "chip 必须是 span[role=button]");
  assert.match(APP, /class="history-del" data-del-index=/, "每个 chip 都应有删除按钮");
  assert.doesNotMatch(
    APP,
    /<button type="button" class="history-chip"/,
    "不能再把 chip 本身写成 button（否则无法嵌套删除按钮）"
  );
});

test("股票历史删除走 DELETE /search-history 且带 market/code", () => {
  assert.match(APP, /function apiDelete\(path, params\)/);
  assert.match(APP, /method: "DELETE"/);
  assert.match(APP, /apiDelete\("\/search-history", \{[\s\S]{0,160}market:[\s\S]{0,80}code:/);
});

test("基金历史同样支持单条删除", () => {
  assert.match(FUND, /class="history-chip" role="button" tabindex="0"/);
  assert.match(FUND, /class="history-del" data-del-index=/);
  assert.match(FUND, /apiDelete\("\/funds\/search-history", \{[\s\S]{0,120}code: item\.code/);
});

test("点击删除钮不会冒泡触发选中该标的", () => {
  assert.match(APP, /classList\.contains\("history-del"\)\) return;/, "chip 点击需忽略删除钮");
  assert.match(APP, /e\.stopPropagation\(\);/, "删除钮需阻止冒泡");
  assert.match(FUND, /e\.stopPropagation\(\);/);
});

test("删除圆钮样式：圆形、贴在标签右上、悬停变红", () => {
  assert.match(CSS, /\.history-del \{[\s\S]{0,400}border-radius: 50%/);
  assert.match(CSS, /\.history-del \{[\s\S]{0,400}align-self: flex-start/, "右上角靠上对齐");
  assert.match(CSS, /\.history-del:hover \{[\s\S]{0,120}background: #c0392b/);
});
