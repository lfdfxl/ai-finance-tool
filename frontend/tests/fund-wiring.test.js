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
    "fundProfileGrid", "fundProfileHoldings", "fundProfileNote",
    "fundCategorySelect", "fundHistoryItems", "fundHistoryWrap",
    "dcaStart", "dcaEnd", "dcaQuickYears", "dcaBudget", "dcaPresetBtn", "dcaAddBtn",
    "dcaRunBtn", "dcaPlans", "dcaAlert", "dcaResult", "dcaConclusion",
    "dcaTableWrap", "dcaCurveChart", "dcaBarChart", "dcaFoot"
  ]) {
    assert.ok(html.includes('id="' + id + '"'), "缺少 #" + id);
  }
});

test("定投快捷年限提供 1~6 年，默认高亮近 5 年", () => {
  const block = html.match(/<div class="quick-ranges" id="dcaQuickYears"[\s\S]*?<\/div>/);
  assert.ok(block, "缺少 #dcaQuickYears");
  const years = [...block[0].matchAll(/data-dca-years="(\d+)"/g)].map((m) => Number(m[1]));
  assert.deepEqual(years, [1, 2, 3, 4, 5, 6]);
  assert.match(block[0], /class="chip is-active" data-dca-years="5"/, "默认应为近 5 年");
  const viewJs = readFileSync(join(root, "assets", "fund", "dca", "view.js"), "utf8");
  assert.match(viewJs, /quickRange\(years\)/, "快捷按钮要按当天日期倒推，不能写死日期");
  assert.match(viewJs, /selectedFundCode\(\)\)\)\s*run\(\)/, "已选基金时点一下就应直接回测");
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

test("模拟定投面板已接线，且页面明确标注回测口径与风险", () => {
  const dcaView = readFileSync(join(root, "assets", "fund", "dca", "view.js"), "utf8");
  assert.match(dcaView, /dca-backtest/);
  assert.match(dcaView, /initDcaView/);
  assert.match(dcaView, /resizeDcaCharts/);
  assert.match(html, /一键对比全部维度/);
  assert.match(html, /年度对比预算/);
  assert.match(html, /期初一次性买入、现金分红口径、回撤加仓/);
  assert.match(html, /趋势型资产不适用于这套位置分位/);
  assert.match(html, /股息率与无风险利率之差/);
  assert.ok(html.includes('id="dcaState"'), "缺少资产状态卡");
  assert.ok(html.includes('id="dcaBenchmark"'), "缺少机会成本基准卡");
  for (const f of ["constants.js", "validate.js", "option.js", "view.js"]) {
    assert.ok(existsSync(join(root, "assets", "fund", "dca", f)), "缺少 " + f);
  }
  const mainView = readFileSync(join(root, "assets", "fund", "view.js"), "utf8");
  assert.match(mainView, /initDcaView\(\)/);
  assert.match(mainView, /resizeDcaCharts\(\)/);
});

test("基金页面三层结构：搜索层（含分类与历史）、公共档案区、两个子视图", () => {
  // 第二层：搜索 + 分类下拉 + 搜索历史
  assert.match(html, /id="fundSearchBox"/);
  assert.match(html, /id="fundCategorySelect"/);
  assert.match(html, /id="fundHistoryItems"/);
  assert.match(html, /最近搜索/);

  // 搜索层必须**在左侧菜单（.body）之上**，横跨全宽
  const layerIdx = html.indexOf('id="fundSearchLayer"');
  const bodyIdx = html.indexOf('<div class="body">');
  const sidebarIdx = html.indexOf('id="fundMenu"');
  assert.ok(layerIdx > 0 && bodyIdx > 0);
  assert.ok(layerIdx < bodyIdx, "搜索层应位于 .body 之上");
  assert.ok(bodyIdx < sidebarIdx, "左侧菜单在 .body 内，应在搜索层下方");

  // 第三层：左侧菜单拆成「净值走势 / 历史位置」与「模拟定投」两项
  assert.match(html, /data-view="fund-nav"/);
  assert.match(html, /data-view="fund-dca"/);
  assert.match(html, /净值走势 \/ 历史位置/);
  assert.match(html, /模拟定投/);

  // 两个子视图用 data-fund-pane 分组
  assert.match(html, /data-fund-pane="fund-nav"/);
  assert.match(html, /data-fund-pane="fund-dca"/);

  const mainView = readFileSync(join(root, "assets", "fund", "view.js"), "utf8");
  assert.match(mainView, /showFundView\(pane\)/);
  assert.match(mainView, /funds\/categories/);
  assert.match(mainView, /funds\/search-history/);
  assert.match(mainView, /runDca\(\)/);
});

