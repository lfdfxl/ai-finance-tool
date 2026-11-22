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
  features: [],
  vipUsers: [],
  vipEditing: false,
  vipEditId: 0,
  vipCatalog: []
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
  ["users", "vip", "ai", "modules", "features", "service"].forEach(function (name) {
    var pane = el("adminTab" + name.charAt(0).toUpperCase() + name.slice(1));
    if (pane) pane.hidden = name !== tab;
  });
  setError("adminPanelError", "");
  if (tab !== "vip") stopVipAutoRefresh();
  if (tab === "users") loadUsers();
  if (tab === "vip") { loadVipUsers(); startVipAutoRefresh(); }
  if (tab === "ai") loadAiPanel();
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
    var html = '<table class="admin-table"><thead><tr><th>模块名称</th><th>普通用户可访问</th></tr></thead><tbody>';
    data.items.forEach(function (item, i) {
      html += "<tr><td>" + esc(item.name || item.moduleKey) + "</td><td>"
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

// ------------------------------------------------------------ VIP 用户
var vipTimer = null;

function startVipAutoRefresh() {
  stopVipAutoRefresh();
  vipTimer = window.setInterval(function () {
    // 正在编辑配额/模型范围时不刷新表格，避免打断输入
    if (!state.vipEditing) loadVipUsers(true);
  }, 5000);
}
function stopVipAutoRefresh() {
  if (vipTimer) { window.clearInterval(vipTimer); vipTimer = null; }
}

/** -1 表示不限，统一显示成「不限」而不是甩个负数给管理员看。 */
function quotaCell(used, total) {
  return total < 0 ? "不限（已用 " + used + "）" : total + " 次（已用 " + used + "）";
}

function loadVipUsers(silent) {
  return request("/admin/vip-users").then(function (users) {
    state.vipUsers = users;
    if (!users.length) {
      el("vipUserTable").innerHTML = '<p class="admin-empty">暂无 VIP 账号，点右上角「+ 新建 VIP」创建。</p>';
      return;
    }
    var html = '<table class="admin-table"><thead><tr>'
      + "<th>账号</th><th>显示名称</th><th>状态</th><th>累计额度</th><th>今日</th>"
      + "<th>剩余</th><th>可用模型</th><th>最近调用</th><th>操作</th>"
      + "</tr></thead><tbody>";
    users.forEach(function (u) {
      html += "<tr><td>" + esc(u.username) + "</td><td>" + esc(u.displayName || "—") + "</td><td>"
        + (u.enabled ? "启用" : "停用") + "</td><td>" + quotaCell(u.quotaUsed, u.quotaTotal)
        + "</td><td>" + u.todayUsed + " / " + (u.quotaDaily < 0 ? "不限" : u.quotaDaily)
        + "</td><td>" + (u.remaining < 0 ? "不限" : u.remaining + " 次") + "</td><td>"
        + esc((u.models || []).join("、") || "未分配") + "</td><td>"
        + esc(u.lastCallAt ? u.lastCallAt.replace("T", " ").slice(0, 16) : "—") + "</td><td>"
        + '<button class="chip" data-vip-quota="' + u.id + '" type="button">配额</button> '
        + '<button class="chip" data-vip-models="' + u.id + '" type="button">模型范围</button> '
        + '<button class="chip" data-vip-usage="' + u.id + '" type="button">明细</button> '
        + '<button class="chip" data-vip-toggle="' + u.id + '" type="button">'
        + (u.enabled ? "停用" : "启用") + "</button> "
        + '<button class="chip" data-vip-pwd="' + u.id + '" type="button">重置密码</button> '
        + '<button class="chip" data-vip-del="' + u.id + '" type="button">删除</button>'
        + "</td></tr>";
    });
    el("vipUserTable").innerHTML = html + "</tbody></table>";
  }).catch(function (err) {
    if (!silent) setError("adminPanelError", err.message);
  });
}

function findVip(id) {
  return state.vipUsers.find(function (x) { return String(x.id) === String(id); });
}

function createVip() {
  var total = Number(el("vipNewQuotaTotal").value || 0);
  var daily = Number(el("vipNewQuotaDaily").value || 0);
  var body = {
    username: el("vipNewUsername").value.trim(),
    password: el("vipNewPassword").value,
    displayName: el("vipNewDisplayName").value.trim(),
    quotaTotal: total === 0 ? 200 : total,
    quotaDaily: daily === 0 ? 50 : daily,
    note: el("vipNewNote").value.trim()
  };
  request("/admin/vip-users", { method: "POST", body: body }).then(function () {
    el("vipUserForm").hidden = true;
    ["vipNewUsername", "vipNewPassword", "vipNewDisplayName", "vipNewQuotaTotal",
      "vipNewQuotaDaily", "vipNewNote"].forEach(function (id) { el(id).value = ""; });
    toast("VIP 账号已创建");
    loadVipUsers();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function openVipQuota(id) {
  var u = findVip(id);
  if (!u) return;
  state.vipEditing = true;
  state.vipEditId = Number(id);
  el("vipModelEditor").hidden = true;
  el("vipQuotaEditor").hidden = false;
  el("vipQuotaWho").textContent = "修改配额：" + u.username;
  el("vipQuotaTotal").value = String(u.quotaTotal);
  el("vipQuotaDaily").value = String(u.quotaDaily);
  el("vipQuotaReset").checked = false;
}

function saveVipQuota() {
  request("/admin/vip-users/" + state.vipEditId + "/quota", {
    method: "PUT",
    body: {
      quotaTotal: Number(el("vipQuotaTotal").value || 0),
      quotaDaily: Number(el("vipQuotaDaily").value || 0),
      resetUsed: el("vipQuotaReset").checked
    }
  }).then(function () {
    el("vipQuotaEditor").hidden = true;
    state.vipEditing = false;
    toast("配额已保存");
    loadVipUsers();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function openVipModels(id) {
  var u = findVip(id);
  if (!u) return;
  state.vipEditing = true;
  state.vipEditId = Number(id);
  el("vipQuotaEditor").hidden = true;
  request("/admin/vip-models?vipUserId=" + encodeURIComponent(id)).then(function (items) {
    state.vipCatalog = items;
    el("vipModelEditor").hidden = false;
    el("vipModelWho").textContent = "模型范围：" + u.username;
    el("vipModelBox").innerHTML = items.map(function (m, i) {
      return '<label class="admin-model-item"><input type="checkbox" data-vip-model="' + i + '"'
        + (m.granted ? " checked" : "") + (m.enabled ? "" : " disabled")
        + " />" + esc(m.name) + "（" + esc(m.modelKey) + "）"
        + (m.enabled ? "" : " · 已停用") + "</label>";
    }).join("");
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function saveVipModels() {
  var keys = Array.from(el("vipModelBox").querySelectorAll("[data-vip-model]"))
    .filter(function (box) { return box.checked && !box.disabled; })
    .map(function (box) { return state.vipCatalog[Number(box.getAttribute("data-vip-model"))].modelKey; });
  request("/admin/vip-users/" + state.vipEditId + "/models", {
    method: "PUT", body: { models: keys }
  }).then(function () {
    el("vipModelEditor").hidden = true;
    state.vipEditing = false;
    toast("模型范围已保存");
    loadVipUsers();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function showVipUsage(id) {
  request("/admin/vip-users/" + id + "/usage").then(function (u) {
    var box = el("vipUsageDetail");
    var head = '<div class="admin-toolbar"><strong>调用明细：'
      + esc((findVip(id) || {}).username || "") + '</strong>'
      + '<button class="chip" data-vip-usage-close="1" type="button">收起</button></div>'
      + '<p class="admin-section-desc">累计 ' + u.quotaUsed + " 次，今日 " + u.todayUsed
      + " 次，剩余 " + (u.remaining < 0 ? "不限" : u.remaining + " 次") + "</p>";
    var rows = u.recentCalls || [];
    if (!rows.length) {
      box.innerHTML = head + '<p class="admin-empty">还没有调用记录。</p>';
    } else {
      box.innerHTML = head + '<table class="admin-table"><thead><tr>'
        + "<th>时间</th><th>模型</th><th>结果</th><th>耗时</th><th>字数（问/答）</th><th>错误</th>"
        + "</tr></thead><tbody>" + rows.map(function (c) {
          return "<tr><td>" + esc(c.at.replace("T", " ").slice(0, 19)) + "</td><td>"
            + esc(c.model) + "</td><td>" + (c.status === "OK" ? "成功" : "失败") + "</td><td>"
            + c.latencyMs + " ms</td><td>" + c.promptChars + " / " + c.replyChars + "</td><td>"
            + esc(c.error || "—") + "</td></tr>";
        }).join("") + "</tbody></table>";
    }
    box.hidden = false;
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function handleVipClick(e) {
  var t = e.target;
  var quota = t.getAttribute("data-vip-quota");
  var models = t.getAttribute("data-vip-models");
  var usage = t.getAttribute("data-vip-usage");
  var toggle = t.getAttribute("data-vip-toggle");
  var pwd = t.getAttribute("data-vip-pwd");
  var del = t.getAttribute("data-vip-del");
  if (quota) { openVipQuota(quota); return; }
  if (models) { openVipModels(models); return; }
  if (usage) { showVipUsage(usage); return; }
  if (toggle) {
    var u = findVip(toggle);
    request("/admin/vip-users/" + toggle, { method: "PATCH", body: { enabled: !u.enabled } })
      .then(loadVipUsers).catch(function (err) { setError("adminPanelError", err.message); });
    return;
  }
  if (pwd) {
    var next = window.prompt("新密码（至少 8 位）：", "");
    if (next) {
      request("/admin/vip-users/" + pwd, { method: "PATCH", body: { password: next } })
        .then(function () { toast("密码已重置"); })
        .catch(function (err) { setError("adminPanelError", err.message); });
    }
    return;
  }
  if (del) {
    if (window.confirm("删除该 VIP 账号？其登录令牌将立即失效。")) {
      request("/admin/vip-users/" + del, { method: "DELETE" })
        .then(function () { toast("VIP 账号已删除"); loadVipUsers(); })
        .catch(function (err) { setError("adminPanelError", err.message); });
    }
  }
}

// ------------------------------------------------------------ 模型配置
var aiState = { vendors: [], providers: [], models: [], editing: 0, current: 0 };

function loadVendors() {
  if (aiState.vendors.length) return Promise.resolve(aiState.vendors);
  return request("/admin/ai-vendors").then(function (list) {
    aiState.vendors = list;
    var select = el("aiVendorSelect");
    select.innerHTML = list.map(function (v) {
      return '<option value="' + v.vendor + '">' + esc(v.label) + "</option>";
    }).join("");
    return list;
  });
}

function loadAiPanel() {
  loadVendors().then(function () {
    renderAiProviders();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function vendorOf(vendor) {
  return aiState.vendors.find(function (v) { return v.vendor === vendor; }) || null;
}

function renderAiProviders() {
  request("/admin/ai-providers").then(function (list) {
    aiState.providers = list;
    if (!list.length) {
      el("aiProviderTable").innerHTML =
        '<p class="admin-empty">还没有配置任何厂商。点右上角「+ 新增厂商」，选一个内置厂商填 Key 即可。</p>';
      el("aiModelSection").hidden = true;
      return;
    }
    var html = '<table class="admin-table"><thead><tr>'
      + "<th>配置名称</th><th>厂商</th><th>BaseURL</th><th>密钥</th><th>模型数</th><th>状态</th><th>操作</th>"
      + "</tr></thead><tbody>";
    list.forEach(function (p) {
      html += "<tr><td>" + esc(p.name) + "</td><td>" + esc(p.vendorLabel || p.vendor)
        + "</td><td class=\"admin-url\">" + esc(p.baseUrl) + "</td><td>"
        + (p.hasApiKey ? esc(p.apiKeyHint) : (p.isLocal ? "本地免密钥" : "未设置")) + "</td><td>"
        + p.modelCount + "</td><td>" + (p.enabled ? "启用" : "停用") + "</td><td>"
        + '<button class="chip" data-ai-models="' + p.id + '" type="button">模型</button> '
        + '<button class="chip" data-ai-edit="' + p.id + '" type="button">编辑</button> '
        + '<button class="chip" data-ai-test="' + p.id + '" type="button">测试</button> '
        + '<button class="chip" data-ai-toggle="' + p.id + '" type="button">'
        + (p.enabled ? "停用" : "启用") + "</button> "
        + '<button class="chip" data-ai-del="' + p.id + '" type="button">删除</button>'
        + "</td></tr>";
    });
    el("aiProviderTable").innerHTML = html + "</tbody></table>";
    if (!aiState.current && list.length) openModels(list[0].id);
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function openProviderForm(provider) {
  aiState.editing = provider ? provider.id : 0;
  el("aiProviderForm").hidden = false;
  el("aiTestResult").hidden = true;
  if (provider) {
    el("aiVendorSelect").value = provider.vendor;
    el("aiName").value = provider.name;
    el("aiBaseUrl").value = provider.baseUrl;
    el("aiApiKey").value = "";
    el("aiApiKey").placeholder = provider.hasApiKey
      ? "已保存 " + provider.apiKeyHint + "，留空不修改" : "填写 API Key";
    el("aiTimeout").value = String(provider.timeoutSeconds);
    el("aiIsLocal").checked = !!provider.isLocal;
  } else {
    el("aiName").value = "";
    el("aiApiKey").value = "";
    el("aiApiKey").placeholder = "留空表示不修改已存密钥";
    el("aiTimeout").value = "60";
    vendorChanged(true);
  }
  showVendorHint();
}

function vendorChanged(force) {
  var v = vendorOf(el("aiVendorSelect").value);
  if (!v) return;
  if (force || !el("aiBaseUrl").value.trim()) el("aiBaseUrl").value = v.baseUrl || "";
  el("aiIsLocal").checked = !!v.isLocal;
  // 名称仍是某个厂商的默认名（用户没自定义）时，跟着切换；否则保留用户输入
  var current = el("aiName").value.trim();
  var isAuto = !current || aiState.vendors.some(function (x) { return x.label === current; });
  if (isAuto) el("aiName").value = v.label;
  showVendorHint();
}

function showVendorHint() {
  var v = vendorOf(el("aiVendorSelect").value);
  el("aiVendorHint").textContent = v ? v.hint || "" : "";
  var samples = v && v.sampleModels && v.sampleModels.length
    ? "　常见模型：" + v.sampleModels.join("、") : "";
  el("aiVendorHint").textContent = (v ? v.hint || "" : "") + samples;
}

function saveProvider() {
  var payload = {
    vendor: el("aiVendorSelect").value,
    name: el("aiName").value.trim(),
    baseUrl: el("aiBaseUrl").value.trim(),
    timeoutSeconds: Number(el("aiTimeout").value || 60),
    isLocal: el("aiIsLocal").checked
  };
  var key = el("aiApiKey").value;
  var req;
  if (aiState.editing) {
    if (key) payload.apiKey = key;
    req = request("/admin/ai-providers/" + aiState.editing, { method: "PATCH", body: payload });
  } else {
    payload.apiKey = key;
    req = request("/admin/ai-providers", { method: "POST", body: payload });
  }
  req.then(function () {
    el("aiProviderForm").hidden = true;
    toast(aiState.editing ? "厂商配置已更新" : "厂商配置已创建");
    aiState.editing = 0;
    renderAiProviders();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function testCurrentProvider() {
  var body = {
    baseUrl: el("aiBaseUrl").value.trim(),
    apiKey: el("aiApiKey").value,
    isLocal: el("aiIsLocal").checked
  };
  if (aiState.editing) body.providerId = aiState.editing;
  var box = el("aiTestResult");
  box.hidden = false;
  box.className = "admin-test-result";
  box.textContent = "正在测试…";
  request("/admin/ai-providers/test", { method: "POST", body: body }).then(function (data) {
    box.className = "admin-test-result " + (data.ok ? "is-ok" : "is-bad");
    box.textContent = data.message + (data.ok && data.models.length
      ? "；示例：" + data.models.slice(0, 6).join("、") : "");
  }).catch(function (err) {
    box.className = "admin-test-result is-bad";
    box.textContent = err.message;
  });
}

function handleProviderClick(e) {
  var t = e.target;
  var models = t.getAttribute("data-ai-models");
  var edit = t.getAttribute("data-ai-edit");
  var test = t.getAttribute("data-ai-test");
  var toggle = t.getAttribute("data-ai-toggle");
  var del = t.getAttribute("data-ai-del");
  if (models) { openModels(models); return; }
  if (edit) {
    var p = aiState.providers.find(function (x) { return String(x.id) === edit; });
    if (p) openProviderForm(p);
    return;
  }
  if (test) {
    var provider = aiState.providers.find(function (x) { return String(x.id) === test; });
    if (!provider) return;
    aiState.editing = provider.id;
    el("aiProviderForm").hidden = true;
    openProviderForm(provider);
    el("aiProviderForm").hidden = false;
    testCurrentProvider();
    return;
  }
  if (toggle) {
    var target = aiState.providers.find(function (x) { return String(x.id) === toggle; });
    request("/admin/ai-providers/" + toggle, { method: "PATCH", body: { enabled: !target.enabled } })
      .then(renderAiProviders).catch(function (err) { setError("adminPanelError", err.message); });
    return;
  }
  if (del) {
    if (window.confirm("删除该厂商配置？其下模型与 VIP 授权会一并删除。")) {
      request("/admin/ai-providers/" + del, { method: "DELETE" }).then(function () {
        toast("厂商配置已删除");
        if (String(aiState.current) === del) { aiState.current = 0; el("aiModelSection").hidden = true; }
        renderAiProviders();
      }).catch(function (err) { setError("adminPanelError", err.message); });
    }
  }
}

// -------------------------------------------------------------- 模型管理
function openModels(providerId) {
  aiState.current = Number(providerId);
  var provider = aiState.providers.find(function (p) { return p.id === aiState.current; });
  el("aiModelSection").hidden = false;
  el("aiModelTitle").textContent = "模型：" + (provider ? provider.name : "");
  el("aiRemoteBox").hidden = true;
  el("aiModelForm").hidden = true;
  // 切换厂商时清空上一家的测试对话，避免串味
  el("aiChatLog").innerHTML = '<p class="admin-empty">发一条消息，确认模型能正常回复。</p>';
  el("aiChatMeta").textContent =
    "用已保存的配置真实调用一次（同一链路：思考强度、上下文裁剪、超时），不扣 VIP 配额";
  el("aiChatText").value = "";
  loadModels();
}

function loadModels() {
  if (!aiState.current) return;
  request("/admin/ai-models?providerId=" + aiState.current).then(function (list) {
    aiState.models = list;
    if (!list.length) {
      el("aiModelTable").innerHTML = '<p class="admin-empty">该厂商还没有模型。'
        + "点「从厂商拉取模型」或「+ 手动添加」。</p>";
      renderChatModelOptions();
      return;
    }
    var html = '<table class="admin-table"><thead><tr>'
      + "<th>模型</th><th>显示名</th><th>上下文（token）</th><th>思考强度</th>"
      + "<th>最大输出（0=不传）</th><th>默认</th><th>状态</th><th>操作</th></tr></thead><tbody>";
    list.forEach(function (m) {
      html += "<tr><td>" + esc(m.upstreamModel) + "</td><td>" + esc(m.name) + "</td><td>"
        + '<input class="admin-cell-input" type="number" min="1024" step="1024" value="'
        + m.contextWindow + '" data-am-ctx="' + esc(m.modelKey) + '" /></td><td>'
        + '<select class="admin-cell-select" data-am-reason="' + esc(m.modelKey) + '">'
        + ["off", "low", "medium", "high"].map(function (r) {
          return '<option value="' + r + '"' + (m.reasoning === r ? " selected" : "") + ">" + r + "</option>";
        }).join("") + "</select></td><td>"
        + '<input class="admin-cell-input" type="number" min="0" step="256" value="'
        + m.maxTokens + '" data-am-max="' + esc(m.modelKey) + '" /></td><td>'
        + '<input type="radio" name="aiDefault" data-am-default="' + esc(m.modelKey) + '"'
        + (m.isDefault ? " checked" : "") + " /></td><td>"
        + (m.enabled ? "启用" : "停用") + "</td><td>"
        + '<button class="chip" data-am-toggle="' + esc(m.modelKey) + '" type="button">'
        + (m.enabled ? "停用" : "启用") + "</button> "
        + '<button class="chip" data-am-del="' + esc(m.modelKey) + '" type="button">删除</button>'
        + "</td></tr>";
    });
    el("aiModelTable").innerHTML = html + "</tbody></table>";
    renderChatModelOptions();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

/** 测试对话的模型下拉：只列当前厂商下已启用的模型。 */
function renderChatModelOptions() {
  var select = el("aiChatModel");
  if (!select) return;
  var prev = select.value;
  var usable = aiState.models.filter(function (m) { return m.enabled; });
  select.innerHTML = usable.map(function (m) {
    return '<option value="' + esc(m.modelKey) + '">' + esc(m.upstreamModel) + "</option>";
  }).join("");
  if (prev && usable.some(function (m) { return m.modelKey === prev; })) select.value = prev;
  var btn = el("aiChatSend");
  if (btn) btn.disabled = !usable.length;
}

function appendChatBubble(role, text) {
  var log = el("aiChatLog");
  if (log.querySelector(".admin-empty")) log.innerHTML = "";
  var wrap = document.createElement("div");
  wrap.className = "admin-chat-msg admin-chat-msg--" + role;
  var p = document.createElement("p");
  p.textContent = text;
  wrap.appendChild(p);
  log.appendChild(wrap);
  log.scrollTop = log.scrollHeight;
}

function sendAiChat() {
  var text = el("aiChatText").value.trim();
  var modelKey = el("aiChatModel").value;
  if (!text || !modelKey) return;
  appendChatBubble("user", text);
  el("aiChatText").value = "";
  el("aiChatMeta").textContent = "调用中…";
  el("aiChatSend").disabled = true;
  request("/admin/ai-test-chat", {
    method: "POST", body: { modelKey: modelKey, messages: [{ role: "user", content: text }] }
  }).then(function (data) {
    appendChatBubble("assistant", data.reply);
    el("aiChatMeta").textContent = "调用成功 · 实际模型 " + data.model + " · 耗时 " + data.latencyMs + " ms";
  }).catch(function (err) {
    appendChatBubble("error", "调用失败：" + err.message);
    el("aiChatMeta").textContent = "调用失败";
  }).then(function () {
    var btn = el("aiChatSend");
    if (btn) btn.disabled = false;
  });
}

function patchModel(key, payload) {
  return request("/admin/ai-models/" + encodeURIComponent(key), { method: "PATCH", body: payload })
    .then(function () { toast("模型参数已保存"); loadModels(); })
    .catch(function (err) { setError("adminPanelError", err.message); });
}

function handleModelChange(e) {
  var t = e.target;
  var ctx = t.getAttribute("data-am-ctx");
  var reason = t.getAttribute("data-am-reason");
  var max = t.getAttribute("data-am-max");
  var def = t.getAttribute("data-am-default");
  if (ctx) patchModel(ctx, { contextWindow: Number(t.value || 131072) });
  else if (reason) patchModel(reason, { reasoning: t.value });
  else if (max) patchModel(max, { maxTokens: Number(t.value || 0) });
  else if (def) patchModel(def, { isDefault: t.checked });
}

function handleModelClick(e) {
  var t = e.target;
  var toggle = t.getAttribute("data-am-toggle");
  var del = t.getAttribute("data-am-del");
  if (toggle) {
    var m = aiState.models.find(function (x) { return x.modelKey === toggle; });
    patchModel(toggle, { enabled: !m.enabled });
  } else if (del) {
    if (window.confirm("删除模型 " + del + "？相关 VIP 授权会一并移除。")) {
      request("/admin/ai-models/" + encodeURIComponent(del), { method: "DELETE" })
        .then(function () { toast("模型已删除"); loadModels(); renderAiProviders(); })
        .catch(function (err) { setError("adminPanelError", err.message); });
    }
  }
}

function fetchRemoteModels() {
  if (!aiState.current) return;
  var box = el("aiRemoteBox");
  box.hidden = false;
  box.textContent = "正在从厂商拉取模型列表…";
  request("/admin/ai-providers/" + aiState.current + "/remote-models").then(function (list) {
    if (!list.length) { box.textContent = "厂商没有返回模型，请手动添加。"; return; }
    var existing = {};
    aiState.models.forEach(function (m) { existing[m.upstreamModel] = true; });
    box.innerHTML = '<div class="admin-remote-head"><strong>可导入模型（'
      + list.length + " 个）</strong>"
      + '<button class="chip" id="aiImportBatch" type="button">导入勾选的模型</button></div>'
      + '<div class="admin-remote-list">' + list.map(function (name, i) {
        var has = existing[name];
        return '<label class="admin-model-item"><input type="checkbox" data-remote="' + i + '"'
          + (has ? " disabled" : "") + " />" + esc(name)
          + (has ? ' <span class="admin-dim">（已存在）</span>' : "") + "</label>";
      }).join("") + "</div>";
    aiState.remote = list;
  }).catch(function (err) {
    box.textContent = "拉取失败：" + err.message;
  });
}

function importRemoteModels() {
  var names = Array.from(el("aiRemoteBox").querySelectorAll("[data-remote]"))
    .filter(function (b) { return b.checked && !b.disabled; })
    .map(function (b) { return aiState.remote[Number(b.getAttribute("data-remote"))]; });
  if (!names.length) { toast("请先勾选要导入的模型"); return; }
  request("/admin/ai-models/batch", {
    method: "POST",
    body: { providerId: aiState.current, models: names, contextWindow: 131072, reasoning: "off" }
  }).then(function (list) {
    toast("已导入 " + list.length + " 个模型");
    el("aiRemoteBox").hidden = true;
    loadModels();
    renderAiProviders();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function saveModel() {
  var body = {
    providerId: aiState.current,
    upstreamModel: el("aiModelUpstream").value.trim(),
    displayName: el("aiModelName").value.trim(),
    contextWindow: Number(el("aiModelContext").value || 131072),
    reasoning: el("aiModelReasoning").value,
    maxTokens: Number(el("aiModelMaxTokens").value || 0)
  };
  var temp = el("aiModelTemp").value;
  if (temp !== "") body.temperature = Number(temp);
  request("/admin/ai-models", { method: "POST", body: body }).then(function () {
    el("aiModelForm").hidden = true;
    el("aiModelUpstream").value = "";
    el("aiModelName").value = "";
    toast("模型已添加");
    loadModels();
    renderAiProviders();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

// ------------------------------------------------------------ 功能启停
function loadFeatures() {
  request("/admin/feature-flags").then(function (flags) {
    state.features = flags;
    var html = '<table class="admin-table"><thead><tr><th>功能名称</th><th>启用</th></tr></thead><tbody>';
    flags.forEach(function (f) {
      html += "<tr><td>" + esc(f.name) + "</td><td>"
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
  // ---- VIP 面板
  el("vipUserAdd").addEventListener("click", function () { el("vipUserForm").hidden = false; });
  el("vipNewCancel").addEventListener("click", function () { el("vipUserForm").hidden = true; });
  el("vipNewSave").addEventListener("click", createVip);
  el("vipUserTable").addEventListener("click", handleVipClick);
  el("vipRefresh").addEventListener("click", function () { loadVipUsers(); });
  el("vipQuotaSave").addEventListener("click", saveVipQuota);
  el("vipQuotaCancel").addEventListener("click", function () {
    el("vipQuotaEditor").hidden = true;
    state.vipEditing = false;
  });
  el("vipModelSave").addEventListener("click", saveVipModels);
  el("vipModelCancel").addEventListener("click", function () {
    el("vipModelEditor").hidden = true;
    state.vipEditing = false;
  });
  el("vipUsageDetail").addEventListener("click", function (e) {
    if (e.target.getAttribute("data-vip-usage-close")) el("vipUsageDetail").hidden = true;
  });
  // ---- 模型配置面板
  el("aiProviderAdd").addEventListener("click", function () { openProviderForm(null); });
  el("aiVendorSelect").addEventListener("change", function () { vendorChanged(true); });
  el("aiSaveBtn").addEventListener("click", saveProvider);
  el("aiTestBtn").addEventListener("click", testCurrentProvider);
  el("aiCancelBtn").addEventListener("click", function () {
    el("aiProviderForm").hidden = true;
    aiState.editing = 0;
  });
  el("aiProviderTable").addEventListener("click", handleProviderClick);
  el("aiModelTable").addEventListener("change", handleModelChange);
  el("aiModelTable").addEventListener("click", handleModelClick);
  el("aiFetchModels").addEventListener("click", fetchRemoteModels);
  el("aiModelAddBtn").addEventListener("click", function () { el("aiModelForm").hidden = false; });
  el("aiModelSave").addEventListener("click", saveModel);
  el("aiModelCancel").addEventListener("click", function () { el("aiModelForm").hidden = true; });
  el("aiRemoteBox").addEventListener("click", function (e) {
    if (e.target.id === "aiImportBatch") importRemoteModels();
  });
  el("aiChatSend").addEventListener("click", sendAiChat);
  el("aiChatText").addEventListener("keydown", function (e) {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      sendAiChat();
    }
  });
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
