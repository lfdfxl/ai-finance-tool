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
const CONTEXT_KEY = "affin.aiUseContext";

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

// ------------------------------------------------------------------ 页面上下文
/**
 * 读取当前页面上下文（由 app.js 暴露的 window.__affinContext 生成）。
 *
 * 为什么由页面自己生成：只有页面知道"用户现在看的是哪只标的、什么区间、
 * 哪张表格"。这里不猜、不查接口，只拿页面已经渲染出来的内容。
 */
function pageContext() {
  const provider = window.__affinContext;
  if (typeof provider !== "function") return null;
  try {
    return provider();
  } catch (err) {
    return null;
  }
}

function useContext() {
  const box = el("aiUseContext");
  return box ? box.checked : true;
}

/** 拼出 system 消息；关闭开关或页面没有上下文时返回 null。 */
function buildSystemMessage() {
  if (!useContext()) return null;
  const ctx = pageContext();
  if (!ctx || !ctx.text) return null;
  return {
    role: "system",
    content:
      "你是「AI金融数据工具」页面内的分析助手。用户此刻正在查看下面这些由工具抓取的页面数据，"
      + "请优先基于这些数据回答；数据不足或与问题无关时如实说明，不要编造数值。\n"
      + "数据按时间**从新到旧**排列，涉及「当前/最新」的判断请以最前面的数值为准；"
      + "表格若被截断，不要假设截断部分不存在。\n"
      + "金额与比率按页面口径理解，回答不要给投资建议。\n\n"
      + ctx.text
  };
}

/** 在开关旁显示"本次会附带多少字"，让数据外发范围可见。 */
function refreshContextInfo() {
  const label = el("aiContextSize");
  if (!label) return;
  if (!useContext()) {
    label.textContent = "（已关闭）";
    return;
  }
  const ctx = pageContext();
  label.textContent = ctx && ctx.text ? "（约 " + ctx.text.length + " 字）" : "（当前页面无可用数据）";
}

/** 要求 AI 先读页面数据再回答的提示词（随用户问题一起发）。 */
function userHint() {
  if (!useContext()) return null;
  const ctx = pageContext();
  return ctx && ctx.text ? null : "当前页面还没有可用的数据。";
}

