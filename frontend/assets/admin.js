/* ===========================================================================
   AI 分析分支：管理员登录、用户管理、模块权限、功能启停。
   普通用户不登录即可使用数据展示页；设置入口在管理员登录后才会出现。
   =========================================================================== */

const API = "/api/v1";
const TOKEN_KEY = "affin.adminToken";

/** 页面菜单 key -> 后端模块 key / 功能开关 key */
const VIEW_MODULE = Object.freeze({
  "valuation-chart": "valuation-chart", finance: "finance", dividend: "dividend",
  "peer-compare": "peer-compare", "fund-nav": "fund-nav",
  "fund-dca": "dca", "fund-compare": "fund-compare"
});
const MODULE_FEATURE = Object.freeze({
  "valuation-chart": "data_display", finance: "finance", dividend: "dividend",
  "peer-compare": "peer_compare", "fund-nav": "data_display",
  dca: "dca", "fund-compare": "fund_compare"
});

var state = {
  token: sessionStorage.getItem(TOKEN_KEY) || "",
  config: null,
  tab: "users",
  users: [],
  modules: [],
  features: []
};

function el(id) {
  var node = document.getElementById(id);
  if (!node) throw new Error("页面缺少必需的 DOM 元素：#" + id);
  return node;
}
function esc(v) {
  return String(v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
function toast(msg) {
  var box = document.createElement("div");
  box.className = "alert alert--info";
  box.style.position = "fixed";
  box.style.right = "18px";
  box.style.bottom = "18px";
  box.style.zIndex = "120";
  box.style.maxWidth = "420px";
  box.textContent = msg;
  document.body.appendChild(box);
  window.setTimeout(function () { if (box.parentNode) box.parentNode.removeChild(box); }, 3200);
}

/** 统一请求：自动带管理员令牌，错误码直接抛给调用方。 */
function request(path, options) {
  var init = Object.assign({ headers: {} }, options || {});
  init.headers = Object.assign({ Accept: "application/json" }, init.headers || {});
  if (state.token) init.headers.Authorization = "Bearer " + state.token;
  if (init.body && typeof init.body !== "string") {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(init.body);
  }
  return fetch(API + path, init)
    .then(function (r) { return r.json().catch(function () { return null; }); })
    .then(function (body) {
      if (!body) throw new Error("服务无响应或响应格式异常");
      if (body.code !== "OK") throw new Error(body.message || "请求失败");
      return body.data;
    });
}

function isAdmin() {
  return !!(state.config && state.config.authenticated && state.config.user
    && state.config.user.role === "ADMIN");
}

/** 按后端权限隐藏菜单与子视图面板；管理员始终全开。 */
function applyVisibility(cfg) {
  var moduleAllowed = {};
  (cfg.modules || []).forEach(function (m) { moduleAllowed[m.moduleKey] = m.allowed !== false; });
  var featureEnabled = {};
  (cfg.features || []).forEach(function (f) { featureEnabled[f.featureKey] = f.enabled !== false; });

  function visible(key) {
    if (isAdmin()) return true;
    var moduleKey = VIEW_MODULE[key];
    if (!moduleKey) return true;
    return moduleAllowed[moduleKey] !== false
      && featureEnabled[MODULE_FEATURE[moduleKey]] !== false;
  }

  Array.from(document.querySelectorAll("[data-view]")).forEach(function (btn) {
    btn.hidden = !visible(btn.getAttribute("data-view"));
  });
  Array.from(document.querySelectorAll("[data-fund-pane]")).forEach(function (pane) {
    pane.hidden = !visible(pane.getAttribute("data-fund-pane"));
  });
  // 当前激活模块被停用时，自动切到第一个仍可见的模块，避免"菜单没了但内容还在"
  var active = document.querySelector(".menu-item.is-active");
  if (active && active.hidden) {
    var first = Array.from(document.querySelectorAll(".menu-item")).find(function (b) { return !b.hidden; });
    if (first) first.click();
  }
}

function showAdminUI() {
  el("adminLoginBtn").hidden = true;
  el("settingsBtn").hidden = false;
}
function hideAdminUI() {
  el("adminLoginBtn").hidden = false;
  el("settingsBtn").hidden = true;
  el("adminPanel").hidden = true;
}

function setError(id, msg) {
  var box = el(id);
  box.textContent = msg || "";
  box.hidden = !msg;
}

/** 拉取当前生效权限，刷新页面可见性。 */
export function refreshAccess() {
  return request("/access/effective").then(function (cfg) {
    state.config = cfg;
    applyVisibility(cfg);
    if (isAdmin()) showAdminUI(); else hideAdminUI();
    return cfg;
  }).catch(function () {
    state.config = null;
    hideAdminUI();
    return null;
  });
}

// ------------------------------------------------------------------ 登录
function openLogin() {
  setError("adminLoginError", "");
  el("adminLoginModal").hidden = false;
  el("adminUser").focus();
}
function closeLogin() { el("adminLoginModal").hidden = true; }

function submitLogin() {
  var username = el("adminUser").value.trim();
  var password = el("adminPassword").value;
  if (!username || !password) return;
  setError("adminLoginError", "");
  request("/auth/login", {
    method: "POST", body: { username: username, password: password }
  }).then(function (data) {
    if (data.role !== "ADMIN") {
      setError("adminLoginError", "该账号是普通用户，无需登录即可查看数据，也不能进入设置。");
      return;
    }
    state.token = data.token;
    sessionStorage.setItem(TOKEN_KEY, data.token);
    el("adminPassword").value = "";
    closeLogin();
    return refreshAccess().then(function () {
      if (isAdmin()) openPanel();
    });
  }).catch(function (err) {
    setError("adminLoginError", err.message || "登录失败");
  });
}

function logout() {
  state.token = "";
  sessionStorage.removeItem(TOKEN_KEY);
  el("adminPanel").hidden = true;
  refreshAccess();
  toast("已退出管理员登录");
}

// ------------------------------------------------------------------ 面板
function openPanel() {
  if (!isAdmin()) { toast("设置功能仅管理员可用"); return; }
  el("adminPanel").hidden = false;
  switchTab(state.tab);
}
function switchTab(tab) {
  state.tab = tab;
  Array.from(el("adminPanel").querySelectorAll("[data-admin-tab]")).forEach(function (b) {
    b.classList.toggle("is-active", b.getAttribute("data-admin-tab") === tab);
  });
  ["users", "modules", "features"].forEach(function (name) {
    el("adminTab" + name.charAt(0).toUpperCase() + name.slice(1)).hidden = name !== tab;
  });
  setError("adminPanelError", "");
  if (tab === "users") loadUsers();
  if (tab === "modules") loadModules();
  if (tab === "features") loadFeatures();
}

// -------------------------------------------------------------- 用户管理
function loadUsers() {
  request("/admin/users").then(function (users) {
    state.users = users;
    var html = '<table class="admin-table"><thead><tr>'
      + "<th>ID</th><th>账号</th><th>显示名称</th><th>角色</th><th>状态</th><th>操作</th>"
      + "</tr></thead><tbody>";
    users.forEach(function (u) {
      html += "<tr><td>" + u.id + "</td><td>" + esc(u.username) + "</td><td>"
        + esc(u.displayName || "—") + "</td><td>"
        + (u.role === "ADMIN" ? "管理员" : "普通用户") + "</td><td>"
        + (u.enabled ? "启用" : "停用") + "</td><td>"
        + '<button class="chip" data-user-toggle="' + u.id + '" type="button">'
        + (u.enabled ? "停用" : "启用") + "</button> "
        + '<button class="chip" data-user-pwd="' + u.id + '" type="button">重置密码</button> '
        + '<button class="chip" data-user-del="' + u.id + '" type="button">删除</button>'
        + "</td></tr>";
    });
    el("adminUserTable").innerHTML = html + "</tbody></table>";
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function patchUser(id, payload) {
  request("/admin/users/" + id, { method: "PATCH", body: payload })
    .then(loadUsers).catch(function (err) { setError("adminPanelError", err.message); });
}

function handleUserClick(e) {
  var t = e.target;
  var toggle = t.getAttribute("data-user-toggle");
  var pwd = t.getAttribute("data-user-pwd");
  var del = t.getAttribute("data-user-del");
  if (toggle) {
    var u = state.users.find(function (x) { return String(x.id) === toggle; });
    patchUser(Number(toggle), { enabled: !u.enabled });
  } else if (pwd) {
    var next = window.prompt("新密码（至少 8 位）：", "");
    if (next) patchUser(Number(pwd), { password: next });
  } else if (del) {
    if (window.confirm("确认删除该账号？")) {
      request("/admin/users/" + del, { method: "DELETE" })
        .then(loadUsers).catch(function (err) { setError("adminPanelError", err.message); });
    }
  }
}

function createUser() {
  var body = {
    username: el("newUsername").value.trim(),
    password: el("newPassword").value,
    displayName: el("newDisplayName").value.trim(),
    role: el("newRole").value
  };
  request("/admin/users", { method: "POST", body: body }).then(function () {
    el("adminUserForm").hidden = true;
    el("newUsername").value = "";
    el("newPassword").value = "";
    el("newDisplayName").value = "";
    loadUsers();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

// ------------------------------------------------------------ 模块权限
function loadModules() {
  var role = el("adminModuleRole").value;
  request("/admin/module-permissions?role=" + encodeURIComponent(role)).then(function (data) {
    state.modules = data.items;
    var html = '<table class="admin-table"><thead><tr><th>模块</th><th>key</th><th>普通用户可访问</th></tr></thead><tbody>';
    data.items.forEach(function (item, i) {
      var name = item.moduleKey;
      html += "<tr><td>" + esc(name) + "</td><td>" + esc(item.moduleKey) + "</td><td>"
        + '<input type="checkbox" data-module-index="' + i + '"'
        + (item.allowed ? " checked" : "") + " /></td></tr>";
    });
    el("adminModuleTable").innerHTML = html + "</tbody></table>";
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function saveModules() {
  var items = Array.from(el("adminModuleTable").querySelectorAll("[data-module-index]"))
    .map(function (box) {
      return {
        moduleKey: state.modules[Number(box.getAttribute("data-module-index"))].moduleKey,
        allowed: box.checked
      };
    });
  request("/admin/module-permissions", {
    method: "PUT",
    body: { role: el("adminModuleRole").value, items: items }
  }).then(function () {
    refreshAccess();
    toast("模块权限已保存");
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

// ------------------------------------------------------------ 功能启停
function loadFeatures() {
  request("/admin/feature-flags").then(function (flags) {
    state.features = flags;
    var html = '<table class="admin-table"><thead><tr><th>功能</th><th>key</th><th>启用</th></tr></thead><tbody>';
    flags.forEach(function (f, i) {
      html += "<tr><td>" + esc(f.name) + "</td><td>" + esc(f.featureKey) + "</td><td>"
        + '<input type="checkbox" data-feature="' + esc(f.featureKey) + '"'
        + (f.enabled ? " checked" : "") + " /></td></tr>";
    });
    el("adminFeatureTable").innerHTML = html + "</tbody></table>";
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function toggleFeature(e) {
  var key = e.target.getAttribute("data-feature");
  if (!key) return;
  request("/admin/feature-flags/" + encodeURIComponent(key), {
    method: "PUT", body: { enabled: e.target.checked }
  }).then(function () {
    refreshAccess();
    toast("功能开关已更新");
  }).catch(function (err) {
    e.target.checked = !e.target.checked;
    setError("adminPanelError", err.message);
  });
}

function bind() {
  el("adminLoginBtn").addEventListener("click", openLogin);
  el("adminLoginCancel").addEventListener("click", closeLogin);
  el("adminLoginForm").addEventListener("submit", function (e) { e.preventDefault(); submitLogin(); });
  el("settingsBtn").addEventListener("click", openPanel);
  el("adminPanelClose").addEventListener("click", function () { el("adminPanel").hidden = true; });
  el("adminLogout").addEventListener("click", logout);
  Array.from(el("adminPanel").querySelectorAll("[data-admin-tab]")).forEach(function (b) {
    b.addEventListener("click", function () { switchTab(b.getAttribute("data-admin-tab")); });
  });
  el("adminUserAdd").addEventListener("click", function () { el("adminUserForm").hidden = false; });
  el("newUserCancel").addEventListener("click", function () { el("adminUserForm").hidden = true; });
  el("newUserSave").addEventListener("click", createUser);
  el("adminUserTable").addEventListener("click", handleUserClick);
  el("adminModuleRole").addEventListener("change", loadModules);
  el("adminModuleSave").addEventListener("click", saveModules);
  el("adminFeatureTable").addEventListener("change", toggleFeature);
}

export function initAdmin() {
  bind();
  return refreshAccess();
}
