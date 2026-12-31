/* ===========================================================================
   顶栏全局搜索入口的状态提示：当前选中 / 正在加载的股票或基金
   创建时间: 2026-12-31

   选股 / 选基后行情、回测要等几秒，弹层又已经收起；如果顶栏仍写「搜索股票 /
   基金」，用户无法确认任务是否已经开始。本模块只负责把「当前标的 + 是否加载中」
   写进顶栏按钮：#globalSearchTrigger 的文案、旋转指示与 title/aria-busy。
   取数逻辑（apiGet / loadChart / runDca）仍在各视图，不在此处。

   显示规则跟随当前一级分组（顶栏 .tab.is-active 的 data-tab）：
     - stock 分组显示个股状态，fund 分组显示基金状态，market 分组显示默认文案。
     - 分组切换后需要重新渲染：由 app.js 的 switchView 调 refreshSearchStatus()。
   =========================================================================== */

/** @typedef {"stock"|"fund"} SearchScope */

/**
 * 每个范围当前记住的标的与加载态。
 * @type {Record<SearchScope, {name: string, code: string, loading: boolean}>}
 */
var entries = {
  stock: { name: "", code: "", loading: false },
  fund: { name: "", code: "", loading: false }
};

/**
 * 当前一级分组（从顶栏 Tab 的选中态读取，窄屏隐藏顶栏 Tab 时仍有效）。
 * @returns {"market"|"stock"|"fund"} 分组名
 */
function activeGroup() {
  var tab = document.querySelector(".topbar .tab.is-active");
  var name = tab ? tab.getAttribute("data-tab") : "";
  if (name === "market" || name === "fund" || name === "stock") return name;
  return "stock";
}

/**
 * 把当前分组对应的状态写进顶栏搜索按钮。
 * @returns {void}
 */
export function refreshSearchStatus() {
  var trigger = document.getElementById("globalSearchTrigger");
  if (!trigger) return;
  var text = /** @type {HTMLElement|null} */ (trigger.querySelector(".gs-text"));
  var spinner = /** @type {HTMLElement|null} */ (trigger.querySelector(".gs-spinner"));
  var group = activeGroup();
  var entry = group === "fund" ? entries.fund : (group === "stock" ? entries.stock : null);
  var name = entry ? entry.name : "";
  var code = entry ? entry.code : "";
  var hasTarget = name !== "";
  var loading = hasTarget && !!entry && entry.loading;
  var targetLabel = name + (code ? " " + code : "");
  var label = hasTarget ? (loading ? "正在加载 " + targetLabel + "…" : targetLabel) : "搜索股票 / 基金";
  if (text) text.textContent = label;
  trigger.classList.toggle("has-target", hasTarget);
  trigger.classList.toggle("is-loading", loading);
  if (spinner) spinner.hidden = !loading;
  trigger.setAttribute("aria-busy", loading ? "true" : "false");
  var kind = group === "fund" ? "基金" : "股票";
  trigger.setAttribute("title", hasTarget
    ? "当前" + kind + "：" + targetLabel + (loading ? "（正在加载数据）" : "")
      + " · 点击或 Ctrl/⌘ + K 重新搜索"
    : "全局搜索（Ctrl/⌘ + K）");
}

/**
 * 记录选中的标的（清掉上一只标的的加载态）。
 * @param {SearchScope} scope 范围
 * @param {string} name 名称
 * @param {string} code 代码
 * @returns {void}
 */
export function setSearchTarget(scope, name, code) {
  entries[scope] = { name: name, code: code, loading: false };
  refreshSearchStatus();
}

/**
 * 更新当前标的的加载态。
 * @param {SearchScope} scope 范围
 * @param {boolean} loading 是否加载中
 * @returns {void}
 */
export function setSearchLoading(scope, loading) {
  entries[scope].loading = loading;
  refreshSearchStatus();
}

/**
 * 清空某个范围的状态（用于测试隔离，避免用例间互相污染）。
 * @param {SearchScope} [scope] 不传则清空全部
 * @returns {void}
 */
export function resetSearchStatus(scope) {
  if (scope) {
    entries[scope] = { name: "", code: "", loading: false };
  } else {
    entries.stock = { name: "", code: "", loading: false };
    entries.fund = { name: "", code: "", loading: false };
  }
  refreshSearchStatus();
}
