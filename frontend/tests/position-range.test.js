/* 指数位置「时间区间」单测：默认近 3 年、快捷年份 1/2/3/5/8/10 与日期推算纯函数。 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import {
  DEFAULT_YEARS,
  QUICK_YEARS,
  startIsoForYears,
  todayIso
} from "../assets/market/position.js";

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const html = readFileSync(join(root, "index.html"), "utf8");
const positionJs = readFileSync(join(root, "assets/market/position.js"), "utf8");

test("默认快捷年份为 3，快捷选项恰好是 1/2/3/5/8/10", () => {
  assert.equal(DEFAULT_YEARS, 3);
  assert.deepEqual([...QUICK_YEARS], [1, 2, 3, 5, 8, 10]);
});

test("startIsoForYears 按基准日往前推整数年", () => {
  assert.equal(startIsoForYears("2026-12-31", 1), "2025-12-31");
  assert.equal(startIsoForYears("2026-12-31", 2), "2024-12-31");
  assert.equal(startIsoForYears("2026-12-31", 3), "2023-12-31");
  assert.equal(startIsoForYears("2026-12-31", 5), "2021-12-31");
  assert.equal(startIsoForYears("2026-12-31", 8), "2018-12-31");
  assert.equal(startIsoForYears("2026-12-31", 10), "2016-12-31");
});

test("基准日为闰日 2/29 时回落到 2/28，不溢到 3 月", () => {
  assert.equal(startIsoForYears("2024-02-29", 1), "2023-02-28");
  assert.equal(startIsoForYears("2024-02-29", 3), "2021-02-28");
  assert.equal(startIsoForYears("2024-02-29", 4), "2020-02-29");
});

test("基准日为空时回退到今天", () => {
  assert.equal(startIsoForYears("", 3), startIsoForYears(todayIso(), 3));
});

test("页面提供快捷年份按钮且 3 年默认高亮，起止输入框不再默认为空", () => {
  const group = html.match(/id="positionYears"([\s\S]*?)<\/div>/);
  assert.ok(group, "缺少快捷年份组 #positionYears");
  const years = [...group[1].matchAll(/data-position-years="([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(years, ["1", "2", "3", "5", "8", "10"]);
  assert.match(group[1], /class="chip is-active" data-position-years="3"/, "3 年按钮默认应高亮");
  assert.ok(html.includes('id="positionRangeApply"'), "缺少应用按钮");
  assert.ok(html.includes('id="positionRangeReset"'), "缺少重置按钮");
  assert.ok(!html.includes('id="positionRangeClear"'), "旧的清除按钮不应保留");
  assert.match(html, /<input class="date-input market-range-date" id="positionStart"/);
  assert.match(html, /id="positionEnd"/);
  assert.match(positionJs, /state\.startDate = startIsoForYears\(end, DEFAULT_YEARS\);/, "初始化应填入近 3 年起始日");
  assert.match(positionJs, /state\.endDate = todayIso\(\);/, "默认结束日应为今天");
});
