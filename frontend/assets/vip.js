/* ===========================================================================
   VIP AI 助手（普通用户页 8848）。

   这一层只做三件事：VIP 登录、查看剩余次数、把问题发给后端。
   配额、模型范围、调用记账全部在服务端判定 —— 前端隐藏按钮只是体验，
   真正的限制不依赖这里（改前端绕不过去）。

   令牌与管理员令牌分开存放（affin.vipToken），并在服务端按 typ 区分：
   VIP 令牌拿到 8849 上什么也做不了，管理员令牌在这个抽屉里也登不进来。
   =========================================================================== */

const API = "/api/v1";
const TOKEN_KEY = "affin.vipToken";

const state = {
  token: sessionStorage.getItem(TOKEN_KEY) || "",
  user: null,
  usage: null,
  configured: true,
  history: [],   // [{role, content}]，只保留最近若干轮
  busy: false
};

function el(id) {
  return document.getElementById(id);
}

function show(node, visible) {
  if (node) node.hidden = !visible;
}

function setText(id, text) {
  const node = el(id);
  if (node) node.textContent = text;
}

function vreq(path, options) {
  const init = Object.assign({ headers: {} }, options || {});
  init.headers = Object.assign({ Accept: "application/json" }, init.headers || {});
  if (state.token) init.headers.Authorization = "Bearer " + state.token;
  if (init.body && typeof init.body !== "string") {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(init.body);
  }
  return fetch(API + path, init).then(function (r) {
    return r.json().catch(function () { return null; }).then(function (body) {
      if (r.status === 401) {
        clearSession();
        throw new Error("登录已过期，请重新登录");
      }
      if (!body) throw new Error("服务无响应");
      if (body.code !== "OK") throw new Error(body.message || "请求失败");
      return body.data;
    });
  });
}

// ------------------------------------------------------------------ 抽屉
function openDrawer() {
  show(el("aiDrawer"), true);
  show(el("aiMask"), true);
  if (state.token) refreshMe(); else showLogin();
}
function closeDrawer() {
  show(el("aiDrawer"), false);
  show(el("aiMask"), false);
}
function showLogin() {
  show(el("aiLoginForm"), true);
  show(el("aiPanel"), false);
}
function showPanel() {
  show(el("aiLoginForm"), false);
  show(el("aiPanel"), true);
  renderUsage();
  renderMessages();
}

// ------------------------------------------------------------------ 登录
function clearSession() {
  state.token = "";
  state.user = null;
  state.usage = null;
  state.history = [];
  sessionStorage.removeItem(TOKEN_KEY);
  showLogin();
}

function submitLogin() {
  const username = (el("aiUsername").value || "").trim();
  const password = el("aiPassword").value || "";
  if (!username || !password) return;
  setText("aiLoginError", "");
  show(el("aiLoginError"), false);
  fetch(API + "/vip/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ username: username, password: password })
  }).then(function (r) {
    return r.json().catch(function () { return null; }).then(function (body) {
      if (!body) throw new Error("服务无响应");
      if (body.code !== "OK") throw new Error(body.message || "登录失败");
      return body.data;
    });
  }).then(function (data) {
    state.token = data.token;
    sessionStorage.setItem(TOKEN_KEY, data.token);
    el("aiPassword").value = "";
    return refreshMe();
  }).catch(function (err) {
    setText("aiLoginError", err.message);
    show(el("aiLoginError"), true);
  });
}

function refreshMe() {
  return vreq("/vip/auth/me").then(function (me) {
    state.user = me;
    state.usage = me.usage;
    state.configured = me.configured !== false;
    showPanel();
  }).catch(function (err) {
    clearSession();
    setText("aiLoginError", err.message);
    show(el("aiLoginError"), true);
  });
}

