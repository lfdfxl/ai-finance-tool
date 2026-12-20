/* 主题切换单测：默认浅色、非法值兜底、切换往返、文档属性副作用。 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  THEME_KEY, normalizeTheme, readTheme, writeTheme,
  themeButtonLabel, nextTheme, applyThemeToDocument
} from "../assets/theme.js";

function fakeStore(initial) {
  const data = new Map(initial ? [[THEME_KEY, initial]] : []);
  return {
    getItem: (k) => (data.has(k) ? data.get(k) : null),
    setItem: (k, v) => data.set(k, String(v)),
    _data: data
  };
}

test("默认浅色：无存储、空值、非法值都归一为 light", () => {
  assert.equal(normalizeTheme(null), "light");
  assert.equal(normalizeTheme("dark"), "dark");
  assert.equal(normalizeTheme("DARK"), "light");
  assert.equal(normalizeTheme(42), "light");
  assert.equal(readTheme(null), "light");
  assert.equal(readTheme(fakeStore()), "light");
  assert.equal(readTheme(fakeStore("weird")), "light");
});

test("写入与读回：dark 往返一致", () => {
  const store = fakeStore();
  writeTheme(store, "dark");
  assert.equal(store._data.get(THEME_KEY), "dark");
  assert.equal(readTheme(store), "dark");
  writeTheme(store, "light");
  assert.equal(readTheme(store), "light");
});

test("存储抛错时静默降级，不影响主题切换", () => {
  const bad = {
    getItem() { throw new Error("denied"); },
    setItem() { throw new Error("denied"); }
  };
  assert.equal(readTheme(bad), "light");
  assert.doesNotThrow(() => writeTheme(bad, "dark"));
});

test("按钮文案显示切换后的目标主题", () => {
  assert.equal(themeButtonLabel("light"), "◐ 切换深色");
  assert.equal(themeButtonLabel("dark"), "◐ 切换浅色");
  assert.equal(nextTheme("light"), "dark");
  assert.equal(nextTheme("dark"), "light");
});

test("切换只改 data-theme 属性，不重建节点", () => {
  const root = {
    attrs: {},
    setAttribute(k, v) { this.attrs[k] = v; },
    removeAttribute(k) { delete this.attrs[k]; }
  };
  const doc = { documentElement: root };
  applyThemeToDocument(doc, "dark");
  assert.equal(root.attrs["data-theme"], "dark");
  applyThemeToDocument(doc, "light");
  assert.equal(root.attrs["data-theme"], undefined);
});

test("页面接线：主题按钮与深色样式块都在", () => {
  const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
  const css = readFileSync(new URL("../assets/app.css", import.meta.url), "utf8");
  assert.match(html, /id="themeToggle"/);
  assert.match(css, /html\[data-theme="dark"\]/);
  assert.match(css, /--bg:\s*#FFFFFF/);
});