// ------------------------------------------------------------------ 抽屉
function openDrawer() {
  show(el("aiDrawer"), true);
  show(el("aiMask"), true);
  refreshContextInfo();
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
  refreshContextInfo();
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
/** 新建一条"正在生成"的助手消息，返回可增量更新的引用。 */
function beginAssistantMessage() {
  const box = el("aiMessages");
  const empty = box.querySelector(".ai-empty");
  if (empty) box.innerHTML = "";
  const wrap = document.createElement("div");
  wrap.className = "ai-msg ai-msg--assistant";

  const think = document.createElement("details");
  think.className = "ai-think";
  think.hidden = true;
  think.open = true;
  const summary = document.createElement("summary");
  summary.textContent = "思考过程";
  const thinkBody = document.createElement("div");
  thinkBody.className = "ai-think-body";
  think.appendChild(summary);
  think.appendChild(thinkBody);

  const body = document.createElement("p");
  body.className = "ai-stream-body";
  const status = document.createElement("div");
  status.className = "ai-status";
  status.textContent = "正在连接模型…";

  wrap.appendChild(think);
  wrap.appendChild(body);
  wrap.appendChild(status);
  box.appendChild(wrap);
  box.scrollTop = box.scrollHeight;
  return { wrap: wrap, think: think, thinkBody: thinkBody, body: body, status: status,
           text: "", thought: "", error: "" };
}

/** 读取 SSE 流；每个事件交给 onEvent 处理。 */
function streamChat(body, onEvent) {
  return fetch(API + "/vip/ai/chat/stream", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      Authorization: "Bearer " + state.token
    },
    body: JSON.stringify(body)
  }).then(function (resp) {
    if (resp.status === 401) {
      clearSession();
      throw new Error("登录已过期，请重新登录");
    }
    if (!resp.ok || !resp.body) {
      return resp.json().catch(function () { return null; }).then(function (payload) {
        throw new Error((payload && payload.message) || "请求失败（" + resp.status + "）");
      });
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    function pump() {
      return reader.read().then(function (result) {
        if (result.done) return;
        buffer += decoder.decode(result.value, { stream: true });
        let index;
        while ((index = buffer.indexOf("\n\n")) >= 0) {
          const chunk = buffer.slice(0, index).trim();
          buffer = buffer.slice(index + 2);
          if (!chunk.startsWith("data:")) continue;
          let event = null;
          try { event = JSON.parse(chunk.slice(5).trim()); } catch (err) { event = null; }
          if (event) onEvent(event);
        }
        return pump();
      });
    }
    return pump();
  });
}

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

  // 上下文每次提问重新生成：用户可能刚换了标的、切了区间或子视图
  const system = buildSystemMessage();
  const messages = [];
  if (system) messages.push(system);
  const history = state.history.slice(system ? -8 : -10);
  if (!system) {
    const hint = userHint();
    if (hint) {
      setText("aiError", hint);
      show(el("aiError"), true);
    }
  }
  history.forEach(function (m) {
    messages.push({ role: m.role, content: m.content });
  });

  const view = beginAssistantMessage();
  const box = el("aiMessages");

  streamChat({ model: model, messages: messages }, function (event) {
    if (event.type === "start") {
      view.status.textContent = "模型已连接，正在处理…";
    } else if (event.type === "reasoning") {
      view.think.hidden = false;
      view.thought += event.text;
      view.thinkBody.textContent = view.thought;
      view.status.textContent = "思考中…";
    } else if (event.type === "content") {
      view.text += event.text;
      view.body.textContent = view.text;
      view.status.textContent = "生成中…";
    } else if (event.type === "done") {
      // 前端拼的可能被截断（断网/提前关闭），以服务端汇总为准
      if (event.reply && event.reply.length > view.text.length) {
        view.text = event.reply;
        view.body.textContent = view.text;
      }
      if (event.reasoning && !view.thought) {
        view.thought = event.reasoning;
        view.think.hidden = false;
        view.thinkBody.textContent = view.thought;
      }
      if (state.usage) {
        state.usage.remaining = event.remaining;
        state.usage.quotaUsed = (state.usage.quotaUsed || 0) + 1;
        state.usage.todayUsed = event.todayUsed;
        state.usage.todayRemaining = state.usage.quotaDaily < 0 ? -1 :
          Math.max(0, state.usage.quotaDaily - event.todayUsed);
      }
      view.status.textContent = "已完成" + (event.latencyMs ? " · " + (event.latencyMs / 1000).toFixed(1) + "s" : "");
      renderUsage();
    } else if (event.type === "error") {
      view.error = event.message || "调用失败";
      view.status.textContent = "调用失败：" + view.error;
      view.status.classList.add("is-error");
    }
    box.scrollTop = box.scrollHeight;
  }).catch(function (err) {
    view.error = err.message || "调用失败";
    view.status.textContent = "调用失败：" + view.error;
    view.status.classList.add("is-error");
  }).then(function () {
    state.busy = false;
    view.status.classList.toggle("is-error", Boolean(view.error));
    if (view.text) {
      state.history.push({ role: "assistant", content: view.text });
    } else {
      // 没有正文（纯失败）：把这轮提问从上下文里撤掉，避免下一轮重复发
      state.history.pop();
      renderMessages();
      if (view.error) {
        setText("aiError", view.error);
        show(el("aiError"), true);
      }
    }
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
  // 恢复"附带页面数据"开关（默认开），并随页面切换刷新估算字数
  const box = el("aiUseContext");
  if (box) {
    box.checked = localStorage.getItem(CONTEXT_KEY) !== "0";
    box.addEventListener("change", function () {
      localStorage.setItem(CONTEXT_KEY, box.checked ? "1" : "0");
      refreshContextInfo();
    });
  }
  refreshContextInfo();
}

// 与 admin.js 同理：本模块必须自己启动，不能只 export 等别人调用。
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initVipAssistant);
} else {
  initVipAssistant();
}
