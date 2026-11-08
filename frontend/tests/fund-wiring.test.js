/* 基金模块页面接线测试：锁死「已解锁」这件事，防止以后误改回占位。 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const html = readFileSync(join(root, "index.html"), "utf8");
const appJs = readFileSync(join(root, "assets", "app.js"), "utf8");

test("顶部基金 Tab 已解锁，不再是占位", () => {
  assert.match(html, /data-tab="fund"[^>]*>基金<\/button>/);
  assert.doesNotMatch(html, /is-placeholder/);
  assert.doesNotMatch(html, /tag-soon/);
});

test("基金视图与配套 DOM 齐备", () => {
  for (const id of [
    "viewFund", "fundMenu", "fundSearchInput", "fundSearchList", "fundSelected",
    "fundStartDate", "fundEndDate", "fundQuickRanges", "fundQueryBtn",
    "fundAlert", "fundName", "fundNavButtons", "fundPositionCard", "fundZone",
    "fundPercentile", "fundMetaBar", "fundChart", "fundChartEmpty",
    "fundChartLoading", "fundDisclaimerNote",
    "fundProfileCard", "fundProfileName", "fundProfileSub", "fundProfileNav",
    "fundProfileGrid", "fundProfileHoldings", "fundProfileNote"
  ]) {
    assert.ok(html.includes('id="' + id + '"'), "缺少 #" + id);
  }
});

test("净值口径三个按钮与后端 DTO 一致", () => {
  for (const v of ["CUMULATIVE", "UNIT", "ADJUSTED"]) {
    assert.ok(html.includes('data-navtype="' + v + '"'), "缺少口径 " + v);
  }
});

test("app.js 已接入基金视图并纳入三视图切换", () => {
  assert.match(appJs, /initFundView/);
  assert.match(appJs, /showFundView/);
  assert.match(appJs, /"fund-nav"/);
  assert.match(appJs, /el\("viewFund"\)\.hidden/);
});

test("基金模块文件齐备且口径说明卡明确写了不是估值", () => {
  for (const f of [
    "assets/fund/constants.js", "assets/fund/validate.js",
    "assets/fund/option.js", "assets/fund/view.js", "assets/fund/profile.js"
  ]) {
    assert.ok(existsSync(join(root, f)), "缺少 " + f);
  }
  assert.match(html, /三条虚线不是估值线/);
  assert.match(html, /基金没有 PE \/ PB/);
  assert.match(html, /MA120 \/ MA250/);
});

test("搜索框明确提示模糊词用法，档案卡由前端接线加载", () => {
  assert.match(html, /模糊词搜索/);
  assert.match(html, /白酒 指数/);
  assert.match(appJs, /initFundView/);
  const viewJs = readFileSync(join(root, "assets", "fund", "view.js"), "utf8");
  assert.match(viewJs, /loadProfile\(\)/);
  assert.match(viewJs, /\/funds\/.*\/profile/);
  assert.match(viewJs, /buildProfileModel/);
});
