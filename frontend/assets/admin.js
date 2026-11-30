/* ===========================================================================
   AI 分析分支：管理员专用页面(8849)逻辑。

   本页独立于普通用户展示页：必须先登录管理员账号才能看到管理功能。
   包含：管理员管理 / VIP 用户管理 / 模型配置 / 模块访问权限 / 功能启停 /
        数据库连接 / 服务快捷启停。
   普通用户页(8848)不含本模块的任何入口，也不加载本文件。
   =========================================================================== */

const API = "/api/v1";
const TOKEN_KEY = "affin.adminToken";

/* ------------------------------------------------------------------ 类型
   字段与后端 app/dto/access.py、vip.py、ai.py 一一对应。 */
/**
 * 管理员 / 当前登录用户（对应 access.CurrentUser，登录时多带 token/expiresIn）。
 * @typedef {object} AdminUser
 * @property {number} id
 * @property {string} username
 * @property {"ADMIN"|"USER"} role
 * @property {string} displayName
 * @property {boolean} enabled
 * @property {string} [token]
 * @property {number} [expiresIn]
 */

/**
 * 用户管理表格行（对应 access.UserItem）。
 * @typedef {object} UserItem
 * @property {number} id
 * @property {string} username
 * @property {"ADMIN"|"USER"} role
 * @property {string} displayName
 * @property {boolean} enabled
 * @property {string} createdAt
 */

/**
 * 模块权限项（对应 access.ModulePermissionItem）。
 * @typedef {object} ModulePermissionItem
 * @property {string} moduleKey
 * @property {string} name
 * @property {boolean} allowed
 */

/**
 * 功能开关项（对应 access.FeatureFlagItem）。
 * @typedef {object} FeatureFlagItem
 * @property {string} featureKey
 * @property {string} name
 * @property {boolean} enabled
 */

/**
 * VIP 用户表格行（对应 vip.VipUserItem）。
 * @typedef {object} VipUserItem
 * @property {number} id
 * @property {string} username
 * @property {string} displayName
 * @property {boolean} enabled
 * @property {number} quotaTotal
 * @property {number} quotaDaily
 * @property {number} quotaUsed
 * @property {number} remaining
 * @property {number} todayUsed
 * @property {string[]} models
 * @property {string} note
 * @property {string} lastCallAt
 * @property {string} createdAt
 */

/**
 * 模型范围项（对应 vip.VipModelItem）。
 * @typedef {object} VipModelItem
 * @property {string} modelKey
 * @property {string} name
 * @property {boolean} enabled
 * @property {boolean} granted
 * @property {number} contextWindow
 * @property {string} providerName
 */

/**
 * VIP 调用明细（对应 vip.VipCallRecord）。
 * @typedef {object} VipCallRecord
 * @property {string} at
 * @property {string} model
 * @property {string} status
 * @property {number} latencyMs
 * @property {number} promptChars
 * @property {number} replyChars
 * @property {string} error
 */

/**
 * 内置厂商选项（对应 ai.VendorOption）。
 * @typedef {object} VendorOption
 * @property {string} vendor
 * @property {string} label
 * @property {string} baseUrl
 * @property {boolean} isLocal
 * @property {string[]} sampleModels
 * @property {string} hint
 * @property {string} reasoningStyle
 */

/**
 * 厂商配置项（对应 ai.ProviderItem）。
 * @typedef {object} ProviderItem
 * @property {number} id
 * @property {string} vendor
 * @property {string} vendorLabel
 * @property {string} name
 * @property {string} baseUrl
 * @property {string} apiKeyHint
 * @property {boolean} hasApiKey
 * @property {boolean} enabled
 * @property {boolean} isLocal
 * @property {number} timeoutSeconds
 * @property {number} modelCount
 * @property {string} createdAt
 */

/**
 * 模型配置项（对应 ai.ModelItem）。
 * @typedef {object} ModelItem
 * @property {string} modelKey
 * @property {string} name
 * @property {number} providerId
 * @property {string} providerName
 * @property {string} upstreamModel
 * @property {number} contextWindow
 * @property {"off"|"low"|"medium"|"high"} reasoning
 * @property {string} temperature
 * @property {number} maxTokens
 * @property {boolean} isDefault
 * @property {boolean} enabled
 */

/**
 * 管理页面板状态。
 * @typedef {object} AdminState
 * @property {string} token 管理员令牌
 * @property {AdminUser|null} user 当前登录用户
 * @property {string} tab 当前面板
 * @property {UserItem[]} users 用户列表
 * @property {ModulePermissionItem[]} modules 模块权限
 * @property {FeatureFlagItem[]} features 功能开关
 * @property {VipUserItem[]} vipUsers VIP 用户
 * @property {boolean} vipEditing 是否正在编辑 VIP 配额/模型
 * @property {number} vipEditId 正在编辑的 VIP id
 * @property {VipModelItem[]} vipCatalog 模型范围目录
 * @property {DbConfig|null} dbConfig 数据库连接面板的当前配置
 * @property {any} backup 自动备份设置（含 nextRunAt 等派生字段）
 * @property {any[]} backupRecords 备份执行记录
 * @property {SetupStatus|null} setup 初始化状态
 */

/**
 * 首次运行初始化状态（对应 /admin/setup 相关接口）。
 *
 * 单独抽成 typedef 而不是内联对象类型：state 字段一致性用例（tests/type-annotations.test.js）
 * 用 `@property {…} name` 的正则统计字段，内联对象里的 `}` 会把正则截断。
 * @typedef {object} SetupStatus
 * @property {boolean} initialized 是否已完成初始化
 * @property {number} userCount 已有用户数
 * @property {string} defaultUsername 建议的账号名
 */

/**
 * 模型配置面板状态。
 * @typedef {object} AiState
 * @property {VendorOption[]} vendors 内置厂商
 * @property {ProviderItem[]} providers 已配置厂商
 * @property {ModelItem[]} models 当前厂商的模型
 * @property {number} editing 正在编辑的厂商 id（0 表示新增）
 * @property {number} current 当前查看模型的厂商 id
 * @property {string[]} remote 最近一次拉取到的远端模型名
 */

/**
 * 数据库连接配置（对应 db_admin.DbConfigRequest / describe 返回体）。
 * @typedef {object} DbConfig
 * @property {"sqlite"|"mysql"|"postgresql"} backend
 * @property {string} host
 * @property {number} port
 * @property {string} name
 * @property {string} user
 * @property {boolean} hasPassword
 * @property {string} databaseUrl
 * @property {boolean} restartRequired
 */

