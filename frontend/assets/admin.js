/* ===========================================================================
   AI 分析分支：管理员专用页面(8849)逻辑。

   本页独立于普通用户展示页：必须先登录管理员账号才能看到管理功能。
   包含：用户管理 / 模块访问权限 / 功能启停 / 服务快捷启停。
   普通用户页(8848)不含本模块的任何入口，也不加载本文件。
   =========================================================================== */

const API = "/api/v1";
const TOKEN_KEY = "affin.adminToken";

var state = {
  token: sessionStorage.getItem(TOKEN_KEY) || "",
  user: null,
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

/** 统一请求：自动带管理员令牌。401 时回到登录态。 */
function request(path, options) {
  var init = Object.assign({ headers: {} }, options || {});
  init.headers = Object.assign({ Accept: "application/json" }, init.headers || {});
  if (state.token) init.headers.Authorization = "Bearer " + state.token;
  if (init.body && typeof init.body !== "string") {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(init.body);
  }
  return fetch(API + path, init)
    .then(function (r) {
      if (r.status === 401) { showLogin(); throw new Error("登录已过期，请重新登录"); }
      return r.json().catch(function () { return null; });
    })
    .then(function (body) {
      if (!body) throw new Error("服务无响应或响应格式异常");
      if (body.code !== "OK") throw new Error(body.message || "请求失败");
      return body.data;
    });
}

function setError(id, msg) {
  var box = el(id);
  box.textContent = msg || "";
  box.hidden = !msg;
}

// ------------------------------------------------------------------ 登录态
function showLogin() {
  el("loginView").hidden = false;
  el("adminView").hidden = true;
  setError("loginError", "");
  state.user = null;
  var u = el("adminUser");
  if (u) u.focus();
}
function showAdmin() {
  el("loginView").hidden = true;
  el("adminView").hidden = false;
  el("adminIdentity").textContent = "当前登录：" + (state.user && state.user.displayName
    ? state.user.displayName : state.user.username) + "（管理员）";
}

function submitLogin() {
  var username = el("adminUser").value.trim();
  var password = el("adminPassword").value;
  if (!username || !password) return;
  setError("loginError", "");
  request("/auth/login", {
    method: "POST", body: { username: username, password: password }
  }).then(function (data) {
    if (data.role !== "ADMIN") {
      setError("loginError", "该账号是普通用户，不能进入管理后台。");
      return;
    }
    state.token = data.token;
    sessionStorage.setItem(TOKEN_KEY, data.token);
    el("adminPassword").value = "";
    state.user = data;
    showAdmin();
    switchTab(state.tab);
  }).catch(function (err) {
    setError("loginError", err.message || "登录失败");
  });
}

function logout() {
  state.token = "";
  state.user = null;
  sessionStorage.removeItem(TOKEN_KEY);
  showLogin();
  toast("已退出管理员登录");
}

// ------------------------------------------------------------------ 面板
function switchTab(tab) {
  state.tab = tab;
  Array.from(el("adminView").querySelectorAll("[data-admin-tab]")).forEach(function (b) {
    b.classList.toggle("is-active", b.getAttribute("data-admin-tab") === tab);
  });
  ["users", "modules", "features", "service"].forEach(function (name) {
    var pane = el("adminTab" + name.charAt(0).toUpperCase() + name.slice(1));
    if (pane) pane.hidden = name !== tab;
  });
  setError("adminPanelError", "");
  if (tab === "users") loadUsers();
  if (tab === "modules") loadModules();
  if (tab === "features") loadFeatures();
  if (tab === "service") showServiceStatus();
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
      html += "<tr><td>" + esc(item.moduleKey) + "</td><td>" + esc(item.moduleKey) + "</td><td>"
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
    toast("模块权限已保存，普通用户页面下次刷新生效");
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

// ------------------------------------------------------------ 功能启停
function loadFeatures() {
  request("/admin/feature-flags").then(function (flags) {
    state.features = flags;
    var html = '<table class="admin-table"><thead><tr><th>功能</th><th>key</th><th>启用</th></tr></thead><tbody>';
    flags.forEach(function (f) {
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
    toast("功能开关已更新");
  }).catch(function (err) {
    e.target.checked = !e.target.checked;
    setError("adminPanelError", err.message);
  });
}

// ------------------------------------------------------------ 服务控制
function showServiceStatus() {
  // 静态展示两端口状态说明；真实健康检查由浏览器直接请求各自端口的 /health。
  var box = el("serviceStatus");
  if (!box) return;
  box.innerHTML = '<div class="svc-line"><span class="svc-name">普通用户页面（8848）</span>'
    + '<span id="svcPublicState" class="svc-state">检测中…</span></div>'
    + '<div class="svc-line"><span class="svc-name">管理后台（8849）</span>'
    + '<span class="svc-state svc-ok">运行中（当前页面）</span></div>';
  fetch("http://" + window.location.hostname + ":8848/api/v1/health")
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (body) {
      var node = el("svcPublicState");
      if (!node) return;
      if (body && body.code === "OK") {
        node.textContent = "运行中";
        node.className = "svc-state svc-ok";
      } else {
        node.textContent = "未运行 / 不可达";
        node.className = "svc-state svc-bad";
      }
    })
    .catch(function () {
      var node = el("svcPublicState");
      if (node) { node.textContent = "未运行 / 不可达"; node.className = "svc-state svc-bad"; }
    });
}

function controlService(action) {
  var label = { restart: "重启", stop: "停止", start: "启动" }[action];
  var tip = action === "stop"
    ? "确认停止后端服务？两个页面都将无法访问，需手动运行 start.bat 恢复。"
    : "确认" + label + "后端服务？两个页面会短暂中断并自动恢复，请稍候刷新。";
  if (!window.confirm(tip)) return;
  request("/admin/service/control", {
    method: "POST", body: { action: action }
  }).then(function (data) {
    toast(data.message || (label + "指令已下发"));
    if (action === "stop") {
      el("serviceHint").textContent = "服务已下发停止指令。恢复请手动运行 start.bat。";
    } else {
      el("serviceHint").textContent = "服务正在后台" + label + "，约 10 秒后请刷新本页并验证普通页面。";
      window.setTimeout(function () { location.reload(); }, 12000);
    }
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function bind() {
  el("loginForm").addEventListener("submit", function (e) { e.preventDefault(); submitLogin(); });
  el("adminLogout").addEventListener("click", logout);
  Array.from(el("adminView").querySelectorAll("[data-admin-tab]")).forEach(function (b) {
    b.addEventListener("click", function () { switchTab(b.getAttribute("data-admin-tab")); });
  });
  el("adminUserAdd").addEventListener("click", function () { el("adminUserForm").hidden = false; });
  el("newUserCancel").addEventListener("click", function () { el("adminUserForm").hidden = true; });
  el("newUserSave").addEventListener("click", createUser);
  el("adminUserTable").addEventListener("click", handleUserClick);
  el("adminModuleRole").addEventListener("change", loadModules);
  el("adminModuleSave").addEventListener("click", saveModules);
  el("adminFeatureTable").addEventListener("change", toggleFeature);
  ["restart", "stop", "start"].forEach(function (action) {
    var btn = el("svc" + action.charAt(0).toUpperCase() + action.slice(1));
    if (btn) btn.addEventListener("click", function () { controlService(action); });
  });
}

export function initAdmin() {
  bind();
  if (state.token) {
    // 已有令牌：校验身份后直接进入管理面板
    request("/auth/me").then(function (me) {
      state.user = me;
      showAdmin();
      switchTab(state.tab);
    }).catch(function () { showLogin(); });
  } else {
    showLogin();
  }
}

// 自启动：app.js 有 init() 自调用，管理页同样必须自己调用，
// 否则 bind() 从不执行 -> 登录表单走浏览器原生提交 -> 页面刷新、输入清空、停在本页。
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initAdmin);
} else {
  initAdmin();
}