// ------------------------------------------------------------------ 渲染
function renderUsage() {
  const u = state.usage || {};
  const left = u.remaining === -1 ? "不限" : (u.remaining || 0) + " 次";
  const todayLeft = u.todayRemaining === -1 ? "不限" :
    (u.todayRemaining === undefined ? "—" : u.todayRemaining + " 次");
  setText("aiUsage", "累计剩余 " + left + " · 今日剩余 " + todayLeft);

  const models = (u.models || []).filter(function (m) { return m.enabled !== false; });
  const select = el("aiModel");
  if (select) {
    const prev = select.value;
    select.innerHTML = models.map(function (m) {
      const label = m.providerName ? m.name + "（" + m.providerName + "）" : m.name;
      return '<option value="' + m.modelKey + '">' + label + "</option>";
    }).join("");
    if (prev && models.some(function (m) { return m.modelKey === prev; })) select.value = prev;
  }
  const canAsk = state.configured && models.length > 0;
  const sendBtn = el("aiSend");
  if (sendBtn) sendBtn.disabled = !canAsk || state.busy;
  setText("aiConfigHint", state.configured ? "" :
    "管理员尚未配置可用的 AI 模型，当前无法提问（不会消耗次数）。");
  show(el("aiConfigHint"), !state.configured);
}

function appendMsg(role, text) {
  const box = el("aiMessages");
  if (!box) return;
  const wrap = document.createElement("div");
  wrap.className = "ai-msg ai-msg--" + role;
  const p = document.createElement("p");
  p.textContent = text;
  wrap.appendChild(p);
  box.appendChild(wrap);
  box.scrollTop = box.scrollHeight;
}

function renderMessages() {
  const box = el("aiMessages");
  if (!box) return;
  box.innerHTML = "";
  if (!state.history.length) {
    const tip = document.createElement("p");
    tip.className = "ai-empty";
    tip.textContent = "可以问：帮我解读这个估值区间、财报里哪些指标在恶化、定投方案怎么比较…";
    box.appendChild(tip);
    return;
  }
  state.history.forEach(function (m) { appendMsg(m.role, m.content); });
}

// -------------------------------------------------------------------- 提问
function ask() {
  const input = el("aiInput");
  const text = (input.value || "").trim();
  if (!text || state.busy) return;
  const model = el("aiModel") ? el("aiModel").value : "";
  state.busy = true;
  renderUsage();
  state.history.push({ role: "user", content: text });
  appendMsg("user", text);
  input.value = "";
  setText("aiError", "");
  show(el("aiError"), false);

  const messages = state.history.slice(-8).map(function (m) {
    return { role: m.role, content: m.content };
  });

  vreq("/vip/ai/chat", { method: "POST", body: { model: model, messages: messages } })
    .then(function (data) {
      state.history.push({ role: "assistant", content: data.reply });
      appendMsg("assistant", data.reply);
      if (state.usage) {
        state.usage.remaining = data.remaining;
        state.usage.quotaUsed = (state.usage.quotaUsed || 0) + 1;
        state.usage.todayUsed = data.todayUsed;
        state.usage.todayRemaining = state.usage.quotaDaily < 0 ? -1 :
          Math.max(0, state.usage.quotaDaily - data.todayUsed);
      }
      renderUsage();
    })
    .catch(function (err) {
      // 失败的提问不留在上下文里，避免下一轮把"没答上来的问题"重复发一遍
      state.history.pop();
      renderMessages();
      setText("aiError", err.message);
      show(el("aiError"), true);
    })
    .then(function () {
      state.busy = false;
      renderUsage();
    });
}

// -------------------------------------------------------------------- 绑定
function bind() {
  const openBtn = el("aiAssistantBtn");
  if (openBtn) openBtn.addEventListener("click", openDrawer);
  const closeBtn = el("aiClose");
  if (closeBtn) closeBtn.addEventListener("click", closeDrawer);
  const mask = el("aiMask");
  if (mask) mask.addEventListener("click", closeDrawer);
  const loginForm = el("aiLoginForm");
  if (loginForm) loginForm.addEventListener("submit", function (e) {
    e.preventDefault();
    submitLogin();
  });
  const logout = el("aiLogout");
  if (logout) logout.addEventListener("click", function () {
    clearSession();
    setText("aiLoginError", "");
  });
  const askForm = el("aiAskForm");
  if (askForm) askForm.addEventListener("submit", function (e) {
    e.preventDefault();
    ask();
  });
  const input = el("aiInput");
  if (input) input.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      ask();
    }
  });
}

export function initVipAssistant() {
  if (!el("aiAssistantBtn")) return;
  bind();
}

// 与 admin.js 同理：本模块必须自己启动，不能只 export 等别人调用。
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initVipAssistant);
} else {
  initVipAssistant();
}