/**
 * 管理页面全局状态。
 *
 * 注意：下面这条类型注解必须**紧贴** var state 声明，中间不能再插入任何
 * 注释块或 typedef——否则 TypeScript 会认为注解没有附着到声明上而直接忽略，
 * state 退回无注解推断（user → null、users → never[]），
 * 一次性产生十余条 TS2339 / TS2322 假错。
 * 详见 PITFALLS.md「JSDoc 注解被隔断导致类型检查失效」。
 * @type {AdminState}
 */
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
  vipCatalog: [],
  /** @type {DbConfig|null} */
  dbConfig: null,
  /** @type {any} 自动备份配置（含 nextRunAt 等派生字段） */
  backup: null,
  /** @type {any[]} 备份历史 */
  backupRecords: [],
  /** @type {{initialized:boolean,userCount:number,defaultUsername:string}|null} */
  setup: null
};

/**
 * 按 id 取元素，取不到直接抛（fail fast）。
 * @param {string} id 元素 id
 * @returns {HTMLElement} 对应元素
 */
function el(id) {
  var node = document.getElementById(id);
  if (!node) throw new Error("页面缺少必需的 DOM 元素：#" + id);
  return node;
}
/**
 * 取表单控件（input / select 通用，都有 .value）。
 * @param {string} id 元素 id
 * @returns {HTMLInputElement|HTMLSelectElement} 控件
 */
function field(id) {
  return /** @type {HTMLInputElement|HTMLSelectElement} */ (el(id));
}
/**
 * 取 input 控件（额外有 .checked / .placeholder）。
 * @param {string} id 元素 id
 * @returns {HTMLInputElement} 控件
 */
function input(id) {
  return /** @type {HTMLInputElement} */ (el(id));
}
/**
 * 取按钮控件（有 .disabled）。
 * @param {string} id 元素 id
 * @returns {HTMLButtonElement} 按钮
 */