test("股票模块也是三层：搜索层全宽居中、位于左侧菜单之上", () => {
  const layerIdx = html.indexOf('id="stockSearchLayer"');
  const bodyIdx = html.indexOf('<div class="body">');
  const menuIdx = html.indexOf('id="stockMenu"');
  assert.ok(layerIdx > 0 && bodyIdx > 0 && menuIdx > 0);
  assert.ok(layerIdx < bodyIdx, "股票搜索层应位于 .body 之上");
  assert.ok(bodyIdx < menuIdx, "股票左侧菜单应在搜索层下方");

  // 搜索层与「看图表」解耦：viewChart 里不再有搜索框
  const chartSection = html.slice(html.indexOf('id="viewChart"'), html.indexOf('id="viewFinance"'));
  assert.ok(!chartSection.includes('id="searchBox"'), "搜索框不应留在图表视图内");
  assert.ok(!chartSection.includes('id="historyWrap"'), "搜索历史不应留在图表视图内");

  // 两个搜索层都居中
  assert.ok(html.includes('class="layer-inner"'));
  assert.equal((html.match(/class="layer-inner"/g) || []).length, 2, "股票与基金搜索层都要有居中容器");

  const appJs = readFileSync(join(root, "assets", "app.js"), "utf8");
  assert.match(appJs, /el\("stockSearchLayer"\)\.hidden = isFund/);
  assert.ok(html.includes('id="stockSelected"'), "缺少已选证券指示器");

  const css = readFileSync(join(root, "assets", "app.css"), "utf8");
  assert.match(css, /\.layer-inner \{[^}]*max-width/);
});

test("股票模块：财报数据菜单与视图已接线", () => {
  assert.match(html, /data-view="finance"/);
  assert.match(html, /财报数据/);
  assert.doesNotMatch(html, /本期未开放/, "原来的「财务概览」占位应已被真实功能替换");
  assert.ok(html.includes('id="viewFinance"'), "缺少财报视图容器");
  assert.ok(html.includes('id="financeCharts"'));
  assert.ok(html.includes('id="financeTableWrap"'));

  const appJs = readFileSync(join(root, "assets", "app.js"), "utf8");
  assert.match(appJs, /name !== "finance"/, "switchView 白名单缺少 finance");
  assert.match(appJs, /el\("viewFinance"\)\.hidden = name !== "finance"/);
  assert.match(appJs, /showFinanceView\(state\.stock\)/);
  assert.match(appJs, /initFinanceView\(\)/);
});

test("子视图标识在 菜单 / switchView / data-fund-pane / showFundView 四处一致", () => {
  // 踩过的坑：HTML 写 nav/dca、JS 比对 fund-nav/fund-dca，两个面板一起被隐藏；
  // 另一次是 app.js 把「非 dca」硬编码成 fund-nav，新增第三个菜单会被错误路由。
  // 这里把四处取值锁死，任何一处漏改都会立刻失败。
  const expected = ["fund-compare", "fund-dca", "fund-nav"];
  const paneValues = [...new Set([...html.matchAll(/data-fund-pane="([^"]+)"/g)].map((m) => m[1]))].sort();
  const menuValues = [...new Set([...html.matchAll(/data-view="(fund-[^"]+)"/g)].map((m) => m[1]))].sort();
  assert.deepEqual(paneValues, expected, "data-fund-pane 取值与菜单不一致");
  assert.deepEqual(menuValues, expected, "左侧菜单缺少子视图");

  const appJs = readFileSync(join(root, "assets", "app.js"), "utf8");
  const mainView = readFileSync(join(root, "assets", "fund", "view.js"), "utf8");
  expected.forEach((v) => {
    assert.ok(appJs.includes('"' + v + '"'), "switchView 白名单缺少 " + v);
    assert.ok(mainView.includes('"' + v + '"'), "showFundView 缺少 " + v);
  });
  assert.doesNotMatch(appJs, /showFundView\(name === "fund-dca"/, "不得再把非 dca 硬编码为 fund-nav");
  assert.match(appJs, /showFundView\(\/\*\* @type/, "应直接把子视图名传给 showFundView");
});

test("切换子视图会自动呈现数据，档案卡默认收起不挡内容", () => {
  const mainView = readFileSync(join(root, "assets", "fund", "view.js"), "utf8");
  // 切到「模拟定投」必须自动跑一次回测，否则用户只看到空面板
  assert.match(mainView, /if \(changed && state\.fund\)/);
  assert.match(mainView, /target === "fund-dca"\) runDca\(\)/);
  // 档案卡默认收起，可展开
  assert.ok(html.includes('id="fundProfileToggle"'));
  assert.ok(html.includes('id="fundProfileDetail"'));
  assert.match(mainView, /setProfileExpanded\(false\)/);
  // app.js 负责第二层的显隐
  const appJs = readFileSync(join(root, "assets", "app.js"), "utf8");
  assert.match(appJs, /el\("fundSearchLayer"\)\.hidden = !isFund/);
});
