/* ===========================================================================
   主题切换（浅色 / 深色）
   作者: WorkBuddy   创建: 2026-12-20

   只做三件事：
     1. 读本地偏好（默认浅色）；
     2. 在 <html> 上写 data-theme，样式全部由 CSS 变量覆盖；
     3. 对外提供变化回调，让 ECharts 等 canvas 图表按新配色重绘。

   不重建 DOM、不引入框架、不加载外部资源；localStorage 不可用时静默降级。
   =========================================================================== */

/** @typedef {"light"|"dark"} Theme */

export const THEME_KEY = "affin-theme";

/**
 * 归一化主题值：只认 dark，其余一律当浅色。
 * @param {unknown} value
 * @returns {Theme}
 */
export function normalizeTheme(value) {
  return value === "dark" ? "dark" : "light";
}

/**
 * 读取偏好。默认浅色；存储不可用或值非法都退回浅色。
 * @param {Storage|null|undefined} store
 * @returns {Theme}
 */
export function readTheme(store) {
  try {
    return normalizeTheme(store ? store.getItem(THEME_KEY) : null);
  } catch (e) {
    return "light";
  }
}

/**
 * 写回偏好。存储不可用时静默忽略。
 * @param {Storage|null|undefined} store
 * @param {Theme} theme
 * @returns {void}
 */
export function writeTheme(store, theme) {
  try {
    if (store) store.setItem(THEME_KEY, normalizeTheme(theme));
  } catch (e) {
    /* 隐私模式下 localStorage 可能抛错：主题仍在本次会话内生效 */
  }
}

/**
 * 把主题写到文档根元素。仅改属性，不触碰布局。
 * @param {{documentElement: HTMLElement}} doc
 * @param {Theme} theme
 * @returns {void}
 */
export function applyThemeToDocument(doc, theme) {
  var root = doc.documentElement;
  if (theme === "dark") root.setAttribute("data-theme", "dark");
  else root.removeAttribute("data-theme");
}

/**
 * 按钮文案：显示「切换后」的目标主题，避免用户误读当前状态。
 * @param {Theme} current
 * @returns {string}
 */
export function themeButtonLabel(current) {
  return current === "dark" ? "◐ 切换浅色" : "◐ 切换深色";
}

/**
 * 切换主题：返回切换后的值，调用方负责重绘图表。
 * @param {Theme} current
 * @returns {Theme}
 */
export function nextTheme(current) {
  return current === "dark" ? "light" : "dark";
}
