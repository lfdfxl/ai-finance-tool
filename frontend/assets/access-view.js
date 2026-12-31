/* ===========================================================================
   普通用户展示页(8848)的菜单可见性控制。

   只做一件事：读取只读的 /access/effective（普通端口强制 USER 视角），
   把被管理员关掉的模块/功能对应的菜单与子面板隐藏。
   这里不含任何登录、令牌或设置逻辑 —— 那些都属于 8849 管理页 admin.js。
   =========================================================================== */

const API = "/api/v1";

/** @typedef {{moduleKey: string, allowed: boolean}} AccessModuleItem */
/** @typedef {{featureKey: string, enabled: boolean}} AccessFeatureItem */
/** @typedef {{modules: AccessModuleItem[], features: AccessFeatureItem[]}} AccessConfig */

/** 页面菜单 key -> 后端模块 key / 功能开关 key */
/** @type {Record<string, string>} */
const VIEW_MODULE = Object.freeze({
  "valuation-chart": "valuation-chart", market: "market", finance: "finance",
  dividend: "dividend", "peer-compare": "peer-compare", "fund-nav": "fund-nav",
  "fund-dca": "dca", "fund-compare": "fund-compare"
});
/** @type {Record<string, string>} */
const MODULE_FEATURE = Object.freeze({
  "valuation-chart": "data_display", market: "market", finance: "finance",
  dividend: "dividend", "peer-compare": "peer_compare", "fund-nav": "data_display",
  dca: "dca", "fund-compare": "fund_compare"
});

/** @param {AccessConfig} cfg */
function applyVisibility(cfg) {
  /** @type {Record<string, boolean>} */
  const moduleAllowed = {};
  (cfg.modules || []).forEach(function (m) { moduleAllowed[m.moduleKey] = m.allowed !== false; });
  /** @type {Record<string, boolean>} */
  const featureEnabled = {};
  (cfg.features || []).forEach(function (f) { featureEnabled[f.featureKey] = f.enabled !== false; });

  /** @param {string|null} key */
  function visible(key) {
    if (!key) return true;
    const moduleKey = VIEW_MODULE[key];
    if (!moduleKey) return true;
    const featureKey = MODULE_FEATURE[moduleKey];
    return moduleAllowed[moduleKey] !== false
      && (!featureKey || featureEnabled[featureKey] !== false);
  }

  Array.from(document.querySelectorAll("[data-view]")).forEach(function (btn) {
    /** @type {HTMLElement} */ (btn).hidden = !visible(btn.getAttribute("data-view"));
  });
  Array.from(document.querySelectorAll("[data-fund-pane]")).forEach(function (pane) {
    /** @type {HTMLElement} */ (pane).hidden = !visible(pane.getAttribute("data-fund-pane"));
  });
  // 市场侧栏 / 移动端市场胶囊等按后端模块 key 直接控制显隐
  Array.from(document.querySelectorAll("[data-module]")).forEach(function (node) {
    const moduleKey = node.getAttribute("data-module") || "";
    const featureKey = MODULE_FEATURE[moduleKey];
    /** @type {HTMLElement} */ (node).hidden = !(moduleAllowed[moduleKey] !== false
      && (!featureKey || featureEnabled[featureKey] !== false));
  });

  // 当前激活菜单被停用则自动切到第一个仍可见的菜单，避免"菜单没了内容还在"
  const active = document.querySelector(".menu-item.is-active");
  if (active && /** @type {HTMLElement} */ (active).hidden) {
    const first = Array.from(document.querySelectorAll(".menu-item")).find(function (b) {
      return !/** @type {HTMLElement} */ (b).hidden;
    });
    if (first) /** @type {HTMLElement} */ (first).click();
  }
  // 一级 Tab 被停用（如 market 模块关闭）时切到第一个可见 Tab
  const activeTab = document.querySelector(".tab.is-active");
  if (activeTab && /** @type {HTMLElement} */ (activeTab).hidden) {
    const firstTab = Array.from(document.querySelectorAll(".tab")).find(function (b) {
      return !/** @type {HTMLElement} */ (b).hidden;
    });
    if (firstTab) /** @type {HTMLElement} */ (firstTab).click();
  }
}

/** 拉取当前生效配置并应用菜单隐藏。普通用户无需登录、无需令牌。 */
export function initAccessView() {
  return fetch(API + "/access/effective", { headers: { Accept: "application/json" } })
    .then(function (r) { return r.json().catch(function () { return null; }); })
    .then(function (body) {
      if (body && body.code === "OK" && body.data) applyVisibility(body.data);
    })
    .catch(function () { /* 权限配置拉取失败时保持全部可见，不影响主流程 */ });
}
