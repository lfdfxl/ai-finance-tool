/* 顶栏搜索状态提示单测：当前标的、加载中文案、分组隔离与占位回退。 */

import test, { beforeEach } from "node:test";
import assert from "node:assert/strict";
import {
  refreshSearchStatus, resetSearchStatus, setSearchLoading, setSearchTarget
} from "../assets/search-status.js";

function makeClassList() {
  const set = new Set();
  return {
    toggle(name, force) {
      const on = force === undefined ? !set.has(name) : !!force;
      if (on) set.add(name);
      else set.delete(name);
      return on;
    },
    contains(name) { return set.has(name); }
  };
}

const trigger = {
  classList: makeClassList(),
  attrs: {},
  text: { textContent: "" },
  spinner: { hidden: true },
  querySelector(sel) {
    if (sel === ".gs-text") return this.text;
    if (sel === ".gs-spinner") return this.spinner;
    return null;
  },
  setAttribute(k, v) { this.attrs[k] = String(v); }
};

let activeTab = "stock";
globalThis.document = {
  getElementById(id) { return id === "globalSearchTrigger" ? trigger : null; },
  querySelector(sel) {
    if (sel !== ".topbar .tab.is-active") return null;
    return { getAttribute(name) { return name === "data-tab" ? activeTab : null; } };
  }
};

beforeEach(() => {
  activeTab = "stock";
  trigger.text.textContent = "";
  trigger.attrs = {};
  trigger.spinner.hidden = true;
  resetSearchStatus();
});

test("默认显示占位文案且不展示加载态", () => {
  assert.equal(trigger.text.textContent, "搜索股票 / 基金");
  assert.equal(trigger.classList.contains("has-target"), false);
  assert.equal(trigger.classList.contains("is-loading"), false);
  assert.equal(trigger.spinner.hidden, true);
  assert.equal(trigger.attrs["aria-busy"], "false");
});

test("选中股票后立即显示名称与代码，加载中追加进度文案", () => {
  setSearchTarget("stock", "中国移动", "600941");
  assert.equal(trigger.text.textContent, "中国移动 600941");
  assert.equal(trigger.classList.contains("has-target"), true);
  assert.equal(trigger.classList.contains("is-loading"), false);
  assert.equal(trigger.attrs["aria-busy"], "false");
  assert.match(trigger.attrs.title, /当前股票：中国移动 600941/);

  setSearchLoading("stock", true);
  assert.equal(trigger.text.textContent, "正在加载 中国移动 600941…");
  assert.equal(trigger.classList.contains("is-loading"), true);
  assert.equal(trigger.spinner.hidden, false);
  assert.equal(trigger.attrs["aria-busy"], "true");
  assert.match(trigger.attrs.title, /正在加载数据/);

  setSearchLoading("stock", false);
  assert.equal(trigger.text.textContent, "中国移动 600941");
  assert.equal(trigger.classList.contains("is-loading"), false);
  assert.equal(trigger.spinner.hidden, true);
});

test("基金分组只显示基金状态，不串用股票状态", () => {
  setSearchTarget("stock", "中国移动", "600941");
  activeTab = "fund";
  refreshSearchStatus();
  assert.equal(trigger.text.textContent, "搜索股票 / 基金");

  setSearchTarget("fund", "易方达蓝筹精选", "005827");
  assert.equal(trigger.text.textContent, "易方达蓝筹精选 005827");
  setSearchLoading("fund", true);
  assert.equal(trigger.text.textContent, "正在加载 易方达蓝筹精选 005827…");

  activeTab = "stock";
  refreshSearchStatus();
  assert.equal(trigger.text.textContent, "中国移动 600941");
  assert.equal(trigger.classList.contains("is-loading"), false);
});

test("市场分组不显示个股或基金标的，回落占位文案", () => {
  setSearchTarget("stock", "贵州茅台", "600519");
  setSearchTarget("fund", "易方达蓝筹精选", "005827");
  activeTab = "market";
  refreshSearchStatus();
  assert.equal(trigger.text.textContent, "搜索股票 / 基金");
  assert.equal(trigger.classList.contains("has-target"), false);
  assert.equal(trigger.classList.contains("is-loading"), false);
});

test("切换标的后旧的加载态被清除", () => {
  setSearchTarget("stock", "中国移动", "600941");
  setSearchLoading("stock", true);
  setSearchTarget("stock", "贵州茅台", "600519");
  assert.equal(trigger.text.textContent, "贵州茅台 600519");
  assert.equal(trigger.classList.contains("is-loading"), false);
  assert.equal(trigger.spinner.hidden, true);
});