function button(id) {
  return /** @type {HTMLButtonElement} */ (el(id));
}
/** @param {unknown} v 原始值 @returns {string} 转义后的文本 */
function esc(v) {
  return String(v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
/** @param {string} msg 提示文案 */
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

/**
 * 统一请求：自动带管理员令牌。
 *
 * 401 的处理分三种，不能一刀切（历史 bug：登录密码错也提示"登录已过期"）：
 *   - ``skipAuth``：登录接口用。不带令牌、不改登录态，直接把服务端文案抛给调用方
 *     （例如"账号或密码错误"）。
 *   - ``silent``：启动时校验令牌用。令牌无效只静默清理，不弹任何提示——
 *     同一个 127.0.0.1:8849 可能先连本机开发实例、后连 SSH 隧道对端，
 *     sessionStorage 里的旧令牌必然对不上，提示"过期"纯属误导。
 *   - 其它：会话中途失效，清令牌并回登录页，提示需要重新登录。
 *
 * @param {string} path 接口路径
 * @param {Record<string, any>} [options] fetch 选项（动态构造的请求体）
 * @returns {Promise<any>} 响应 data 段（由各调用点按 DTO 使用）
 */
function request(path, options) {
  var opts = options || {};
  var skipAuth = !!opts.skipAuth;
  var silent = !!opts.silent;
  var init = Object.assign({}, opts);
  delete init.skipAuth;
  delete init.silent;
  init.headers = Object.assign({ Accept: "application/json" }, init.headers || {});
  if (state.token && !skipAuth) init.headers.Authorization = "Bearer " + state.token;
  if (init.body && typeof init.body !== "string") {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(init.body);
  }
  return fetch(API + path, init)
    .then(function (r) {
      return r.json().catch(function () { return null; }).then(function (body) {
        if (r.status === 401) {
          if (skipAuth) {
            var denied = new Error((body && body.message) || "账号或密码错误");
            /** @type {any} */ (denied).status = 401;
            throw denied;
          }
          clearAuth();
          if (silent) {
            var stale = new Error("登录状态已失效");
            /** @type {any} */ (stale).status = 401;
            throw stale;
          }
          showLogin();
          var expired = new Error("登录状态已失效，请重新登录");
          /** @type {any} */ (expired).status = 401;
          throw expired;
        }
        if (!body) throw new Error("服务无响应或响应格式异常");
        if (body.code !== "OK") throw new Error(body.message || "请求失败");
        return body.data;
      });
    });
}

/** @param {string} id 错误容器 id @param {string} msg 文案 */
function setError(id, msg) {
  var box = el(id);
  box.textContent = msg || "";
  box.hidden = !msg;
}

// ------------------------------------------------------------------ 登录态
/** 隐藏所有顶层视图（登录 / 初始化 / 初始化完成 / 后台）。 */
function hideAllViews() {
  el("loginView").hidden = true;
  el("adminView").hidden = true;
  el("setupView").hidden = true;
  el("setupDoneView").hidden = true;
}

/** 清掉本地令牌与当前用户（不负责切页面）。 */
function clearAuth() {
  state.token = "";
  state.user = null;
  sessionStorage.removeItem(TOKEN_KEY);
}

function showLogin() {
  hideAllViews();
  el("loginView").hidden = false;
  setError("loginError", "");
  state.user = null;
  var u = el("adminUser");
  if (u) u.focus();
}
function showAdmin() {
  hideAllViews();
  el("adminView").hidden = false;
  var u = state.user;
  var name = u ? (u.displayName ? u.displayName : u.username) : "";
  el("adminIdentity").textContent = "当前登录：" + name + "（管理员）";
}

/** 首次运行：显示初始化引导。 */
function showSetup() {
  hideAllViews();
  el("setupView").hidden = false;
  setError("setupError", "");
  var user = input("setupUser");
  if (!user.value) user.value = (state.setup && state.setup.defaultUsername) || "admin";
  var pwd = input("setupPassword");
  if (pwd) pwd.focus();
}

/** 初始化成功：先强调保存，再由管理员点按钮进入后台。 */
function showSetupDone(/** @type {string} */ username) {
  hideAllViews();
  el("setupDoneView").hidden = false;
  el("setupDoneUser").textContent = username;
}

function submitSetup() {
  var username = field("setupUser").value.trim();
  var displayName = field("setupDisplay").value.trim();
  var password = field("setupPassword").value;
  var confirm = field("setupConfirm").value;
  var box = el("setupError");

  function fail(/** @type {string} */ message) {
    box.textContent = message;
    box.hidden = false;
  }
  box.hidden = true;

  if (!/^[A-Za-z0-9_.-]{3,32}$/.test(username)) {
    return fail("账号需 3-32 位，只能包含字母、数字、下划线、点或短横线");
  }
  if (password.length < 8) return fail("密码至少 8 位");
  if (password !== confirm) return fail("两次输入的密码不一致");

  var submit = button("setupSubmit");
  submit.disabled = true;
  request("/setup/admin", {
    method: "POST",
    skipAuth: true,
    body: {
      username: username,
      password: password,
      confirmPassword: confirm,
      displayName: displayName
    }
  }).then(function (data) {
    submit.disabled = false;
    state.token = data.token;
    sessionStorage.setItem(TOKEN_KEY, data.token);
    state.user = data.user;
    input("setupPassword").value = "";
    input("setupConfirm").value = "";
    showSetupDone(data.user.username);
  }).catch(function (err) {
    submit.disabled = false;
    fail(err.message || "创建失败，请重试");
  });
}

function submitLogin() {
  var username = field("adminUser").value.trim();
  var password = field("adminPassword").value;
  if (!username || !password) return;
  setError("loginError", "");
  request("/auth/login", {
    method: "POST", body: { username: username, password: password }, skipAuth: true
  }).then(function (data) {
    if (data.role !== "ADMIN") {
      setError("loginError", "该账号是普通用户，不能进入管理后台。");
      return;
    }
    state.token = data.token;
    sessionStorage.setItem(TOKEN_KEY, data.token);
    field("adminPassword").value = "";
    state.user = data;
    showAdmin();
    switchTab(state.tab);
  }).catch(function (err) {
    setError("loginError", err.message || "登录失败");
  });
}

function logout() {
  clearAuth();
  showLogin();
  toast("已退出管理员登录");
}

// ------------------------------------------------------------------ 面板
/** @param {string} tab 目标面板 */
function switchTab(tab) {
  state.tab = tab;
  Array.from(el("adminView").querySelectorAll("[data-admin-tab]")).forEach(function (b) {
    b.classList.toggle("is-active", b.getAttribute("data-admin-tab") === tab);
  });
  ["users", "vip", "ai", "modules", "features", "database", "backup", "service"].forEach(function (name) {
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
  if (tab === "database") loadDbConfig();
  if (tab === "backup") loadBackupPanel();
  if (tab === "service") showServiceStatus();
}

// -------------------------------------------------------------- 用户管理
function loadUsers() {
  request("/admin/users").then(function (users) {
    /** @type {UserItem[]} */
    var list = users;
    state.users = list;
    var html = '<table class="admin-table"><thead><tr>'
      + "<th>ID</th><th>账号</th><th>显示名称</th><th>角色</th><th>状态</th><th>操作</th>"
      + "</tr></thead><tbody>";
    list.forEach(function (u) {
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

/** @param {number} id 用户 id @param {Record<string, unknown>} payload 更新字段 */
function patchUser(id, payload) {
  request("/admin/users/" + id, { method: "PATCH", body: payload })
    .then(loadUsers).catch(function (err) { setError("adminPanelError", err.message); });
}

/** @param {Event} e 点击事件 */
function handleUserClick(e) {
  var t = /** @type {HTMLElement} */ (e.target);
  var toggle = t.getAttribute("data-user-toggle");
  var pwd = t.getAttribute("data-user-pwd");
  var del = t.getAttribute("data-user-del");
  if (toggle) {
    var u = state.users.find(function (/** @type {UserItem} */ x) { return String(x.id) === toggle; });
    if (u) patchUser(Number(toggle), { enabled: !u.enabled });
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
    username: field("newUsername").value.trim(),
    password: field("newPassword").value,
    displayName: field("newDisplayName").value.trim(),
    role: field("newRole").value
  };
  request("/admin/users", { method: "POST", body: body }).then(function () {
    el("adminUserForm").hidden = true;
    field("newUsername").value = "";
    field("newPassword").value = "";
    field("newDisplayName").value = "";
    loadUsers();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

// ------------------------------------------------------------ 模块权限
function loadModules() {
  var role = field("adminModuleRole").value;
  request("/admin/module-permissions?role=" + encodeURIComponent(role)).then(function (data) {
    /** @type {ModulePermissionItem[]} */
    var items = data.items;
    state.modules = items;
    var html = '<table class="admin-table"><thead><tr><th>模块名称</th><th>普通用户可访问</th></tr></thead><tbody>';
    items.forEach(function (item, i) {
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
      var m = state.modules[Number(box.getAttribute("data-module-index"))];
      return {
        moduleKey: m ? m.moduleKey : "",
        allowed: /** @type {HTMLInputElement} */ (box).checked
      };
    });
  request("/admin/module-permissions", {
    method: "PUT",
    body: { role: field("adminModuleRole").value, items: items }
  }).then(function () {
    toast("模块权限已保存，普通用户页面下次刷新生效");
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

// ------------------------------------------------------------ VIP 用户
/** @type {number|null} */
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

/** -1 表示不限，统一显示成「不限」而不是甩个负数给管理员看。
 * @param {number} used 已用次数 @param {number} total 总配额 */
function quotaCell(used, total) {
  return total < 0 ? "不限（已用 " + used + "）" : total + " 次（已用 " + used + "）";
}

/** @param {boolean} [silent] 静默失败（自动刷新时不弹错误） */
function loadVipUsers(silent) {
  return request("/admin/vip-users").then(function (users) {
    /** @type {VipUserItem[]} */
    var list = users;
    state.vipUsers = list;
    if (!list.length) {
      el("vipUserTable").innerHTML = '<p class="admin-empty">暂无 VIP 账号，点右上角「+ 新建 VIP」创建。</p>';
      return;
    }
    var html = '<table class="admin-table"><thead><tr>'
      + "<th>账号</th><th>显示名称</th><th>状态</th><th>累计额度</th><th>今日</th>"
      + "<th>剩余</th><th>可用模型</th><th>最近调用</th><th>操作</th>"
      + "</tr></thead><tbody>";
    list.forEach(function (u) {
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

/** @param {string|number} id VIP 用户 id @returns {VipUserItem|undefined} */
function findVip(id) {
  return state.vipUsers.find(function (/** @type {VipUserItem} */ x) { return String(x.id) === String(id); });
}

function createVip() {
  var total = Number(field("vipNewQuotaTotal").value || 0);
  var daily = Number(field("vipNewQuotaDaily").value || 0);
  var body = {
    username: field("vipNewUsername").value.trim(),
    password: field("vipNewPassword").value,
    displayName: field("vipNewDisplayName").value.trim(),
    quotaTotal: total === 0 ? 200 : total,
    quotaDaily: daily === 0 ? 50 : daily,
    note: field("vipNewNote").value.trim()
  };
  request("/admin/vip-users", { method: "POST", body: body }).then(function () {
    el("vipUserForm").hidden = true;
    ["vipNewUsername", "vipNewPassword", "vipNewDisplayName", "vipNewQuotaTotal",
      "vipNewQuotaDaily", "vipNewNote"].forEach(function (id) { field(id).value = ""; });
    toast("VIP 账号已创建");
    loadVipUsers();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

/** @param {string|number} id VIP 用户 id */
function openVipQuota(id) {
  var u = findVip(id);
  if (!u) return;
  state.vipEditing = true;
  state.vipEditId = Number(id);
  el("vipModelEditor").hidden = true;
  el("vipQuotaEditor").hidden = false;
  el("vipQuotaWho").textContent = "修改配额：" + u.username;
  field("vipQuotaTotal").value = String(u.quotaTotal);
  field("vipQuotaDaily").value = String(u.quotaDaily);
  input("vipQuotaReset").checked = false;
}

function saveVipQuota() {
  request("/admin/vip-users/" + state.vipEditId + "/quota", {
    method: "PUT",
    body: {
      quotaTotal: Number(field("vipQuotaTotal").value || 0),
      quotaDaily: Number(field("vipQuotaDaily").value || 0),
      resetUsed: input("vipQuotaReset").checked
    }
  }).then(function () {
    el("vipQuotaEditor").hidden = true;
    state.vipEditing = false;
    toast("配额已保存");
    loadVipUsers();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

/** @param {string|number} id VIP 用户 id */
function openVipModels(id) {
  const u = findVip(id);
  if (!u) return;
  state.vipEditing = true;
  state.vipEditId = Number(id);
  el("vipQuotaEditor").hidden = true;
  request("/admin/vip-models?vipUserId=" + encodeURIComponent(id)).then(function (items) {
    /** @type {VipModelItem[]} */
    var catalog = items;
    state.vipCatalog = catalog;
    el("vipModelEditor").hidden = false;
    el("vipModelWho").textContent = "模型范围：" + u.username;
    el("vipModelBox").innerHTML = catalog.map(function (m, i) {
      return '<label class="admin-model-item"><input type="checkbox" data-vip-model="' + i + '"'
        + (m.granted ? " checked" : "") + (m.enabled ? "" : " disabled")
        + " />" + esc(m.name) + "（" + esc(m.modelKey) + "）"
        + (m.enabled ? "" : " · 已停用") + "</label>";
    }).join("");
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

function saveVipModels() {
  var keys = Array.from(el("vipModelBox").querySelectorAll("[data-vip-model]"))
    .filter(function (box) {
      var b = /** @type {HTMLInputElement} */ (box);
      return b.checked && !b.disabled;
    })
    .map(function (box) {
      var m = state.vipCatalog[Number(box.getAttribute("data-vip-model"))];
      return m ? m.modelKey : "";
    });
  request("/admin/vip-users/" + state.vipEditId + "/models", {
    method: "PUT", body: { models: keys }
  }).then(function () {
    el("vipModelEditor").hidden = true;
    state.vipEditing = false;
    toast("模型范围已保存");
    loadVipUsers();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

/** @param {string|number} id VIP 用户 id */
function showVipUsage(id) {
  request("/admin/vip-users/" + id + "/usage").then(function (u) {
    var box = el("vipUsageDetail");
    var vip = findVip(id);
    var head = '<div class="admin-toolbar"><strong>调用明细：'
      + esc(vip ? vip.username : "") + '</strong>'
      + '<button class="chip" data-vip-usage-close="1" type="button">收起</button></div>'
      + '<p class="admin-section-desc">累计 ' + u.quotaUsed + " 次，今日 " + u.todayUsed
      + " 次，剩余 " + (u.remaining < 0 ? "不限" : u.remaining + " 次") + "</p>";
    /** @type {VipCallRecord[]} */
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

/** @param {Event} e 点击事件 */
function handleVipClick(e) {
  var t = /** @type {HTMLElement} */ (e.target);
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
    if (!u) return;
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
/** @type {AiState} */
var aiState = { vendors: [], providers: [], models: [], editing: 0, current: 0, remote: [] };

function loadVendors() {
  if (aiState.vendors.length) return Promise.resolve(aiState.vendors);
  return request("/admin/ai-vendors").then(function (list) {
    /** @type {VendorOption[]} */
    var vendors = list;
    aiState.vendors = vendors;
    var select = el("aiVendorSelect");
    select.innerHTML = vendors.map(function (v) {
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

/** @param {string} vendor 厂商标识 @returns {VendorOption|null} */
function vendorOf(vendor) {
  return aiState.vendors.find(function (v) { return v.vendor === vendor; }) || null;
}

function renderAiProviders() {
  request("/admin/ai-providers").then(function (list) {
    /** @type {ProviderItem[]} */
    var providers = list;
    aiState.providers = providers;
    if (!providers.length) {
      el("aiProviderTable").innerHTML =
        '<p class="admin-empty">还没有配置任何厂商。点右上角「+ 新增厂商」，选一个内置厂商填 Key 即可。</p>';
      el("aiModelSection").hidden = true;
      return;
    }
    var html = '<table class="admin-table"><thead><tr>'
      + "<th>配置名称</th><th>厂商</th><th>BaseURL</th><th>密钥</th><th>模型数</th><th>状态</th><th>操作</th>"
      + "</tr></thead><tbody>";
    providers.forEach(function (p) {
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
    if (!aiState.current && providers.length) {
      var first = providers[0];
      if (first) openModels(first.id);
    }
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

/** @param {ProviderItem|null} provider 要编辑的厂商，null 表示新增 */
function openProviderForm(provider) {
  aiState.editing = provider ? provider.id : 0;
  el("aiProviderForm").hidden = false;
  el("aiTestResult").hidden = true;
  if (provider) {
    field("aiVendorSelect").value = provider.vendor;
    field("aiName").value = provider.name;
    field("aiBaseUrl").value = provider.baseUrl;
    input("aiApiKey").value = "";
    input("aiApiKey").placeholder = provider.hasApiKey
      ? "已保存 " + provider.apiKeyHint + "，留空不修改" : "填写 API Key";
    field("aiTimeout").value = String(provider.timeoutSeconds);
    input("aiIsLocal").checked = !!provider.isLocal;
  } else {
    field("aiName").value = "";
    input("aiApiKey").value = "";
    input("aiApiKey").placeholder = "留空表示不修改已存密钥";
    field("aiTimeout").value = "60";
    vendorChanged(true);
  }
  showVendorHint();
}

/** @param {boolean} [force] 是否强制套用厂商默认值 */
function vendorChanged(force) {
  var v = vendorOf(field("aiVendorSelect").value);
  if (!v) return;
  if (force || !field("aiBaseUrl").value.trim()) field("aiBaseUrl").value = v.baseUrl || "";
  input("aiIsLocal").checked = !!v.isLocal;
  // 名称仍是某个厂商的默认名（用户没自定义）时，跟着切换；否则保留用户输入
  var current = field("aiName").value.trim();
  var isAuto = !current || aiState.vendors.some(function (x) { return x.label === current; });
  if (isAuto) field("aiName").value = v.label;
  showVendorHint();
}

function showVendorHint() {
  var v = vendorOf(field("aiVendorSelect").value);
  el("aiVendorHint").textContent = v ? v.hint || "" : "";
  var samples = v && v.sampleModels && v.sampleModels.length
    ? "　常见模型：" + v.sampleModels.join("、") : "";
  el("aiVendorHint").textContent = (v ? v.hint || "" : "") + samples;
}

function saveProvider() {
  /** @type {{vendor: string, name: string, baseUrl: string, timeoutSeconds: number, isLocal: boolean, apiKey?: string}} */
  var payload = {
    vendor: field("aiVendorSelect").value,
    name: field("aiName").value.trim(),
    baseUrl: field("aiBaseUrl").value.trim(),
    timeoutSeconds: Number(field("aiTimeout").value || 60),
    isLocal: input("aiIsLocal").checked
  };
  var key = input("aiApiKey").value;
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
  /** @type {{baseUrl: string, apiKey: string, isLocal: boolean, providerId?: number}} */
  var body = {
    baseUrl: field("aiBaseUrl").value.trim(),
    apiKey: input("aiApiKey").value,
    isLocal: input("aiIsLocal").checked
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

/** @param {Event} e 点击事件 */
function handleProviderClick(e) {
  var t = /** @type {HTMLElement} */ (e.target);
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
    if (!target) return;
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
/** @param {string|number} providerId 厂商 id */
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
  field("aiChatText").value = "";
  loadModels();
}

function loadModels() {
  if (!aiState.current) return;
  request("/admin/ai-models?providerId=" + aiState.current).then(function (list) {
    /** @type {ModelItem[]} */
    var models = list;
    aiState.models = models;
    if (!models.length) {
      el("aiModelTable").innerHTML = '<p class="admin-empty">该厂商还没有模型。'
        + "点「从厂商拉取模型」或「+ 手动添加」。</p>";
      renderChatModelOptions();
      return;
    }
    var html = '<table class="admin-table"><thead><tr>'
      + "<th>模型</th><th>显示名</th><th>上下文（token）</th><th>思考强度</th>"
      + "<th>最大输出（0=不传）</th><th>默认</th><th>状态</th><th>操作</th></tr></thead><tbody>";
    models.forEach(function (m) {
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
  var select = field("aiChatModel");
  if (!select) return;
  var prev = select.value;
  var usable = aiState.models.filter(function (m) { return m.enabled; });
  select.innerHTML = usable.map(function (m) {
    return '<option value="' + esc(m.modelKey) + '">' + esc(m.upstreamModel) + "</option>";
  }).join("");
  if (prev && usable.some(function (m) { return m.modelKey === prev; })) select.value = prev;
  var btn = button("aiChatSend");
  if (btn) btn.disabled = !usable.length;
}

/** @param {string} role 角色 @param {string} text 文本 */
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
  var text = field("aiChatText").value.trim();
  var modelKey = field("aiChatModel").value;
  if (!text || !modelKey) return;
  appendChatBubble("user", text);
  field("aiChatText").value = "";
  el("aiChatMeta").textContent = "调用中…";
  button("aiChatSend").disabled = true;
  request("/admin/ai-test-chat", {
    method: "POST", body: { modelKey: modelKey, messages: [{ role: "user", content: text }] }
  }).then(function (data) {
    appendChatBubble("assistant", data.reply);
    el("aiChatMeta").textContent = "调用成功 · 实际模型 " + data.model + " · 耗时 " + data.latencyMs + " ms";
  }).catch(function (err) {
    appendChatBubble("error", "调用失败：" + err.message);
    el("aiChatMeta").textContent = "调用失败";
  }).then(function () {
    var btn = button("aiChatSend");
    if (btn) btn.disabled = false;
  });
}

/** @param {string} key 模型 key @param {Record<string, unknown>} payload 更新字段 */
function patchModel(key, payload) {
  return request("/admin/ai-models/" + encodeURIComponent(key), { method: "PATCH", body: payload })
    .then(function () { toast("模型参数已保存"); loadModels(); })
    .catch(function (err) { setError("adminPanelError", err.message); });
}

/** @param {Event} e change 事件 */
function handleModelChange(e) {
  var t = /** @type {HTMLInputElement} */ (e.target);
  var ctx = t.getAttribute("data-am-ctx");
  var reason = t.getAttribute("data-am-reason");
  var max = t.getAttribute("data-am-max");
  var def = t.getAttribute("data-am-default");
  if (ctx) patchModel(ctx, { contextWindow: Number(t.value || 131072) });
  else if (reason) patchModel(reason, { reasoning: t.value });
  else if (max) patchModel(max, { maxTokens: Number(t.value || 0) });
  else if (def) patchModel(def, { isDefault: t.checked });
}

/** @param {Event} e 点击事件 */
function handleModelClick(e) {
  var t = /** @type {HTMLElement} */ (e.target);
  var toggle = t.getAttribute("data-am-toggle");
  var del = t.getAttribute("data-am-del");
  if (toggle) {
    var m = aiState.models.find(function (x) { return x.modelKey === toggle; });
    if (!m) return;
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
    /** @type {string[]} */
    var names = list;
    if (!names.length) { box.textContent = "厂商没有返回模型，请手动添加。"; return; }
    /** @type {Record<string, boolean>} */
    var existing = {};
    aiState.models.forEach(function (m) { existing[m.upstreamModel] = true; });
    box.innerHTML = '<div class="admin-remote-head"><strong>可导入模型（'
      + names.length + " 个）</strong>"
      + '<button class="chip" id="aiImportBatch" type="button">导入勾选的模型</button></div>'
      + '<div class="admin-remote-list">' + names.map(function (name, i) {
        var has = existing[name];
        return '<label class="admin-model-item"><input type="checkbox" data-remote="' + i + '"'
          + (has ? " disabled" : "") + " />" + esc(name)
          + (has ? ' <span class="admin-dim">（已存在）</span>' : "") + "</label>";
      }).join("") + "</div>";
    aiState.remote = names;
  }).catch(function (err) {
    box.textContent = "拉取失败：" + err.message;
  });
}

function importRemoteModels() {
  var names = Array.from(el("aiRemoteBox").querySelectorAll("[data-remote]"))
    .filter(function (b) {
      var box = /** @type {HTMLInputElement} */ (b);
      return box.checked && !box.disabled;
    })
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
  /** @type {{providerId: number, upstreamModel: string, displayName: string, contextWindow: number, reasoning: string, maxTokens: number, temperature?: number}} */
  var body = {
    providerId: aiState.current,
    upstreamModel: field("aiModelUpstream").value.trim(),
    displayName: field("aiModelName").value.trim(),
    contextWindow: Number(field("aiModelContext").value || 131072),
    reasoning: field("aiModelReasoning").value,
    maxTokens: Number(field("aiModelMaxTokens").value || 0)
  };
  var temp = field("aiModelTemp").value;
  if (temp !== "") body.temperature = Number(temp);
  request("/admin/ai-models", { method: "POST", body: body }).then(function () {
    el("aiModelForm").hidden = true;
    field("aiModelUpstream").value = "";
    field("aiModelName").value = "";
    toast("模型已添加");
    loadModels();
    renderAiProviders();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

// ------------------------------------------------------------ 功能启停
function loadFeatures() {
  request("/admin/feature-flags").then(function (flags) {
    /** @type {FeatureFlagItem[]} */
    var list = flags;
    state.features = list;
    var html = '<table class="admin-table"><thead><tr><th>功能名称</th><th>启用</th></tr></thead><tbody>';
    list.forEach(function (f) {
      html += "<tr><td>" + esc(f.name) + "</td><td>"
        + '<input type="checkbox" data-feature="' + esc(f.featureKey) + '"'
        + (f.enabled ? " checked" : "") + " /></td></tr>";
    });
    el("adminFeatureTable").innerHTML = html + "</tbody></table>";
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

/** @param {Event} e change 事件 */
function toggleFeature(e) {
  var t = /** @type {HTMLInputElement} */ (e.target);
  var key = t.getAttribute("data-feature");
  if (!key) return;
  request("/admin/feature-flags/" + encodeURIComponent(key), {
    method: "PUT", body: { enabled: t.checked }
  }).then(function () {
    toast("功能开关已更新");
  }).catch(function (err) {
    t.checked = !t.checked;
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

/** @param {string} action 动作（restart / stop / start） */
function controlService(action) {
  /** @type {Record<string, string>} */
  var labels = { restart: "重启", stop: "停止", start: "启动" };
  var label = labels[action] || "";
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

// ---------------------------------------------------------- 数据库连接
/** 按后端类型显示/隐藏远端与 SQLite 字段 */
function setDbFieldVisibility() {
  var backend = field("dbBackend").value;
  var remote = backend !== "sqlite";
  ["dbHostField", "dbPortField", "dbNameField", "dbUserField", "dbPasswordField"].forEach(function (id) {
    var node = document.getElementById(id);
    if (node) node.hidden = !remote;
  });
  el("dbSqliteField").hidden = remote;
  if (backend === "mysql") input("dbPort").placeholder = "3306";
  if (backend === "postgresql") input("dbPort").placeholder = "5432";
}

function loadDbConfig() {
  request("/admin/db-config").then(function (cfg) {
    /** @type {DbConfig} */
    var data = cfg;
    state.dbConfig = data;
    field("dbBackend").value = data.backend || "sqlite";
    field("dbHost").value = data.host || "";
    field("dbPort").value = data.port ? String(data.port) : "";
    field("dbName").value = data.backend === "sqlite" ? "" : (data.name || "");
    field("dbUser").value = data.user || "";
    field("dbPassword").value = "";
    field("dbSqlitePath").value = data.backend === "sqlite" ? (data.name || "") : "";
    el("dbCurrent").textContent = "当前生效：" + (data.databaseUrl || "未知")
      + (data.hasPassword ? "（密码已保存，不回显）" : "");
    el("dbRestartHint").hidden = !data.restartRequired;
    el("dbMsg").hidden = true;
    setDbFieldVisibility();
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

/** 表单 -> 请求体；SQLite 时把文件路径放进 name */
function dbPayload() {
  var backend = field("dbBackend").value;
  return {
    backend: backend,
    host: field("dbHost").value.trim(),
    port: Number(field("dbPort").value || 0),
    name: backend === "sqlite" ? field("dbSqlitePath").value.trim() : field("dbName").value.trim(),
    user: field("dbUser").value.trim(),
    password: field("dbPassword").value
  };
}

function testDb() {
  var msg = el("dbMsg");
  msg.hidden = false;
  msg.textContent = "测试中…";
  request("/admin/db-test", { method: "POST", body: dbPayload() }).then(function (r) {
    var result = /** @type {{ok:boolean,message:string,latencyMs:number}} */ (r);
    msg.textContent = (result.ok ? "✅ " : "❌ ") + result.message + "（" + result.latencyMs + " ms）";
  }).catch(function (err) { msg.textContent = "❌ " + err.message; });
}

function saveDb() {
  var msg = el("dbMsg");
  msg.hidden = false;
  msg.textContent = "保存中…";
  request("/admin/db-config", { method: "PUT", body: dbPayload() }).then(function (r) {
    var result = /** @type {{envPath:string}} */ (r);
    msg.textContent = "✅ 已写入 " + result.envPath + "，重启服务后生效。";
    el("dbRestartHint").hidden = false;
  }).catch(function (err) { msg.textContent = "❌ " + err.message; });
}


// ------------------------------------------------------------------ 备份恢复

/** 备份面板：配置 + 历史一起拉。 */
function loadBackupPanel() {
  loadBackupSettings();
  loadBackupRecords();
}

function loadBackupSettings() {
  request("/admin/backup/settings").then(function (cfg) {
    state.backup = cfg;
    input("backupEnabled").checked = !!cfg.enabled;
    field("backupFrequency").value = cfg.frequency || "daily";
    field("backupTime").value = cfg.timeOfDay || "02:00";
    field("backupWeekday").value = String(cfg.weekday || 1);
    field("backupDay").value = String(cfg.dayOfMonth || 1);
    field("backupRetention").value = String(cfg.retention || 7);
    field("backupTarget").value = cfg.targetType || "local";
    field("backupLocalDir").value = cfg.localDir || "./backups";
    field("backupHost").value = cfg.remoteHost || "";
    field("backupPort").value = cfg.remotePort ? String(cfg.remotePort) : "";
    field("backupUser").value = cfg.remoteUser || "";
    field("backupPassword").value = "";
    field("backupPath").value = cfg.remotePath || "";
    input("backupSecure").checked = !!cfg.remoteSecure;
    input("backupIncludeConfig").checked = !!cfg.includeConfig;
    input("backupIncludeDb").checked = !!cfg.includeDb;
    field("backupDbScope").value = cfg.dbScope || "config";
    updateBackupVisibility();
    var hint = el("backupNextRun");
    if (cfg.enabled && cfg.nextRunAt) {
      hint.textContent = "下次执行：" + String(cfg.nextRunAt).replace("T", " ").slice(0, 16);
    } else if (cfg.enabled) {
      hint.textContent = "自动备份已开启";
    } else {
      hint.textContent = "自动备份未开启";
    }
    var msg = el("backupMsg");
    if (cfg.lastStatus) {
      msg.hidden = false;
      msg.textContent = "上次备份：" + (cfg.lastRunAt || "").replace("T", " ").slice(0, 16)
        + " " + (cfg.lastStatus === "ok" ? "成功" : "失败") + "｜" + (cfg.lastMessage || "");
      msg.className = "admin-live-hint " + (cfg.lastStatus === "ok" ? "is-ok" : "is-bad");
    } else {
      msg.hidden = true;
      msg.className = "admin-live-hint";
    }
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

/** 本地/远端字段随目标类型显示，周/月字段随周期显示。 */
function updateBackupVisibility() {
  var target = field("backupTarget").value;
  var remote = target !== "local";
  Array.from(document.querySelectorAll(".backup-remote")).forEach(function (node) {
    node.classList.toggle("is-hidden", !remote);
  });
  el("backupWeekdayField").classList.toggle("is-hidden", field("backupFrequency").value !== "weekly");
  el("backupDayField").classList.toggle("is-hidden", field("backupFrequency").value !== "monthly");
}

/** 表单 -> 请求体 */
function backupPayload() {
  return {
    enabled: input("backupEnabled").checked,
    frequency: field("backupFrequency").value,
    timeOfDay: field("backupTime").value || "02:00",
    weekday: Number(field("backupWeekday").value || 1),
    dayOfMonth: Number(field("backupDay").value || 1),
    retention: Number(field("backupRetention").value || 7),
    targetType: field("backupTarget").value,
    localDir: field("backupLocalDir").value.trim() || "./backups",
    remoteHost: field("backupHost").value.trim(),
    remotePort: Number(field("backupPort").value || 0),
    remoteUser: field("backupUser").value.trim(),
    remotePassword: field("backupPassword").value,
    remotePath: field("backupPath").value.trim(),
    remoteSecure: input("backupSecure").checked,
    includeConfig: input("backupIncludeConfig").checked,
    includeDb: input("backupIncludeDb").checked,
    dbScope: field("backupDbScope").value
  };
}

/**
 * 在备份面板显示一条操作提示。
 * @param {string} text 提示文本
 * @param {boolean} ok true=成功样式，false=失败样式
 */
function setBackupMsg(text, ok) {
  var msg = el("backupMsg");
  msg.hidden = false;
  msg.textContent = text;
  msg.className = "admin-live-hint " + (ok ? "is-ok" : "is-bad");
}

function testBackup() {
  setBackupMsg("测试中…", true);
  request("/admin/backup/test", { method: "POST", body: backupPayload() }).then(function (r) {
    setBackupMsg((r.ok ? "✅ " : "❌ ") + r.message, !!r.ok);
  }).catch(function (err) { setBackupMsg("❌ " + err.message, false); });
}

function saveBackup() {
  setBackupMsg("保存中…", true);
  request("/admin/backup/settings", { method: "PUT", body: backupPayload() }).then(function () {
    setBackupMsg("✅ 已保存", true);
    loadBackupSettings();
  }).catch(function (err) { setBackupMsg("❌ " + err.message, false); });
}

function runBackup() {
  var btn = button("backupRunBtn");
  btn.disabled = true;
  setBackupMsg("备份中…（数据量大时可能需要几十秒）", true);
  request("/admin/backup/run", { method: "POST" }).then(function (rec) {
    btn.disabled = false;
    setBackupMsg((rec.status === "ok" ? "✅ " : "❌ ") + (rec.message || ""), rec.status === "ok");
    loadBackupRecords();
    loadBackupSettings();
  }).catch(function (err) {
    btn.disabled = false;
    setBackupMsg("❌ " + err.message, false);
  });
}

/**
 * 把字节数格式化成人类可读的大小。
 * @param {number|string|null|undefined} bytes 字节数
 * @returns {string} 形如 "1.2 MB" / "860.0 KB" / "512 B"
 */
function fmtSize(bytes) {
  var n = Number(bytes || 0);
  if (n >= 1048576) return (n / 1048576).toFixed(1) + " MB";
  if (n >= 1024) return (n / 1024).toFixed(1) + " KB";
  return n + " B";
}

function loadBackupRecords() {
  request("/admin/backup/records?limit=20").then(function (data) {
    state.backupRecords = data.records || [];
    var html = '<table class="admin-table"><thead><tr><th>时间</th><th>触发</th><th>状态</th>'
      + '<th>大小</th><th>目标</th><th>文件</th><th>操作</th></tr></thead><tbody>';
    if (!state.backupRecords.length) {
      html += '<tr><td colspan="7">暂无备份记录</td></tr>';
    }
    state.backupRecords.forEach(function (/** @type {any} */ r) {
      var size = fmtSize(r.sizeBytes);
      var canDownload = r.targetType === "local" && r.status === "ok";
      html += "<tr><td>" + esc(String(r.createdAt).replace("T", " ").slice(0, 19)) + "</td>"
        + "<td>" + (r.trigger === "auto" ? "自动" : "手动") + "</td>"
        + "<td>" + (r.status === "ok" ? "成功" : (r.status === "failed" ? "失败" : "进行中")) + "</td>"
        + "<td>" + size + "</td><td>" + esc(r.targetType)
        + '</td><td title="' + esc(r.location) + '">' + esc(r.fileName || "-") + "</td>"
        + "<td>" + (canDownload ? '<button class="chip" data-backup-download="' + r.id + '">下载</button>' : "-")
        + ' <button class="chip" data-backup-restore="' + r.id + '"'
        + (r.status === "ok" ? "" : " disabled") + ">恢复配置</button></td></tr>";
    });
    html += "</tbody></table>";
    el("backupRecords").innerHTML = html;
    Array.from(el("backupRecords").querySelectorAll("[data-backup-download]")).forEach(function (b) {
      b.addEventListener("click", function () {
        downloadBackup(Number(b.getAttribute("data-backup-download")));
      });
    });
    Array.from(el("backupRecords").querySelectorAll("[data-backup-restore]")).forEach(function (b) {
      b.addEventListener("click", function () {
        restoreBackup(Number(b.getAttribute("data-backup-restore")));
      });
    });
  }).catch(function (err) { setError("adminPanelError", err.message); });
}

/**
 * 带令牌取回备份文件（普通 <a> 不会带 Authorization）。
 * @param {number} recordId 备份记录 id
 * @returns {Promise<Blob>} 备份包内容
 */
function fetchBackupBlob(recordId) {
  return fetch(API + "/admin/backup/download/" + recordId, {
    headers: { Authorization: "Bearer " + state.token }
  }).then(function (r) {
    if (!r.ok) throw new Error("下载失败（HTTP " + r.status + "）");
    return r.blob();
  });
}

/** @param {number} recordId 备份记录 id */
function downloadBackup(recordId) {
  var record = (state.backupRecords || []).filter(function (/** @type {any} */ r) { return r.id === recordId; })[0];
  fetchBackupBlob(recordId).then(function (blob) {
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = (record && record.fileName) || ("affin-backup-" + recordId + ".zip");
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 2000);
  }).catch(function (err) { setBackupMsg("❌ " + err.message, false); });
}

/** @param {number} recordId 备份记录 id */
function restoreBackup(recordId) {
  if (!window.confirm("将用该备份包覆盖本机的账号、权限、模型与配置，且需重启服务生效。确定继续？")) return;
  setBackupMsg("读取备份包…", true);
  fetchBackupBlob(recordId).then(function (blob) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () { resolve(String(reader.result)); };
      reader.onerror = reject;
      reader.readAsDataURL(blob);
    });
  }).then(function (dataUrl) {
    var base64 = String(dataUrl).split(",")[1] || "";
    setBackupMsg("恢复中…", true);
    return request("/admin/backup/restore", {
      method: "POST",
      body: { contentBase64: base64, scope: "config", confirm: "RESTORE" }
    });
  }).then(function (r) {
    setBackupMsg("✅ 已恢复配置：" + (r.config || 0) + " 个配置项，重启服务后生效", true);
  }).catch(function (err) { setBackupMsg("❌ " + err.message, false); });
}

/**
 * 触发浏览器下载 JSON 文件。
 * @param {string} name 文件名
 * @param {unknown} data 要序列化的内容
 */
function saveJsonFile(name, data) {
  var blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  var a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name || "affin-config.json";
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(function () { URL.revokeObjectURL(a.href); }, 2000);
}

function exportConfig() {
  var msg = el("cfgMsg");
  msg.hidden = false;
  msg.textContent = "生成中…";
  msg.className = "admin-live-hint";
  request("/admin/config/export", {
    method: "POST",
    body: {
      passphrase: field("cfgExportPass").value,
      includeSecrets: input("cfgIncludeSecrets").checked
    }
  }).then(function (r) {
    saveJsonFile(r.fileName, r.config);
    msg.textContent = "✅ 已导出 " + r.fileName;
    msg.className = "admin-live-hint is-ok";
  }).catch(function (err) {
    msg.textContent = "❌ " + err.message;
    msg.className = "admin-live-hint is-bad";
  });
}

/** 读取导入文件并解析 JSON */
function readConfigFile() {
  var fileInput = input("cfgImportFile");
  var file = fileInput.files && fileInput.files[0];
  if (!file) return Promise.reject(new Error("请先选择配置文件"));
  return file.text().then(function (text) {
    try { return JSON.parse(text); } catch (e) { throw new Error("文件不是合法的 JSON"); }
  });
}

function previewConfig() {
  var msg = el("cfgMsg");
  msg.hidden = false;
  msg.textContent = "解析中…";
  readConfigFile().then(function (cfg) {
    return request("/admin/config/preview", {
      method: "POST",
      body: { config: cfg, passphrase: field("cfgImportPass").value }
    });
  }).then(function (data) {
    msg.textContent = "文件来自 " + (data.exportedAt || "未知时间")
      + (data.encrypted ? "（已加密）" : "（明文）");
    msg.className = "admin-live-hint";
    var html = "<p>将导入 " + data.settingsCount + " 项运行参数；数据库："
      + esc(data.database.urlHint || data.database.backend || "-") + "</p>"
      + '<table class="admin-table"><thead><tr><th>表</th><th>文件内</th><th>当前</th></tr></thead><tbody>';
    data.tables.forEach(function (/** @type {{table: string, incoming: number, existing: number}} */ t) {
      html += "<tr><td>" + esc(t.table) + "</td><td>" + t.incoming + "</td><td>" + t.existing + "</td></tr>";
    });
    html += "</tbody></table>";
    if (data.warnings && data.warnings.length) {
      html += "<p>⚠️ " + data.warnings.map(esc).join("；") + "</p>";
    }
    el("cfgPreview").innerHTML = html;
  }).catch(function (err) {
    msg.textContent = "❌ " + err.message;
    msg.className = "admin-live-hint is-bad";
  });
}

function importConfig() {
  if (!window.confirm("导入会修改本机 .env 与数据库，需要重启服务生效。确定继续？")) return;
  var msg = el("cfgMsg");
  msg.hidden = false;
  msg.textContent = "导入中…";
  readConfigFile().then(function (cfg) {
    return request("/admin/config/import", {
      method: "POST",
      body: {
        config: cfg,
        passphrase: field("cfgImportPass").value,
        mode: field("cfgImportMode").value
      }
    });
  }).then(function (r) {
    var total = Object.keys(r.tables || {}).reduce(function (sum, key) {
      var t = r.tables[key] || {};
      return sum + (t.inserted || 0) + (t.updated || 0);
    }, 0);
    msg.textContent = "✅ 导入完成：写入/覆盖 " + total + " 行，更新 " + r.envKeys
      + " 个环境变量；" + (r.restartRequired ? "重启服务后生效" : "");
    msg.className = "admin-live-hint is-ok";
  }).catch(function (err) {
    msg.textContent = "❌ " + err.message;
    msg.className = "admin-live-hint is-bad";
  });
}

function bind() {
  el("loginForm").addEventListener("submit", function (e) { e.preventDefault(); submitLogin(); });
  el("setupForm").addEventListener("submit", function (e) { e.preventDefault(); submitSetup(); });
  el("setupEnter").addEventListener("click", function () {
    showAdmin();
    switchTab(state.tab);
  });
  el("adminLogout").addEventListener("click", logout);
  Array.from(el("adminView").querySelectorAll("[data-admin-tab]")).forEach(function (b) {
    b.addEventListener("click", function () {
      var tab = b.getAttribute("data-admin-tab");
      if (tab) switchTab(tab);
    });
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
    var t = /** @type {HTMLElement} */ (e.target);
    if (t.getAttribute("data-vip-usage-close")) el("vipUsageDetail").hidden = true;
  });
  // ---- 数据库连接面板
  el("dbBackend").addEventListener("change", setDbFieldVisibility);
  el("dbTestBtn").addEventListener("click", testDb);
  el("dbSaveBtn").addEventListener("click", saveDb);

  // ---- 备份恢复面板
  el("backupFrequency").addEventListener("change", updateBackupVisibility);
  el("backupTarget").addEventListener("change", updateBackupVisibility);
  el("backupTestBtn").addEventListener("click", testBackup);
  el("backupSaveBtn").addEventListener("click", saveBackup);
  el("backupRunBtn").addEventListener("click", runBackup);
  el("cfgExportBtn").addEventListener("click", exportConfig);
  el("cfgPreviewBtn").addEventListener("click", previewConfig);
  el("cfgImportBtn").addEventListener("click", importConfig);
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
    var t = /** @type {HTMLElement} */ (e.target);
    if (t.id === "aiImportBatch") importRemoteModels();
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
  // 先问系统有没有账号：没有则进初始化引导（不依赖 .env 里的随机密码）
  request("/setup/status", { skipAuth: true }).then(function (status) {
    state.setup = status;
    if (!status.initialized) {
      showSetup();
      return;
    }
    if (!state.token) {
      showLogin();
      return;
    }
    // 已有令牌：先静默校验。旧令牌可能来自本机开发实例（同源不同服务端），
    // 校验失败只清理、不提示，避免一进页面就显示"登录已过期"。
    request("/auth/me", { silent: true }).then(function (me) {
      state.user = me;
      showAdmin();
      switchTab(state.tab);
    }).catch(function () { showLogin(); });
  }).catch(function () {
    // 状态接口异常时退回登录页，至少不会卡在空白
    showLogin();
  });
}

// 自启动：app.js 有 init() 自调用，管理页同样必须自己调用，
// 否则 bind() 从不执行 -> 登录表单走浏览器原生提交 -> 页面刷新、输入清空、停在本页。
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initAdmin);
} else {
  initAdmin();
}
