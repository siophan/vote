/* 龄花里运营后台 — vanilla SPA over /api/v1/admin (username/password login, bearer token). */
(() => {
  "use strict";

  const API = "/api/v1";
  const TOKEN_KEY = "lhl_admin_session";
  const PAGE_SIZE = 20;
  const REJECT_REASONS = ["视频链接打不开", "非本人作品", "内容与赛事不符", "重复投稿", "画面或声音不清晰"];
  const $ = (sel, root = document) => root.querySelector(sel);
  const main = $("#main");
  /** Loaders await the network; the page may have been replaced by then. */
  const live = (el) => !!el && el.isConnected;

  // ---------- utils ----------

  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtTime = (iso) => (iso ? new Date(iso).toLocaleString("zh-CN", { hour12: false }) : "");
  const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "");
  /** `datetime-local` value (Beijing wall-clock) -> ISO string with an explicit +08:00 offset. */
  const beijingIso = (v) => `${v.length === 16 ? v + ":00" : v}+08:00`;
  /** ISO instant -> `datetime-local` value in Beijing time (minute precision). */
  const beijingLocal = (iso) => new Date(new Date(iso).getTime() + 8 * 3600e3).toISOString().slice(0, 16);
  const addressText = (a) => (a ? `${a.name} ${a.phone}　${a.province}${a.city}${a.district}${a.detail}` : "");

  function storage(fn) {
    try { return fn(window.localStorage); } catch { return null; }
  }
  storage((s) => s.removeItem("lhl_admin_token")); // the old shared-token login
  let token = storage((s) => s.getItem(TOKEN_KEY)) || "";
  let me = null;

  let toastTimer;
  function toast(msg, isErr = false) {
    const el = $("#toast");
    el.textContent = msg;
    el.className = "toast" + (isErr ? " err" : "");
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, isErr ? 4000 : 2200);
  }

  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      toast("已复制");
    } catch {
      window.prompt("复制下面的内容：", text);
    }
  }

  class ApiError extends Error {}

  async function api(path, { method = "GET", body, params } = {}) {
    const url = new URL(API + path, location.origin);
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") url.searchParams.set(k, v);
    });
    const multipart = body instanceof FormData;
    const headers = multipart ? {} : { "Content-Type": "application/json" };
    if (token) headers.Authorization = `Bearer ${token}`;
    const res = await fetch(url, { method, headers, body: multipart ? body : JSON.stringify(body) });
    const data = await res.json().catch(() => null);
    if (res.status === 401 && !path.startsWith("/admin/auth/")) {
      const msg = (data && data.detail) || "登录已失效，请重新登录";
      logout(msg);
      throw new ApiError(msg);
    }
    if (!res.ok) throw new ApiError((data && data.detail) || `请求失败（${res.status}）`);
    return data;
  }

  /** Run an async action with the button disabled; show the error inline (or as a toast). */
  async function busy(btn, errEl, fn) {
    if (btn) btn.disabled = true;
    if (errEl) errEl.hidden = true;
    try {
      return await fn();
    } catch (e) {
      if (errEl) { errEl.textContent = e.message; errEl.hidden = false; } else toast(e.message, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  /** Like busy(), for a form: a 400 `请求参数有误：<field>` is shown next to that field, anything else at the top. */
  async function submitForm(btn, form, fn) {
    const err = form.querySelector(".error");
    form.querySelectorAll(".field-err").forEach((x) => x.remove());
    if (err) err.hidden = true;
    if (btn) btn.disabled = true;
    try {
      return await fn();
    } catch (e) {
      const m = /^请求参数有误：(.+)$/.exec(e.message);
      const el = m && [...form.elements].find((x) => (x.dataset?.path || x.name) === m[1]);
      if (el) {
        const note = document.createElement("small");
        note.className = "field-err";
        note.textContent = "这一项的值不合法，请检查";
        (el.closest("label") || el.parentElement).append(note);
        el.focus();
      } else if (err) { err.textContent = e.message; err.hidden = false; } else toast(e.message, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function pager(page, total, onGo) {
    const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
    const el = document.createElement("div");
    el.className = "pager";
    el.innerHTML = `<button class="btn small" data-go="-1" ${page <= 1 ? "disabled" : ""}>上一页</button>
      <span>第 ${page} / ${pages} 页 · 共 ${total} 条</span>
      <button class="btn small" data-go="1" ${page >= pages ? "disabled" : ""}>下一页</button>`;
    el.addEventListener("click", (e) => {
      const b = e.target.closest("[data-go]");
      if (b) onGo(page + Number(b.dataset.go));
    });
    return el;
  }

  function seg(options, current, onPick) {
    const el = document.createElement("div");
    el.className = "seg";
    el.innerHTML = options.map(([v, label]) => `<button type="button" data-v="${esc(v)}" class="${v === current ? "on" : ""}">${esc(label)}</button>`).join("");
    el.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (b) onPick(b.dataset.v);
    });
    return el;
  }

  // ---------- auth & routing ----------

  function showLogin(msg) {
    $("#shell").hidden = true;
    $("#login").hidden = false;
    const err = $("#login-error");
    err.textContent = msg || "";
    err.hidden = !msg;
    const user = $("#login-username");
    (user.value ? $("#login-password") : user).focus();
  }

  function setSession(newToken) {
    token = newToken;
    storage((s) => s.setItem(TOKEN_KEY, token));
  }

  function logout(msg) {
    token = "";
    me = null;
    storage((s) => s.removeItem(TOKEN_KEY));
    $("#dialog").open && $("#dialog").close();
    showLogin(msg);
  }

  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.target;
    const btn = e.submitter;
    btn.disabled = true;
    try {
      const res = await api("/admin/auth/login", { method: "POST", body: { username: form.username.value.trim(), password: form.password.value } });
      setSession(res.token);
      form.password.value = "";
      enter(res.account);
    } catch (err) {
      form.password.value = "";
      showLogin(err instanceof ApiError ? err.message : "无法连接后端");
    } finally {
      btn.disabled = false;
    }
  });
  $("#logout").addEventListener("click", () => logout());
  $("#change-password").addEventListener("click", changeOwnPassword);

  const ops = operationViews({main,api,esc,busy,toast,beijingLocal,beijingIso, canEditProducts:()=>me?.tabs.includes('products')});
  const TABS = { overview: renderOverview, submissions: renderSubmissions, orders: renderOrders, products: renderProducts, services: renderServices, support: renderSupport, events: ops.programme, content: ()=>homeEditor({main,api,busy,toast}), help: ()=>contentEditor({main,api,busy,toast},['faq','user','privacy']), audit: ops.audit, rankings: ops.rankings, selections: ops.selections, users: renderUsers, risk: renderRisk, rules: renderRules, accounts: renderAccounts };

  const nav = $("#nav");
  const navToggle = $("#nav-toggle");
  function setMobileNav(open) {
    nav.classList.toggle("mobile-open", open);
    navToggle.setAttribute("aria-expanded", String(open));
  }
  navToggle.onclick = () => setMobileNav(!nav.classList.contains("mobile-open"));
  nav.addEventListener("click", e => {
    if (e.target.closest("a") && navToggle.offsetWidth) {
      setMobileNav(false);
      navToggle.focus();
    }
  });
  nav.addEventListener("keydown", e => {
    if (e.key === "Escape" && navToggle.offsetWidth) {
      setMobileNav(false);
      navToggle.focus();
    }
  });

  function route() {
    const requested = location.hash.slice(1);
    const tab = me.tabs.includes(requested) && Object.hasOwn(TABS,requested) ? requested : me.tabs[0];
    nav.querySelectorAll("a[data-tab]").forEach(link => {
      link.hidden = !me.tabs.includes(link.dataset.tab);
      if (link.dataset.tab === tab) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
    nav.querySelectorAll(".nav-group").forEach(group => {
      group.hidden = !group.querySelector("a:not([hidden])");
      const current = !!group.querySelector('[aria-current="page"]');
      group.classList.toggle("current", current);
      group.open = current;
      const badge = group.querySelector(".group-count");
      if (badge) badge.hidden = !group.querySelector(`a:not([hidden]) [data-count="${badge.dataset.count}"]`);
    });
    setMobileNav(false);
    const dlg = $("#dialog");
    if (dlg.open) dlg.close();
    main.innerHTML = "";
    busy(null,null,()=>TABS[tab]());
    refreshCounts();
  }

  async function refreshCounts() {
    if(!me?.tabs.includes('overview')) return;
    const account = me;
    try {
      const s = await api("/admin/stats");
      if (me !== account) return null;
      document.querySelectorAll("[data-count]").forEach((el) => {
        const n = s[el.dataset.count];
        el.textContent = n ? String(n) : "";
      });
      return s;
    } catch { return null; }
  }

  function setMe(account) {
    me = account;
    $("#me-name").textContent = `${account.display_name}（${account.username}）`;
  }

  function enter(account) {
    setMe(account);
    nav.querySelectorAll("[data-count]").forEach(el => { el.textContent = ""; });
    $("#login").hidden = true;
    $("#shell").hidden = false;
    route();
  }

  window.addEventListener("hashchange", () => { if (token) route(); });

  // ---------- overview ----------

  async function renderOverview() {
    main.innerHTML = `<div class="page-head"><div><h1>工作台</h1><p class="hint">“今日”按北京时间 0 点起算</p></div>
      <button class="btn small" id="reload">刷新</button></div><div class="stats" id="stats"></div>`;
    const box = $("#stats");
    const load = async () => {
      const s = await refreshCounts();
      if (!s) return;
      box.innerHTML = [
        ["pending_submissions", "待审核投稿", "submissions", s.pending_submissions > 0],
        ["pending_shipments", "待发货订单", "orders", s.pending_shipments > 0],
        ["users_today", "今日新用户", "users", false],
        ["flowers_today", "今日发放小红花", "", false],
        ["likes_today", "今日点赞", "", false],
        ["risk_pending", "待复核", "risk", s.risk_pending > 0],
        ...(s.refund_abnormal > 0 ? [["refund_abnormal", "退款异常", "orders", true, "refunding"]] : []),
      ].map(([k, label, tab, alert, status]) => `<button class="stat ${alert ? "alert" : ""} ${k === "refund_abnormal" ? "danger" : ""}" data-tab="${tab}" ${status ? `data-status="${status}"` : ""}><b>${s[k]}</b><span>${label}</span></button>`).join("");
    };
    box.addEventListener("click", (e) => {
      const b = e.target.closest("[data-tab]");
      if (!b || !b.dataset.tab) return;
      if (b.dataset.status) { orderState.status = b.dataset.status; orderState.page = 1; }
      location.hash = b.dataset.tab;
    });
    $("#reload").addEventListener("click", load);
    load();
  }

  // ---------- submissions ----------

  const subState = { status: "pending", q: "", page: 1 };

  function renderSubmissions() {
    main.innerHTML = `<div class="page-head"><div><h1>投稿审核</h1>
      <p class="hint">通过前必须填「视频 token」，作品页用它直接播放视频。</p></div></div>
      <div class="toolbar" id="sub-bar"></div><div class="list" id="sub-list"></div><div id="sub-pager"></div>`;
    const bar = $("#sub-bar");
    bar.append(seg([["pending", "待审核"], ["approved", "已通过"], ["rejected", "已驳回"], ["all", "全部"]], subState.status, (v) => {
      subState.status = v; subState.page = 1; renderSubmissions();
    }));
    const form = document.createElement("form");
    form.className = "toolbar";
    form.style.margin = "0";
    form.innerHTML = `<input type="search" name="q" placeholder="搜索标题或作者昵称" value="${esc(subState.q)}"><button class="btn small">搜索</button>`;
    form.addEventListener("submit", (e) => { e.preventDefault(); subState.q = form.q.value.trim(); subState.page = 1; loadSubmissions(); });
    bar.append(form);
    loadSubmissions();
  }

  async function loadSubmissions() {
    const list = $("#sub-list");
    const pagerEl = $("#sub-pager");
    if (!list) return;
    list.innerHTML = `<p class="empty">加载中…</p>`;
    const data = await busy(null, null, () => api("/admin/submissions", {
      params: { status: subState.status, q: subState.q, page: subState.page, page_size: PAGE_SIZE },
    }));
    if (!live(list)) return;
    if (!data) { list.innerHTML = `<p class="empty">加载失败</p>`; return; }
    if (!data.items.length && subState.page > 1) { subState.page -= 1; loadSubmissions(); return; }
    list.innerHTML = data.items.length ? "" : `<p class="empty">${subState.status === "pending" ? "没有待审核的投稿 🎉" : "没有记录"}</p>`;
    data.items.forEach((s) => list.append(submissionCard(s)));
    pagerEl.replaceChildren(data.total > PAGE_SIZE ? pager(subState.page, data.total, (p) => { subState.page = p; loadSubmissions(); }) : "");
  }

  const STATUS_TEXT = { pending: "待审核", approved: "已通过", rejected: "已驳回" };

  function feedSummary(s) {
    const parts = [];
    if (s.feed_token) parts.push(`视频 token：<b>${esc(s.feed_token)}</b>`);
    return parts.length ? parts.join("<br>") : "尚未填写视频号信息";
  }

  function feedFields(s) {
    return `<label>作品独立封面<input name="cover_url" maxlength="500" value="${esc(s.cover_url || "")}" placeholder="图片链接或素材文件名"></label><label>视频 token <span class="hint">（必填，作品页内播放）</span>
        <input name="feed_token" value="${esc(s.feed_token || "")}" placeholder="手机打开该视频 →「在小程序中引用该视频」复制，带不带 token/ 前缀都行"></label>
`;
  }

  /** Client-side mirror of the server rule, so operators get told before the round trip. */
  function readFeed(form) {
    const v = (n) => form.elements[n].value.trim();
    const body = { feed_token: v("feed_token"), cover_url: v("cover_url") };
    return { body, ok: !!body.feed_token, missing: "feed_token" };
  }

  function submissionCard(s) {
    const card = document.createElement("article");
    card.className = "card";
    const link = safeUrl(s.video_url);
    card.innerHTML = `<div class="card-head"><div>
        <h2>#${s.id} ${esc(s.title)}</h2>
        <div class="meta"><span>赛事：${esc(s.event_title)}</span><span>作者：${esc(s.author.nickname)}（ID ${s.author.id}${s.author.city ? " · " + esc(s.author.city) : ""}）</span>
          <span>投稿于 ${fmtTime(s.created_at)}</span>${s.status === "approved" ? `<span>有效点赞 ${s.like_count}</span>` : ""}</div>
      </div><span class="badge ${s.status}">${STATUS_TEXT[s.status] || s.status}</span></div>
      ${s.description ? `<p class="desc">${esc(s.description)}</p>` : ""}
      <div class="link-row">${link ? `<a href="${esc(link)}" target="_blank" rel="noopener noreferrer">${esc(s.video_url)}</a>` : `<span>${esc(s.video_url)}</span>`}
        <button class="btn small" type="button" data-copy>复制链接</button></div>
      ${s.status === "approved" ? `<div class="actions" style="margin-top:8px"><button class="btn small" type="button" data-likes>查看点赞明细</button></div>` : ""}
      ${s.status === "rejected" ? `<p class="feed-info">驳回原因：<b>${esc(s.reject_reason || "")}</b></p>` : ""}
      ${s.status !== "pending" ? `<p class="feed-info">${feedSummary(s)}</p>` : ""}
      <div class="review-slot"></div>`;
    card.querySelector("[data-copy]").addEventListener("click", () => copy(s.video_url));
    card.querySelector("[data-likes]")?.addEventListener("click", () => showLikes(s, loadSubmissions));
    const slot = card.querySelector(".review-slot");

    if (s.status === "pending") {
      slot.append(reviewForm(s));
    } else {
      const acts = document.createElement("div");
      acts.className = "actions";
      acts.style.marginTop = "10px";
      if (s.status === "approved") {
        acts.innerHTML = `<button class="btn small" data-act="edit">修改视频号信息</button><button class="btn small danger" data-act="reject">撤回为驳回</button>`;
      } else {
        acts.innerHTML = `<button class="btn small" data-act="reopen">重新审核</button>`;
      }
      acts.addEventListener("click", (e) => {
        const act = e.target.closest("[data-act]")?.dataset.act;
        if (!act) return;
        acts.remove();
        slot.append(act === "edit" ? feedEditForm(s) : reviewForm(s, act === "reject" ? "reject" : null));
      });
      slot.append(acts);
    }
    return card;
  }

  function reviewForm(s, only) {
    const form = document.createElement("form");
    form.className = "review";
    form.innerHTML = `${only === "reject" ? "" : `${feedFields(s)}
      <div class="actions"><button class="btn primary" data-do="approve">通过</button></div>`}
      <div class="actions"><input class="grow" name="reason" placeholder="驳回原因（必填，作者可见）" maxlength="200">
        <button class="btn danger" data-do="reject">驳回</button></div>
      <div class="chips">${REJECT_REASONS.map((r) => `<button type="button" class="chip">${esc(r)}</button>`).join("")}</div>
      <p class="error" hidden></p>`;
    const err = form.querySelector(".error");
    if (form.elements.cover_url) imagePicker(form.elements.cover_url, "submissions", api);
    form.querySelector(".chips").addEventListener("click", (e) => {
      if (e.target.classList.contains("chip")) form.reason.value = e.target.textContent;
    });
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = e.submitter;
      const action = btn?.dataset.do;
      if (!action) return;
      let body;
      if (action === "approve") {
        const feed = readFeed(form);
        if (!feed.ok) { err.textContent = "请填写视频 token"; err.hidden = false; form.elements[feed.missing].focus(); return; }
        body = { action, ...feed.body };
      } else {
        const reason = form.reason.value.trim();
        if (!reason) { err.textContent = "请填写驳回原因"; err.hidden = false; form.reason.focus(); return; }
        if (s.status === "approved" && !confirm("撤回后作品从榜单下架。确定驳回？")) return;
        body = { action, reason };
      }
      const res = await busy(btn, err, () => api(`/admin/submissions/${s.id}/review`, { method: "POST", body }));
      if (res) {
        toast(action === "approve" ? `#${s.id} 已通过` : `#${s.id} 已驳回`);
        loadSubmissions();
        refreshCounts();
      }
    });
    return form;
  }

  function feedEditForm(s) {
    const form = document.createElement("form");
    form.className = "review";
    form.innerHTML = `${feedFields(s)}<div class="actions"><button class="btn primary">保存</button><button class="btn ghost" type="button" data-cancel>取消</button></div><p class="error" hidden></p>`;
    const err = form.querySelector(".error");
    imagePicker(form.elements.cover_url, "submissions", api);
    form.querySelector("[data-cancel]").addEventListener("click", () => loadSubmissions());
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const feed = readFeed(form);
      if (!feed.ok) { err.textContent = "请填写视频 token"; err.hidden = false; form.elements[feed.missing].focus(); return; }
      const res = await busy(e.submitter, err, () => api(`/admin/submissions/${s.id}`, { method: "PATCH", body: feed.body }));
      if (res) { toast("已保存"); loadSubmissions(); }
    });
    return form;
  }

  // ---------- orders ----------

  const orderState = { status: "pending_shipment", page: 1 };

  function renderOrders() {
    main.innerHTML = `<div class="page-head"><h1>订单发货</h1></div><div class="toolbar" id="ord-bar"></div><div class="list" id="ord-list"></div><div id="ord-pager"></div>`;
    $("#ord-bar").append(seg([["pending_payment", "待付款"], ["pending_shipment", "待发货"], ["shipped", "已发货"], ["completed", "已完成"], ["closed", "已关闭"], ["refunding", "退款中"], ["refunded", "已退款"], ["cancelled", "已取消"], ["all", "全部"]], orderState.status, (v) => {
      orderState.status = v; orderState.page = 1; renderOrders();
    }));
    loadOrders();
  }

  async function loadOrders() {
    const list = $("#ord-list");
    const pagerEl = $("#ord-pager");
    if (!list) return;
    list.innerHTML = `<p class="empty">加载中…</p>`;
    await loadExpressCompanies().catch(() => {}); // courier names on the cards
    const data = await busy(null, null, () => api("/admin/orders", { params: { status: orderState.status, page: orderState.page, page_size: PAGE_SIZE } }));
    if (!live(list)) return;
    if (!data) { list.innerHTML = `<p class="empty">加载失败</p>`; return; }
    if (!data.items.length && orderState.page > 1) { orderState.page -= 1; loadOrders(); return; }
    list.innerHTML = data.items.length ? "" : `<p class="empty">${orderState.status === "pending_shipment" ? "没有待发货的订单" : "没有记录"}</p>`;
    data.items.forEach((o) => list.append(orderCard(o)));
    pagerEl.replaceChildren(data.total > PAGE_SIZE ? pager(orderState.page, data.total, (p) => { orderState.page = p; loadOrders(); }) : "");
  }

  const yuan = (fen) => `¥${(fen / 100).toFixed(2)}`;
  /** Yuan text input -> integer fen (rounded so 19.9 * 100 float error cannot leak through); NaN when not a number. */
  const toFen = (v) => (/^\s*\d+(\.\d{0,2})?\s*$/.test(v) ? Math.round(parseFloat(v) * 100) : NaN);
  const PAY_KIND = { pay: "支付", refund: "退款" };
  const PAY_STATUS = { pending: "处理中", processing: "微信处理中", success: "成功", failed: "失败", abnormal: "异常", closed: "已关闭" };
  const REFUNDABLE = ["pending_shipment", "shipped", "completed"];
  const REFUND_FAILED = "退款失败：请稍后重试或线下退款";
  const LOGISTICS_TEXT = { 1: "快递", 2: "同城配送", 3: "虚拟商品", 4: "用户自提" };
  let expressCompanies = null; // [{code, name}], loaded once
  const loadExpressCompanies = async () => (expressCompanies ||= await api("/admin/express-companies"));
  const companyName = (code) => (expressCompanies || []).find((c) => c.code === code)?.name || code;

  /** 发货信息上报 (cash orders): shipping method, and whether WeChat has it. */
  function shippingInfo(o) {
    if (!o.logistics_type) return "";
    const how = o.logistics_type === 1 ? `快递 ${esc(companyName(o.express_company))}` : LOGISTICS_TEXT[o.logistics_type] || "";
    const st = o.shipping_reported ? `<span class="pay-st success">已上报微信</span>`
      : o.shipping_report_needed ? `<span class="pay-st abnormal">未上报微信${o.shipping_report_error ? `：${esc(o.shipping_report_error)}` : ""}</span>` : "";
    return `<p class="feed-info">发货方式：${how} ${st}</p>`;
  }

  /** The order's newest refund row (payments come ordered by id). */
  function latestRefund(o) {
    const refunds = (o.payments || []).filter((p) => p.kind === "refund");
    return refunds.length ? refunds[refunds.length - 1] : null;
  }

  function cashOrderInfo(o) {
    const pays = (o.payments || []).map((p) => `<div class="pay-row"><span>${PAY_KIND[p.kind] || esc(p.kind)} ${yuan(p.amount)}</span>
      <span class="pay-st ${esc(p.status)}">${PAY_STATUS[p.status] || esc(p.status)}</span><span>${esc(p.out_no)}${p.wx_id ? ` · 微信 ${esc(p.wx_id)}` : ""}</span>
      <span>${fmtTime(p.created_at)}</span>${p.wechat_after_offline ? `<span class="pay-st abnormal">微信也已退款，可能重复退款</span>` : ""}</div>`).join("");
    return `<p class="feed-info">实付 <b>${yuan(o.pay_amount)}</b> · 抵扣 <b>${o.deduct_flowers}</b> 朵 · 商户单号 ${esc(o.out_trade_no || "—")}${o.transaction_id ? ` · 微信单号 ${esc(o.transaction_id)}` : ""}
      ${o.paid_at ? ` · 支付于 ${fmtTime(o.paid_at)}` : o.expire_at ? ` · 超时 ${fmtTime(o.expire_at)}` : ""}</p>${pays ? `<div class="pay-list">${pays}</div>` : ""}`;
  }

  function orderCard(o) {
    const cash = o.cash_total > 0;
    const card = document.createElement("article");
    card.className = "card";
    const addr = addressText(o.address);
    card.innerHTML = `<div class="card-head"><div>
        <h2>#${o.id} ${esc(o.product.name)} × ${o.quantity}</h2>
        <div class="meta"><span>${cash ? `现金价 ${yuan(o.cash_total)}` : `${o.total_price} 朵`}</span><span>用户：${esc(o.user_nickname)}（ID ${o.user_id}）</span><span>下单于 ${fmtTime(o.created_at)}</span>
          ${o.tracking_no ? `<span>快递单号：${esc(o.tracking_no)}</span>` : ""}</div>
      </div><span class="badge ${o.status}">${esc(o.status_text)}</span></div>
      ${addr ? `<div class="link-row"><span style="flex:1">${esc(addr)}</span><button class="btn small" type="button" data-copy>复制地址</button></div>` : `<p class="feed-info">公益项目，无需发货</p>`}${cash ? cashOrderInfo(o) + shippingInfo(o) : ""}`;
    card.querySelector("[data-copy]")?.addEventListener("click", () => copy(addr));
    if (cash) {
      const acts = document.createElement("div");
      acts.className = "actions";
      acts.style.marginTop = "10px";
      if (REFUNDABLE.includes(o.status)) {
        acts.innerHTML = `<button class="btn small danger" type="button" data-act="refund">全额退款</button>`;
      } else {
        // The server decides (failed / abnormal / stuck); offline only when WeChat cannot still pay out.
        acts.innerHTML = (o.refund_retryable ? `<button class="btn small" type="button" data-act="retry">重试退款</button>` : "")
          + (o.refund_offline_allowed ? `<button class="btn small danger" type="button" data-act="offline">标记已线下退款</button>` : "");
      }
      if (o.shipping_report_needed) acts.insertAdjacentHTML("afterbegin", `<button class="btn small" type="button" data-act="report">重新上报发货</button>`);
      acts.addEventListener("click", async (e) => {
        const btn = e.target.closest("[data-act]");
        if (!btn) return;
        const act = btn.dataset.act;
        const done = (msg, isErr = false) => { toast(msg, isErr); loadOrders(); refreshCounts(); };
        // 200 with the refund failed / abnormal (offline allowed) means WeChat refused it.
        const refunded = (res, msg) => (res.refund_offline_allowed ? done(REFUND_FAILED, true) : done(msg));
        if (act === "refund") {
          if (!confirm(`确定对订单 #${o.id} 全额退款 ${yuan(o.pay_amount)}？抵扣的 ${o.deduct_flowers} 朵小红花会退回用户。`)) return;
          const res = await busy(btn, null, () => api(`/admin/orders/${o.id}/refund`, { method: "POST" }));
          if (res) refunded(res, `#${o.id} 已发起退款`);
        } else if (act === "retry") {
          if (!confirm(`确定重试订单 #${o.id} 的退款？`)) return;
          const res = await busy(btn, null, () => api(`/admin/orders/${o.id}/refund/retry`, { method: "POST" }));
          if (res) refunded(res, `#${o.id} 已重试退款`);
        } else if (act === "report") {
          const res = await busy(btn, null, () => api(`/admin/orders/${o.id}/report-shipping`, { method: "POST" }));
          if (res) done(res.shipping_reported ? `#${o.id} 已上报微信` : `上报失败：${res.shipping_report_error || "请稍后重试"}`, !res.shipping_reported);
        } else if (act === "offline") {
          offlineRefundDialog(o, () => done(`#${o.id} 已标记为线下退款`));
        }
      });
      if (acts.children.length) card.append(acts);
    }
    if (o.status === "pending_shipment") {
      const form = document.createElement("form");
      form.className = "review";
      const goods = o.product.kind === "goods";
      if (!cash) {
        form.innerHTML = `<div class="actions"><input class="grow" name="tracking_no" placeholder="快递单号（选填，用户可见）" maxlength="64">
          <button class="btn primary">确认发货</button></div><p class="error" hidden></p>`;
      } else if (goods) {
        // Reported to WeChat (发货信息管理): 快递 needs the courier and the tracking number.
        form.innerHTML = `<div class="actions"><select name="logistics_type" style="width:auto">
            <option value="1">快递</option><option value="2">同城配送</option><option value="4">用户自提</option></select>
          <select name="express_company" style="width:auto"><option value="">选择快递公司</option></select>
          <input class="grow" name="tracking_no" placeholder="快递单号（必填，用户可见）" maxlength="64">
          <button class="btn primary">确认发货</button></div><p class="hint" style="margin:4px 0 0">发货后自动上报微信发货信息，用户付的钱在上报后才会结算</p><p class="error" hidden></p>`;
        loadExpressCompanies().then((list) => {
          form.express_company.insertAdjacentHTML("beforeend", list.map((c) => `<option value="${esc(c.code)}">${esc(c.name)}</option>`).join(""));
        }).catch(() => {});
        const sync = () => {
          const express = form.logistics_type.value === "1";
          form.express_company.hidden = !express;
          form.tracking_no.placeholder = express ? "快递单号（必填，用户可见）" : "单号（选填，用户可见）";
        };
        form.logistics_type.addEventListener("change", sync);
      } else {
        form.innerHTML = `<div class="actions"><span class="grow hint">公益项目无需寄送，确认后按虚拟商品上报微信</span>
          <button class="btn primary">确认完成</button></div><p class="error" hidden></p>`;
      }
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const body = { tracking_no: form.tracking_no?.value.trim() || null };
        if (cash && goods) {
          body.logistics_type = Number(form.logistics_type.value);
          if (body.logistics_type === 1) body.express_company = form.express_company.value || null;
        }
        const res = await busy(e.submitter, form.querySelector(".error"), () => api(`/admin/orders/${o.id}/ship`, { method: "POST", body }));
        if (!res) return;
        if (res.shipping_report_needed) toast(`#${o.id} 已发货，但上报微信失败：${res.shipping_report_error || "请稍后重新上报"}`, true);
        else toast(res.shipping_reported ? `#${o.id} 已发货并上报微信` : `#${o.id} 已发货`);
        loadOrders(); refreshCounts();
      });
      card.append(form);
    }
    return card;
  }

  function offlineRefundDialog(o, onDone) {
    const dlg = $("#dialog");
    const refund = latestRefund(o);
    dlg.innerHTML = `<form method="dialog">
      <h2>标记已线下退款 · #${o.id}</h2>
      <p class="hint" style="margin:0">标记前请先在微信支付商户平台按退款单号 ${esc(refund ? refund.out_no : "—")} 查询，确认这笔退款没有成功（建议先点「重试退款」，微信按同一单号处理，不会重复退）。</p>
      <p class="hint" style="margin:0">仅在已通过其他渠道把 ${yuan(o.pay_amount)} 退给用户后使用。标记后订单变为「已退款」，无法撤销。</p>
      <label>备注（必填，说明如何退的）<input name="note" maxlength="200" required></label>
      <p class="error" hidden></p>
      <div class="foot"><button class="btn ghost" value="cancel" formnovalidate>取消</button><button class="btn danger" value="save">确认标记</button></div>
    </form>`;
    const form = dlg.querySelector("form");
    form.addEventListener("submit", async (e) => {
      if (e.submitter?.value !== "save") return;
      e.preventDefault();
      const note = form.note.value.trim();
      if (!note) { const er = form.querySelector(".error"); er.textContent = "请填写备注"; er.hidden = false; return; }
      const res = await busy(e.submitter, form.querySelector(".error"), () => api(`/admin/orders/${o.id}/refund/mark-offline`, { method: "POST", body: { note } }));
      if (res) { dlg.close(); onDone(); }
    });
    dlg.showModal();
  }

  // ---------- products ----------

  const prodState = { q: "", mode: "", page: 1 };
  const PRODUCT_CATEGORIES = {
    flower: ["好物兑换", "暖心日用", "食养好物", "公益专区"],
    cash: ["精选好物", "日用百货", "药膳养生", "适老用品", "节气礼盒"],
  };
  let productRequest = 0;
  const KIND_TEXT = { goods: "实物", charity: "公益" };

  function prodType(p) {
    return p.cash_price > 0 ? "现金" : p.kind === "charity" ? "公益" : "花兑";
  }

  const SERVICE_KINDS = { kit: "料包", course: "课程", recipe: "署名菜谱", trip: "旅游线路", live: "直播" };

  async function renderSupport() {
    main.innerHTML = '<div class="page-head"><h1>客服与社群</h1><a class="btn" href="#help">管理常见问答</a></div><form id="support-config" class="panel"></form>';
    const f = $("#support-config");
    const fields = [["email","客服邮箱"],["wechat","客服微信号"],["contact_qr","客服二维码"],["group_qr","社群二维码"],
      ["group_name","群名称"],["group_size","群人数"],["hours","服务时段"],["response","回复时效说明"],["phone","客服电话"]];
    try {
      const cfg = await api("/admin/support");
      if (!live(f)) return;
      f.innerHTML = fields.map(([k,label]) => `<label>${label}<input name="${k}" value="${esc(cfg[k])}" ${k === "group_size" ? 'type="number" min="0"' : ''}></label>`).join("") +
        `<label><input name="online" type="checkbox" ${cfg.online ? "checked" : ""}> 客服在线</label><p class="error" hidden></p><button class="btn primary">保存</button>`;
      const email = f.elements.email;
      email.inputMode = "email";
      email.maxLength = 160;
      email.placeholder = "留空沿用当前邮箱";
      const note = document.createElement("small");
      note.id = "support-email-note";
      email.after(note);
      email.setAttribute("aria-describedby", note.id);
      function checkEmail() {
        const value = email.value.trim();
        const invalid = value && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(value);
        const message = invalid ? "请输入完整邮箱，例如 kefu@example.com，或留空沿用当前邮箱。" : "";
        email.setCustomValidity(message);
        email.setAttribute("aria-invalid", String(Boolean(invalid)));
        note.className = invalid ? "field-err" : "hint";
        note.textContent = message || "只更新二维码时，邮箱可留空。";
        return !invalid;
      }
      checkEmail();
      email.oninput = checkEmail;
      for (const key of ["contact_qr","group_qr"]) imagePicker(f.elements[key], "support", api);
      f.onsubmit = e => {
        e.preventDefault();
        if (!checkEmail()) { email.reportValidity(); return; }
        const data = Object.fromEntries(fields.map(([k]) => [k,f.elements[k].value.trim()]));
        data.group_size = data.group_size === "" ? null : Number(data.group_size);
        data.online = f.elements.online.checked;
        submitForm(e.submitter, f, async () => {
          const saved = await api("/admin/support", { method: "PUT", body: data });
          if (email.value.trim() === data.email) email.value = saved.email;
          toast("已保存客服信息");
        });
      };
    } catch (err) { if (live(f)) f.textContent = err.message; }
  }

  async function renderServices() {
    main.innerHTML = '<div class="page-head"><h1>线上服务</h1><button class="btn primary" id="service-new" disabled>新增服务</button></div><label>服务类型<select id="service-filter"><option value="">全部</option></select></label><div id="services-list"></div>';
    const list = $("#services-list");
    try {
      const [rows,links] = await Promise.all([api('/admin/services'),api('/admin/service-options')]);
      if (!live(list)) return;
      $("#service-new").disabled=false;
      $("#service-new").onclick=()=>editService(null,links);
      list.innerHTML = '<table><thead><tr><th>类型</th><th>名称</th><th>展示</th><th>操作</th></tr></thead><tbody>' +
        rows.map((r,i) => `<tr data-kind="${esc(r.kind)}"><td>${esc(SERVICE_KINDS[r.kind])}</td><td>${esc(r.title)}</td><td>${r.active ? "已发布" : "已下架"}${r.kind==="live" && !r.content.room_appid?" · 未配置直播间":""}</td><td><button class="btn small" data-edit="${i}">编辑</button> ${["course","trip","live"].includes(r.kind) ? '<button class="btn small" data-book="'+i+'">报名记录</button>' : ''}</td></tr>`).join("") + '</tbody></table>';
      const category=$("#service-filter");
      for(const [id,n] of Object.entries(SERVICE_KINDS)) category.add(new Option(n,id));
      category.onchange=()=>list.querySelectorAll("tr[data-kind]").forEach(tr=>tr.hidden=Boolean(category.value && tr.dataset.kind!==category.value));
      list.onclick = async e => {
        if (e.target.dataset.edit !== undefined) return editService(rows[Number(e.target.dataset.edit)],links);
        if (e.target.dataset.book === undefined) return;
        const item = rows[Number(e.target.dataset.book)];
        try {
          const bookings = await api("/admin/services/" + item.id + "/bookings");
          if (!live(list)) return;
          const dlg = $("#dialog");
          dlg.innerHTML = `<form method="dialog"><h2>${esc(item.title)} · 报名记录</h2>${bookings.map(b => '<p>' + esc(b.nickname) + '（ID ' + b.user_id + '） · ' + b.party_size + ' 人 · ' + esc(fmtTime(b.created_at)) + '</p>').join("") || '<p>暂无报名记录</p>'}<button class="btn">关闭</button></form>`;
          dlg.showModal();
        } catch (err) { toast(err.message,true); }
      };
    } catch (err) { if (live(list)) list.textContent = err.message; }
  }

  function editService(item,links) {
    const dlg = $("#dialog"), c = item?.content || {};
    const fields = [
      ["image","服务封面"],["summary","简介或菜谱署名说明"],["badge","卡片标签"],
      ["body","课程内容、行程或菜谱步骤"],["tags","线路标签（用 / 分隔）","trip"],
      ["capacity","团期人数上限（留空不限）","trip"],["home_order","首页直播卡排序（可选）","live"],["price_cents","线路单价（分）","trip"],["offer","线路优惠说明","trip"],
      ["topic","直播主题","live"],["viewers","平台提供的观看人数","live"],
      ["room_appid","直播小程序 AppID","live"],["room_path","直播间页面路径","live"],
      ["starts_at","开始时间（含时区，如 2026-12-12T14:00:00+08:00）"],
      ["ends_at","结束时间（含时区）"]
    ];
    dlg.innerHTML = `<form><h2>${item ? "编辑" : "新增"}线上服务</h2>
      <label>类型<select name="kind" ${item ? "disabled" : ""}>${Object.entries(SERVICE_KINDS).map(([k,v])=>'<option value="'+k+'" '+(item?.kind === k ? "selected" : "")+'>'+v+'</option>').join("")}</select></label>
      <label>名称<input name="title" required maxlength="100" value="${esc(item?.title)}"></label>
      ${fields.map(([k,label,kind]) => `<label ${kind ? 'data-kind="'+kind+'"' : ""}>${label}${k === "body" ? '<textarea name="body">'+esc(c.body)+'</textarea>' : '<input name="'+k+'" value="'+esc(k === "tags" ? (c.tags || []).join(" / ") : c[k])+'">'}</label>`).join("")}
      <label data-kind="kit">关联商城规格<select name="product_id"><option value="">请选择</option>${links.products.map(p=>`<option value="${p.id}" ${item?.product_id===p.id?"selected":""}>${esc(p.name)}</option>`).join("")}</select></label>
      <label data-kind="recipe">菜谱原作<select name="submission_id"><option value="">独立菜谱</option>${links.works.map(w=>`<option value="${w.id}" ${item?.submission_id===w.id?"selected":""}>${esc(w.title)} · ${esc(w.nickname)}</option>`).join("")}</select></label>
      <label>状态<select name="state"></select></label>
      <label>排序<input name="sort_order" type="number" required value="${item?.sort_order || 0}"></label>
      <label><input type="checkbox" name="active" ${!item || item.active ? "checked" : ""}> 发布</label>
      <p class="error" hidden></p><div class="foot"><button type="button" class="btn">取消</button><button class="btn primary">保存</button></div></form>`;
    const f = dlg.querySelector("form");
    function sync() {
      f.querySelectorAll("[data-kind]").forEach(el => el.hidden = el.dataset.kind !== f.kind.value);
      const states = f.kind.value === "live" ? [["upcoming","预告"],["live","直播中"],["ended","已结束"]] : [["open","开放"],["ended","已结束"]];
      f.state.replaceChildren(...states.map(([k,v]) => new Option(v,k,false,k === c.state)));
    }
    imagePicker(f.elements.image, "services", api);
    sync(); f.kind.onchange = sync;
    f.querySelector('.foot [type="button"]').onclick = () => dlg.close();
    f.onsubmit = async e => {
      e.preventDefault();
      const content = { state: f.state.value };
      for (const [k,,kind] of fields) {
        if (kind && kind !== f.kind.value) continue;
        const val = f.elements[k].value.trim();
        if (val) content[k] = k === "tags" ? val.split("/").map(s => s.trim()).filter(Boolean) : val;
      }
      const payload = { kind: f.kind.value, title: f.elements.title.value.trim(), content, sort_order: Number(f.sort_order.value),
        active: f.active.checked, product_id: f.kind.value === "kit" ? Number(f.product_id.value) || null : null,
        submission_id: f.kind.value === "recipe" ? Number(f.submission_id.value) || null : null };
      await busy(e.submitter, f.querySelector(".error"), async () => {
        await api("/admin/services" + (item ? "/" + item.id : ""), { method: item ? "PUT" : "POST", body: payload });
        dlg.close(); renderServices();
      });
    };
    dlg.showModal();
  }

  function prodPrice(p) {
    return p.cash_price > 0 ? `${yuan(p.cash_price)} · 最多抵 ${yuan(p.max_deduct_cash)}` : `${p.price} 朵`;
  }

  function renderProducts() {
    main.innerHTML = `<div class="page-head"><div><h1>商品管理</h1><p class="hint">现金商品用现金标价，小红花只能抵扣一部分；花兑商品纯用小红花兑换。</p></div>
      <button class="btn primary small" id="prod-new" type="button">新建商品</button></div>
      <form class="toolbar" id="rate-bar">抵扣汇率：每 1 元 <input name="rate" type="number" min="1" max="10000" step="1" style="width:100px" required> 朵
        <button class="btn small">保存</button></form>
      <form class="toolbar" id="prod-bar"><input type="search" name="q" placeholder="搜索商品名称" value="${esc(prodState.q)}">
        <select name="mode" aria-label="计价方式"><option value="">全部商品</option><option value="flower">积分兑换</option><option value="cash">现金商品</option></select><button class="btn small">筛选</button></form>
      <div class="table-wrap"><table><thead><tr><th>ID</th><th>图片</th><th>名称</th><th>分类</th><th>类型</th><th>价格</th><th class="num">库存</th><th>上架</th><th>精选</th><th></th></tr></thead>
      <tbody id="prod-body"></tbody></table></div><div id="prod-pager"></div>`;
    $("#prod-new").addEventListener("click", () => editProduct(null));
    const bar = $("#prod-bar");
    bar.mode.value = prodState.mode;
    bar.mode.addEventListener("change", () => bar.requestSubmit());
    bar.addEventListener("submit", (e) => { e.preventDefault(); Object.assign(prodState, { q: bar.q.value.trim(), mode: bar.mode.value, page: 1 }); loadProducts(); });
    const rateForm = $("#rate-bar");
    rateForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const rate = Number(rateForm.rate.value);
      if (!Number.isInteger(rate) || rate < 1 || rate > 10000) { toast("汇率需在 1–10000 之间", true); return; }
      const res = await busy(e.submitter, null, () => api("/admin/settings", { method: "PUT", body: { flower_rate: rate } }));
      if (res) { rateForm.rate.value = res.flower_rate; toast("汇率已保存"); }
    });
    busy(null, null, () => api("/admin/settings")).then((s) => { if (s && live(rateForm)) rateForm.rate.value = s.flower_rate; });
    loadProducts();
  }

  async function loadProducts() {
    const body = $("#prod-body");
    const pagerEl = $("#prod-pager");
    if (!body) return;
    const request = ++productRequest;
    const data = await busy(null, null, () => api("/admin/products", { params: { ...prodState, page_size: PAGE_SIZE } }));
    if (!data || !live(body) || request !== productRequest) return;
    if (!data.items.length && prodState.page > 1) { prodState.page -= 1; loadProducts(); return; }
    body.innerHTML = data.items.length ? "" : `<tr><td colspan="10" class="empty">没有商品</td></tr>`;
    data.items.forEach((p) => {
      const tr = document.createElement("tr");
      const img = safeUrl(p.image_url);
      tr.innerHTML = `<td>${p.id}</td><td>${img ? `<img class="thumb" src="${esc(img)}" alt="" loading="lazy">` : `<span class="thumb"></span>`}</td>
        <td><b>${esc(p.name)}</b>${p.subtitle ? `<div class="meta">${esc(p.subtitle)}</div>` : ""}</td><td>${esc(p.category)}</td>
        <td>${prodType(p)}</td><td>${prodPrice(p)}</td><td class="num">${p.stock}</td>
        <td><label class="check"><input type="checkbox" data-f="active" ${p.active ? "checked" : ""}></label></td>
        <td><label class="check"><input type="checkbox" data-f="featured" ${p.featured ? "checked" : ""}></label></td>
        <td><button class="btn small" data-edit>编辑</button></td>`;
      tr.querySelectorAll("[data-f]").forEach((box) => box.addEventListener("change", async () => {
        const f = box.dataset.f;
        box.disabled = true;
        try {
          await api(`/admin/products/${p.id}`, { method: "PATCH", body: { [f]: box.checked } });
          p[f] = box.checked;
          toast("已保存");
        } catch (err) {
          box.checked = p[f];
          toast(err.message, true);
        } finally { box.disabled = false; }
      }));
      tr.querySelector("[data-edit]").addEventListener("click", () => editProduct(p));
      body.append(tr);
    });
    pagerEl.replaceChildren(data.total > PAGE_SIZE ? pager(prodState.page, data.total, (pg) => { prodState.page = pg; loadProducts(); }) : "");
  }

  function editProduct(p) {
    const dlg = $("#dialog");
    const isNew = !p;
    const mode0 = p ? (p.cash_price > 0 ? "cash" : "flower") : (prodState.mode || "flower");
    const fenText = (n) => (n / 100).toFixed(2);
    dlg.innerHTML = `<form method="dialog">
      <h2>${isNew ? "新建商品" : `编辑商品 · ${esc(p.name)}`}</h2>
      <label>名称<input name="name" maxlength="100" required value="${esc(p?.name)}"></label>
      <label>副标题<input name="subtitle" maxlength="200" value="${esc(p?.subtitle)}"></label>
      <div><span class="hint">计价方式</span><div class="actions">
        <label class="check"><input type="radio" name="mode" value="flower" ${mode0 === "flower" ? "checked" : ""}> 小红花</label>
        <label class="check"><input type="radio" name="mode" value="cash" ${mode0 === "cash" ? "checked" : ""}> 现金</label></div></div>
      <div class="grid2"><label>商品分类<select name="category"></select></label>
        <label>奖励说明<input name="reward_desc" maxlength="200" value="${esc(p?.reward_desc)}"></label></div>
      <label>商品主图<input name="photo" type="file" accept="image/jpeg,image/png,image/webp">
        <small class="hint">支持 JPG、PNG、WebP，最大 8 MB</small></label>
      <img class="product-preview" alt="主图预览" hidden>
      <details><summary>使用图片网址或文件名</summary><label>图片地址<input name="image" maxlength="500" value="${esc(p?.image)}"></label></details>
      <div class="grid2" data-mode="flower">
        <label>价格（朵）<input name="price" type="number" min="1" step="1" value="${p && p.price > 0 ? p.price : ""}"></label>
        <label>类型<select name="kind">${Object.entries(KIND_TEXT).map(([k, t]) => `<option value="${k}" ${p?.kind === k ? "selected" : ""}>${t}</option>`).join("")}</select></label></div>
      <div class="grid2" data-mode="cash">
        <label>现金价（元）<input name="cash_price" inputmode="decimal" placeholder="如 39.90" value="${p && p.cash_price > 0 ? fenText(p.cash_price) : ""}"></label>
        <label>最多抵扣（元）<input name="max_deduct_cash" inputmode="decimal" placeholder="如 15.00，须小于现金价" value="${p && p.cash_price > 0 ? fenText(p.max_deduct_cash) : ""}"></label></div>
      <label>参考价 / 划线价（元，可选）<input name="list_price" inputmode="decimal" value="${p?.list_price ? fenText(p.list_price) : ""}"></label>
      <div class="grid2"><label>库存<input name="stock" type="number" min="0" step="1" required value="${p ? p.stock : 999}"></label>
        <label>排序（小的在前）<input name="sort_order" type="number" step="1" required value="${p ? p.sort_order : 0}"></label></div>
      <div class="actions"><label class="check"><input type="checkbox" name="active" ${!p || p.active ? "checked" : ""}> 上架</label>
        <label class="check"><input type="checkbox" name="featured" ${p?.featured ? "checked" : ""}> 精选</label>
        <label class="check"><input type="checkbox" name="storefront" ${p?.storefront ? "checked" : ""}> 龄花优选商城展示（现金商品标为源头直供）</label></div>
      <p class="error" hidden></p>
      <div class="foot"><button class="btn ghost" value="cancel" formnovalidate>取消</button><button class="btn primary" value="save">保存</button></div>
    </form>`;
    const form = dlg.querySelector("form");
    const preview = form.querySelector(".product-preview");
    let objectURL;
    function updatePreview() {
      if (objectURL) URL.revokeObjectURL(objectURL);
      const file = form.photo.files[0];
      objectURL = file ? URL.createObjectURL(file) : "";
      const value = form.image.value.trim();
      const src = objectURL || (p && value === p.image ? safeUrl(p.image_url) : safeUrl(value));
      preview.hidden = !src;
      if (src) preview.src = src;
      else preview.removeAttribute("src");
    }
    form.photo.addEventListener("change", () => {
      if (form.photo.files[0]?.size > 8 * 1024 * 1024) {
        form.photo.value = "";
        toast("主图不能超过 8 MB", true);
      }
      updatePreview();
    });
    form.image.addEventListener("input", () => { form.photo.value = ""; updatePreview(); });
    dlg.addEventListener("close", () => { if (objectURL) URL.revokeObjectURL(objectURL); }, { once: true });
    updatePreview();
    const remembered = p ? { [mode0]: p.category } : {};
    let previousMode;
    const sync = () => {
      const mode = form.mode.value;
      if (previousMode) remembered[previousMode] = form.category.value;
      const category = remembered[mode] ?? PRODUCT_CATEGORIES[mode][0];
      const options = [...new Set([...PRODUCT_CATEGORIES[mode], category])];
      form.category.replaceChildren(...options.map(c => new Option(c || "未分类", c, false, c === category)));
      previousMode = mode;
      form.querySelectorAll("[data-mode]").forEach((el) => { el.hidden = el.dataset.mode !== mode; });
    };
    form.querySelectorAll("[name=mode]").forEach((r) => r.addEventListener("change", sync));
    sync();
    form.addEventListener("submit", async (e) => {
      if (e.submitter?.value !== "save") return;
      e.preventDefault();
      const err = form.querySelector(".error");
      const fail = (m) => { err.textContent = m; err.hidden = false; };
      const body = {
        name: form.name.value.trim(), subtitle: form.subtitle.value.trim(), category: form.category.value.trim(),
        reward_desc: form.reward_desc.value.trim(), image: form.image.value.trim(),
        stock: Number(form.stock.value), sort_order: Number(form.sort_order.value),
        active: form.active.checked, featured: form.featured.checked, storefront: form.storefront.checked,
      };
      if (!body.name) return fail("请填写名称");
      if (!Number.isInteger(body.stock) || body.stock < 0) return fail("库存需为不小于 0 的整数");
      if (!Number.isInteger(body.sort_order)) return fail("排序需为整数");
      if (form.mode.value === "cash") {
        const cash = toFen(form.cash_price.value);
        const cap = form.max_deduct_cash.value.trim() === "" ? 0 : toFen(form.max_deduct_cash.value);
        if (!(cash > 0)) return fail("请填写大于 0 的现金价（元，最多两位小数）");
        if (Number.isNaN(cap)) return fail("最多抵扣需为金额（元，最多两位小数）");
        if (cap >= cash) return fail("抵扣上限必须小于现金价");
        if (body.storefront && cap > Math.floor(cash / 5)) return fail("龄花优选的抵扣上限不能超过售价的 20%");
        const original = form.list_price.value.trim() ? toFen(form.list_price.value) : 0;
        if (!Number.isFinite(original) || (original !== 0 && original <= cash)) return fail("划线价须高于现金售价");
        Object.assign(body, { kind: "goods", price: 0, cash_price: cash, max_deduct_cash: cap, list_price: original });
      } else {
        const price = Number(form.price.value);
        if (!Number.isInteger(price) || price < 1) return fail("请填写大于 0 的整数价格（朵）");
        Object.assign(body, { kind: form.kind.value, price, cash_price: 0, max_deduct_cash: 0, list_price: form.list_price.value.trim() ? toFen(form.list_price.value) : 0 });
      }
      const file = form.photo.files[0];
      const res = await busy(e.submitter, err, async () => {
        if (file) {
          const upload = new FormData();
          upload.append("file", file);
          body.image = (await api("/admin/products/image", { method: "POST", body: upload })).image;
          if (!dlg.open || !live(form)) return;
        }
        return isNew ? api("/admin/products", { method: "POST", body })
          : api(`/admin/products/${p.id}`, { method: "PATCH", body });
      });
      if (res) { dlg.close(); toast("已保存"); loadProducts(); }
    });
    dlg.showModal();
  }

  // ---------- users ----------

  const userState = { q: "", page: 1, selected: null, ledgerPage: 1 };

  function renderUsers() {
    main.innerHTML = `<div class="page-head"><div><h1>用户与小红花</h1><p class="hint">点一行查看账本、调整小红花。调整会记入用户账本（“运营调整”），备注用户可见。</p></div></div>
      <form class="toolbar" id="u-bar"><input type="search" name="q" placeholder="昵称或用户 ID" value="${esc(userState.q)}"><button class="btn small">搜索</button></form>
      <div class="split"><div><div class="table-wrap"><table><thead><tr><th>ID</th><th>用户</th><th>城市</th><th class="num">余额</th><th class="num">成长值</th><th class="num">报名/投稿</th><th>注册</th></tr></thead>
        <tbody id="u-body"></tbody></table></div><div id="u-pager"></div></div>
        <div id="u-panel" class="panel"></div></div>`;
    const bar = $("#u-bar");
    bar.addEventListener("submit", (e) => { e.preventDefault(); userState.q = bar.q.value.trim(); userState.page = 1; loadUsers(); });
    loadUsers();
    if (userState.selected) loadUserPanel(userState.selected);
  }

  async function loadUsers() {
    const body = $("#u-body");
    const pagerEl = $("#u-pager");
    if (!body) return;
    const data = await busy(null, null, () => api("/admin/users", { params: { q: userState.q, page: userState.page, page_size: PAGE_SIZE } }));
    if (!data || !live(body)) return;
    body.innerHTML = data.items.length ? "" : `<tr><td colspan="7" class="empty">没有匹配的用户</td></tr>`;
    data.items.forEach((u) => {
      const tr = document.createElement("tr");
      tr.className = "clickable" + (u.id === userState.selected ? " selected" : "");
      const avatar = safeUrl(u.avatar_url);
      tr.innerHTML = `<td>${u.id}</td><td>${avatar ? `<img class="avatar" src="${esc(avatar)}" alt=""> ` : ""}${esc(u.nickname)}${u.frozen ? ` <span class="badge disabled">已冻结</span>` : ""}${u.flower_debt ? ` <span class="badge locked">欠 ${u.flower_debt}</span>` : ""}</td>
        <td>${esc([u.city, u.district].filter(Boolean).join(" ") || "—")}</td><td class="num">${u.flower_balance}</td><td class="num">${u.growth_value}</td>
        <td class="num">${u.enrolled_count} / ${u.submission_count}</td><td>${fmtTime(u.created_at).split(" ")[0]}</td>`;
      tr.addEventListener("click", () => {
        userState.selected = u.id;
        userState.ledgerPage = 1;
        body.querySelectorAll("tr").forEach((r) => r.classList.toggle("selected", r === tr));
        loadUserPanel(u.id, u, true);
      });
      body.append(tr);
    });
    pagerEl.replaceChildren(data.total > PAGE_SIZE ? pager(userState.page, data.total, (p) => { userState.page = p; loadUsers(); }) : "");
  }

  async function loadUserPanel(uid, user, reveal = false) {
    const panel = $("#u-panel");
    if (!panel) return;
    if (!user) {
      const found = await api("/admin/users", { params: { q: String(uid), page_size: 100 } }).catch(() => null);
      user = found && found.items.find((u) => u.id === uid);
      if (!live(panel)) return;
      if (!user) { panel.innerHTML = ""; return; }
    }
    const result=await busy(null,null,()=>Promise.all([api(`/admin/users/${uid}/ledger`, { params:{page:userState.ledgerPage,page_size:PAGE_SIZE}}),api(`/admin/users/${uid}/progress`)]));
    if(!result || !live(panel) || userState.selected!==uid)return;
    const [ledger,progress]=result;
    panel.innerHTML = `<article class="card">
      <h2>${esc(user.nickname)} <span class="hint">ID ${user.id}</span> <button class="btn small" id="edit-member">编辑资料</button></h2>
      <div class="meta"><span>openid：${esc(user.openid)}</span><span>${esc(user.level_name)}</span><span>${esc([user.city, user.district, user.community].filter(Boolean).join(" "))}</span></div>
      <p style="margin:12px 0 0">当前余额 <b style="font-size:22px;color:var(--olive-dark)">${ledger.balance}</b> 朵
        <span class="badge ${ledger.debt ? "locked" : "active"}" style="margin-left:8px">欠款 ${ledger.debt} 朵</span>
        <span class="badge ${user.frozen ? "disabled" : "active"}">${user.frozen ? "已冻结" : "正常"}</span></p>
      ${user.frozen && user.frozen_reason ? `<p class="hint" style="margin:4px 0 0">冻结原因：${esc(user.frozen_reason)}</p>` : ""}
      <p>今日打卡 ${progress.today.checked_in?"已完成":"待完成"} · 投稿奖励 ${progress.today.uploads_rewarded}/${progress.today.upload_limit} · 点赞所得 ${progress.today.liker_flowers}/${progress.today.liker_cap} 朵</p><p>邀请伙伴 ${progress.invites.rewarded} 人已奖励，${progress.invites.pending} 人待达标</p>
      <form class="adjust" id="adjust">
        <label>增减数量<input name="delta" type="number" step="1" required placeholder="如 50 或 -20"></label>
        <label>备注（必填，用户可见）<input name="note" maxlength="200" required placeholder="如：线下活动补发"></label>
        <button class="btn primary">确认</button>
      </form><p class="error" id="adjust-err" hidden></p>
      <div id="u-risk"></div>
      <h2 style="margin-top:16px">小红花账本</h2>
      <div id="ledger">${ledger.items.map((l) => `<div class="ledger-row"><div>${esc(l.reason_text)}${l.note ? `<div class="hint" style="margin:0">${esc(l.note)}</div>` : ""}
        <div class="hint" style="margin:0">${fmtTime(l.created_at)}${l.rule_version_id?' · 规则版本 '+l.rule_version_id:''}${l.ref_type?' · '+esc(l.ref_type)+' '+esc(l.ref_id):''}</div></div>
        <div style="text-align:right"><span class="${l.delta > 0 ? "plus" : "minus"}">${l.delta > 0 ? "+" : ""}${l.delta}</span><div class="hint" style="margin:0">余 ${l.balance_after}</div></div></div>`).join("") || `<p class="empty">暂无记录</p>`}</div>
      <div id="ledger-pager"></div>
      <h2 style="margin-top:16px">邀请记录（TA 邀请的人）</h2><div id="u-inv"></div></article>`;
    const refresh = (u) => { loadUserPanel(uid, u || user); loadUsers(); };
    $("#edit-member").onclick=()=>ops.edit("会员资料",[
      ops.word("nickname","昵称"), ops.word("city","城市"),ops.word("district","区县"),ops.word("community","社区")
    ],user,async body=>{const updated=await api(`/admin/users/${uid}/profile`,{method:"PATCH",body});refresh(updated);});
    $("#u-risk").append(userRiskControls(user, ledger.debt, refresh));
    loadInvitations(uid, $("#u-inv"));
    if (ledger.total > PAGE_SIZE) {
      $("#ledger-pager").append(pager(userState.ledgerPage, ledger.total, (p) => { userState.ledgerPage = p; loadUserPanel(uid, user); }));
    }
    // single-column layout: the panel sits below the table, bring it into view
    if (reveal && window.matchMedia("(max-width: 1100px)").matches) panel.scrollIntoView({ behavior: "smooth", block: "start" });
    const form = $("#adjust");
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const delta = Number(form.delta.value);
      const note = form.note.value.trim();
      const err = $("#adjust-err");
      if (!Number.isInteger(delta) || delta === 0) { err.textContent = "请输入非 0 的整数"; err.hidden = false; return; }
      if (!note) { err.textContent = "请填写备注"; err.hidden = false; return; }
      if (!confirm(`确定给「${user.nickname}」${delta > 0 ? "增加" : "扣除"} ${Math.abs(delta)} 朵小红花？`)) return;
      const res = await busy(e.submitter, err, () => api(`/admin/users/${uid}/flowers`, { method: "POST", body: { delta, note } }));
      if (res) {
        toast(`已调整，当前余额 ${res.flower_balance} 朵`);
        userState.ledgerPage = 1;
        loadUserPanel(uid, res);
        loadUsers();
      }
    });
  }

  // ---------- user risk controls: freeze, waive debt, void likes ----------

  function userRiskControls(user, debt, refresh) {
    const box = document.createElement("div");
    box.className = "risk-controls";
    box.innerHTML = `<h2 style="margin-top:16px">风控</h2>
      <form class="adjust" data-form="freeze"><label>${user.frozen ? "解冻原因（选填）" : "冻结原因（必填）"}
        <input name="reason" maxlength="200" ${user.frozen ? "" : "required"} placeholder="${user.frozen ? "如：申诉通过" : "如：刷赞"}"></label>
        <button class="btn ${user.frozen ? "" : "danger"}">${user.frozen ? "解冻账号" : "冻结账号"}</button></form>
      <p class="hint" style="margin:0">冻结后不发任何奖励，不能点赞和投稿，作品不进榜也不能被点赞。</p>
      ${debt > 0 ? `<form class="adjust" data-form="waive"><label>豁免欠款 ${debt} 朵的说明（必填）<input name="note" maxlength="100" required placeholder="如：申诉通过"></label>
        <button class="btn">豁免欠款</button></form>` : ""}
      <form class="review" data-form="void">
        <div class="hint" style="margin:0">作废 TA 的点赞（追回作者和分享奖励，点赞者自己的奖励保留）。时间段用北京时间，留空表示不限。</div>
        <div class="row"><label>从<input name="since" type="datetime-local" step="60"></label><label>到（不含）<input name="until" type="datetime-local" step="60"></label></div>
        <div class="actions"><input class="grow" name="reason" maxlength="100" required placeholder="作废原因（必填）"><button class="btn danger">作废 TA 的点赞</button></div>
      </form><p class="error" hidden></p>`;
    const err = box.querySelector(".error");
    const form = (n) => box.querySelector(`[data-form="${n}"]`);

    form("freeze").addEventListener("submit", async (e) => {
      e.preventDefault();
      const frozen = !user.frozen;
      const reason = e.target.reason.value.trim();
      if (frozen && !reason) { err.textContent = "请填写冻结原因"; err.hidden = false; return; }
      if (!confirm(`确定${frozen ? "冻结" : "解冻"}「${user.nickname}」？`)) return;
      const res = await busy(e.submitter, err, () => api(`/admin/users/${user.id}/freeze`, { method: "POST", body: { frozen, reason: reason || null } }));
      if (res) { toast(frozen ? "已冻结" : "已解冻"); refresh(res); }
    });
    form("waive")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const note = e.target.note.value.trim();
      if (!note) { err.textContent = "请填写说明"; err.hidden = false; return; }
      if (!confirm(`确定豁免「${user.nickname}」的 ${debt} 朵欠款？`)) return;
      const res = await busy(e.submitter, err, () => api(`/admin/users/${user.id}/debt/waive`, { method: "POST", body: { note } }));
      if (res) { toast("已豁免欠款"); refresh(res); }
    });
    form("void").addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = e.target;
      const reason = f.reason.value.trim();
      if (!reason) { err.textContent = "请填写作废原因"; err.hidden = false; return; }
      const body = { user_id: user.id, reason };
      if (f.since.value) body.since = beijingIso(f.since.value);
      if (f.until.value) body.until = beijingIso(f.until.value);
      const range = f.since.value || f.until.value ? `（${f.since.value || "不限"} 至 ${f.until.value || "不限"}）` : "（全部时间）";
      if (!confirm(`确定作废「${user.nickname}」的点赞${range}？奖励会被追回。`)) return;
      const res = await busy(e.submitter, err, () => api("/admin/likes/invalidate", { method: "POST", body }));
      if (res) { toast(`已作废 ${res.invalidated} 个点赞，追回 ${res.clawed_back} 笔奖励`); refresh(); }
    });
    return box;
  }

  const INVITE_TEXT = { pending: "待奖励", rewarded: "已奖励", invalid: "已作废" };

  async function loadInvitations(uid, box) {
    const data = await busy(null, null, () => api("/admin/invitations", { params: { inviter_id: uid, page_size: PAGE_SIZE } }));
    if (!data || !box.isConnected) return;
    if (!data.items.length) { box.innerHTML = `<p class="hint">暂无邀请记录</p>`; return; }
    box.innerHTML = data.items.map((inv) => `<div class="ledger-row"><div>${esc(inv.invitee.nickname)} <span class="hint">ID ${inv.invitee.id}</span>
        <div class="hint" style="margin:0">邀请于 ${fmtTime(inv.created_at)}${inv.rewarded_at ? `，奖励于 ${fmtTime(inv.rewarded_at)}` : ""}${inv.first_submission_id ? `，首投 #${inv.first_submission_id}` : ""}</div></div>
      <div style="text-align:right"><span class="badge ${inv.status === "invalid" ? "rejected" : inv.status === "rewarded" ? "approved" : "pending"}">${INVITE_TEXT[inv.status] || esc(inv.status)}</span>
        ${inv.status !== "invalid" ? `<div><button class="btn small danger" data-invalidate="${inv.invitee.id}">作废</button></div>` : ""}</div></div>`).join("")
      + (data.total > data.items.length ? `<p class="hint">只显示最近 ${data.items.length} 条，共 ${data.total} 条</p>` : "");
    box.onclick = async (e) => {
      const b = e.target.closest("[data-invalidate]");
      if (!b) return;
      const reason = (window.prompt("作废这条邀请并追回已发的邀请奖励。原因（必填，最多 100 字）：") || "").trim();
      if (!reason) return;
      const res = await busy(b, null, () => api(`/admin/invitations/${b.dataset.invalidate}/invalidate`, { method: "POST", body: { reason } }));
      if (res) { toast("邀请已作废"); loadInvitations(uid, box); }
    };
  }

  // ---------- like details (shared by submissions and risk review) ----------

  function showLikes(sub, onChange) {
    const dlg = $("#dialog");
    const st = { status: "", page: 1, sel: new Set(), changed: false };
    dlg.innerHTML = `<form method="dialog" class="likes-dlg">
      <h2>#${sub.id} ${esc(sub.title)} · 点赞明细</h2>
      <div class="toolbar" data-bar style="margin:0"></div>
      <div class="table-wrap"><table class="nowrap"><thead><tr><th><input type="checkbox" data-all aria-label="全选本页"></th><th>ID</th><th>点赞人</th><th>时间</th><th>分享人</th><th>状态</th></tr></thead>
        <tbody data-body></tbody></table></div>
      <div data-pager></div>
      <p class="hint" style="margin:0" data-sel></p>
      <div class="actions"><input class="grow" name="reason" maxlength="100" placeholder="原因（必填，最多 100 字）">
        <button type="button" class="btn danger small" data-do="invalidate">作废所选</button>
        <button type="button" class="btn small" data-do="restore">恢复所选</button></div>
      <p class="error" hidden></p>
      <div class="foot"><button class="btn ghost" value="cancel" formnovalidate>关闭</button></div>
    </form>`;
    const form = dlg.querySelector("form");
    const err = form.querySelector(".error");
    const body = form.querySelector("[data-body]");
    const selText = () => { form.querySelector("[data-sel]").textContent = `已选 ${st.sel.size} 个点赞。作废只对有效点赞生效，恢复只对已作废的生效。`; };

    form.querySelector("[data-bar]").append(seg([["", "全部"], ["valid", "有效"], ["invalid", "已作废"]], st.status, (v) => {
      st.status = v; st.page = 1; form.querySelector("[data-bar]").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.v === v)); load();
    }));

    async function load() {
      body.innerHTML = `<tr><td colspan="6" class="empty">加载中…</td></tr>`;
      const data = await busy(null, err, () => api(`/admin/submissions/${sub.id}/likes`, { params: { status: st.status, page: st.page, page_size: PAGE_SIZE } }));
      if (!data) return;
      body.innerHTML = data.items.length ? "" : `<tr><td colspan="6" class="empty">没有点赞记录</td></tr>`;
      data.items.forEach((lk) => {
        const tr = document.createElement("tr");
        tr.innerHTML = `<td><input type="checkbox" data-id="${lk.id}" ${st.sel.has(lk.id) ? "checked" : ""}></td><td>${lk.id}</td>
          <td>${esc(lk.user.nickname)} <span class="hint">ID ${lk.user.id}</span></td><td>${fmtTime(lk.created_at)}</td><td>${lk.sharer_id ?? "—"}</td>
          <td><span class="badge ${lk.status === "valid" ? "approved" : "rejected"}">${lk.status === "valid" ? "有效" : "已作废"}</span>${lk.invalid_reason ? ` <span class="hint">${esc(lk.invalid_reason)}</span>` : ""}</td>`;
        body.append(tr);
      });
      form.querySelector("[data-all]").checked = false;
      form.querySelector("[data-pager]").replaceChildren(data.total > PAGE_SIZE ? pager(st.page, data.total, (p) => { st.page = p; load(); }) : "");
      selText();
    }
    body.addEventListener("change", (e) => {
      const id = Number(e.target.dataset.id);
      if (!id) return;
      e.target.checked ? st.sel.add(id) : st.sel.delete(id);
      selText();
    });
    form.querySelector("[data-all]").addEventListener("change", (e) => {
      body.querySelectorAll("[data-id]").forEach((c) => { c.checked = e.target.checked; e.target.checked ? st.sel.add(Number(c.dataset.id)) : st.sel.delete(Number(c.dataset.id)); });
      selText();
    });
    form.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-do]");
      if (!btn) return;
      const reason = form.reason.value.trim();
      if (!st.sel.size) { err.textContent = "请先勾选点赞"; err.hidden = false; return; }
      if (!reason) { err.textContent = "请填写原因"; err.hidden = false; form.reason.focus(); return; }
      const void_ = btn.dataset.do === "invalidate";
      if (!confirm(void_ ? `确定作废 ${st.sel.size} 个点赞？会追回作者和分享奖励。` : `确定恢复 ${st.sel.size} 个点赞？`)) return;
      const res = await busy(btn, err, () => api(void_ ? "/admin/likes/invalidate" : "/admin/likes/restore", { method: "POST", body: { like_ids: [...st.sel], reason } }));
      if (!res) return;
      toast(void_ ? `已作废 ${res.invalidated} 个点赞，追回 ${res.clawed_back} 笔奖励` : `已恢复 ${res.restored} 个点赞`);
      st.sel.clear(); st.changed = true; load();
    });
    dlg.addEventListener("close", () => { if (st.changed && onChange) onChange(); }, { once: true });
    load();
    dlg.showModal();
  }

  // ---------- risk review ----------

  const riskState = { page: 1 };

  function renderRisk() {
    main.innerHTML = `<div class="page-head"><div><h1>风控复核</h1>
      <p class="hint">短时间内点赞暴增的作品会被自动标记。点开看点赞明细，勾选可疑点赞作废（追回奖励），确认没问题就清除标记。</p></div>
      <button class="btn small" id="risk-reload">刷新</button></div><div class="list" id="risk-list"></div><div id="risk-pager"></div>`;
    $("#risk-reload").addEventListener("click", loadRisk);
    loadRisk();
  }

  async function loadRisk() {
    const list = $("#risk-list");
    const pagerEl = $("#risk-pager");
    if (!list) return;
    const data = await busy(null, null, () => api("/admin/risk/submissions", { params: { page: riskState.page, page_size: PAGE_SIZE } }));
    if (!live(list)) return;
    if (!data) { list.innerHTML = `<p class="empty">加载失败</p>`; return; }
    if (!data.items.length && riskState.page > 1) { riskState.page -= 1; loadRisk(); return; }
    list.innerHTML = data.items.length ? "" : `<p class="empty">没有待复核的作品 🎉</p>`;
    data.items.forEach((s) => {
      const card = document.createElement("article");
      card.className = "card";
      card.innerHTML = `<div class="card-head"><div><h2>#${s.id} ${esc(s.title)}</h2>
          <div class="meta"><span>赛事：${esc(s.event_title)}</span><span>作者：${esc(s.author.nickname)}（ID ${s.author.id}）</span>
            <span>有效点赞 ${s.like_count}</span><span>最近一小时点赞 <b>${s.likes_last_hour}</b></span></div></div>
          <span class="badge pending">待复核</span></div>
        <div class="actions" style="margin-top:10px"><button class="btn small primary" data-likes>查看点赞明细</button>
          <button class="btn small" data-clear>清除标记</button></div><p class="error" hidden></p>`;
      card.querySelector("[data-likes]").addEventListener("click", () => showLikes(s, loadRisk));
      card.querySelector("[data-clear]").addEventListener("click", async (e) => {
        if (!confirm(`确认作品 #${s.id} 没有问题，清除标记？`)) return;
        const res = await busy(e.target, card.querySelector(".error"), () => api(`/admin/risk/submissions/${s.id}/clear`, { method: "POST" }));
        if (res) { toast(`#${s.id} 已清除标记`); loadRisk(); refreshCounts(); }
      });
      list.append(card);
    });
    pagerEl.replaceChildren(data.total > PAGE_SIZE ? pager(riskState.page, data.total, (p) => { riskState.page = p; loadRisk(); }) : "");
    refreshCounts();
  }

  // ---------- flower rules ----------

  // [path, label, min, max, hint]
  const RULE_GROUPS = [
    ["投稿奖励", [["upload.amount", "每次奖励（朵）", 0, 1000], ["upload.daily_limit", "每天最多奖励几次", 1, null]]],
    ["连续创作打卡", [["streak.cycle_days", "一轮几天", 1, null], ["streak.cycle_bonus", "满一轮额外奖励（朵）", 0, 1000]]],
    ["邀请好友", [["invite.inviter", "邀请人奖励（朵）", 0, 1000], ["invite.invitee_first", "被邀请人首投奖励（朵）", 0, 1000]]],
    ["点赞", [["like.owner", "作者每被赞一次（朵）", 0, 1000], ["like.liker_every", "点赞者每几次有效点赞奖励一次", 1, null], ["like.liker_amount", "点赞者每次奖励（朵）", 0, 1000],
      ["like.liker_daily_cap", "点赞者每天奖励上限（朵）", 0, null], ["like.work_cap", "单作品点赞加分享奖励上限（朵）", 0, 1000]]],
    ["分享与登录", [["share.amount", "分享带来点赞的奖励（朵）", 0, 1000], ["checkin.amount", "每日登录奖励（朵）", 0, 1000]]],
    ["风控", [["risk.burst_window_minutes", "统计窗口（分钟）", 0, null], ["risk.burst_likes", "窗口内点赞达到几个标记复核", 0, null]]],
  ];
  const getPath = (obj, path) => path.split(".").reduce((o, k) => o?.[k], obj);
  const rulesState = { page: 1 };

  async function renderRules() {
    main.innerHTML = `<div class="page-head"><div><h1>积分规则</h1><button class="btn small" id="levels-config">等级成长</button>
      <p class="hint">每次保存生成一个新版本，之后发放的奖励按新参数，流水会记下当时的版本号。某项设为 0 相当于关掉这项奖励。</p></div></div>
      <article class="card" id="rules-card"><p class="empty">加载中…</p></article>
      <h2 style="margin:22px 0 10px">历史版本</h2><div class="list" id="rules-versions"></div><div id="rules-pager"></div>`;
    $("#levels-config").onclick=()=>busy(null,null,()=>contentEditor({main,api,busy,toast},["levels"]));
    const cur = await busy(null, null, () => api("/admin/flower-rules"));
    if (!cur || !live($("#rules-card"))) return;
    renderRulesForm(cur);
    loadRuleVersions();
  }

  function renderRulesForm(cur) {
    const card = $("#rules-card");
    const num = (path, min, max, value) => `<input name="${path}" data-path="rules.${path}" type="number" step="1" required min="${min}" ${max != null ? `max="${max}"` : ""} value="${esc(value)}">`;
    card.innerHTML = `<form class="rules-form" novalidate>
      <div class="hint" style="margin:0">当前是第 <b>${cur.version}</b> 版（${fmtTime(cur.created_at)}，${esc(cur.note)}）</div>
      ${RULE_GROUPS.map(([title, fields]) => `<fieldset><legend>${title}</legend><div class="grid2">${fields.map(([path, label, min, max]) =>
        `<label>${label}${num(path, min, max, getPath(cur.rules, path))}</label>`).join("")}</div>${title === "连续创作打卡" ? `<div class="daybonus" data-daybonus></div>` : ""}</fieldset>`).join("")}
      <label>修改说明（必填，最多 200 字）<input name="note" data-path="note" maxlength="200" required placeholder="如：把分享奖励调成 0"></label>
      <p class="error" hidden></p>
      <div class="actions"><button class="btn primary">保存为新版本</button></div></form>`;
    const form = card.querySelector("form");
    const dayBox = form.querySelector("[data-daybonus]");
    const renderDays = (bonus) => {
      const n = Math.min(Math.max(parseInt(form.elements["streak.cycle_days"].value, 10) || 0, 0), 31);
      dayBox.innerHTML = n ? `<div class="hint" style="margin:8px 0 6px">每天的打卡奖励（朵，第几天连续；0 表示没有）</div><div class="daygrid">${Array.from({ length: n }, (_, i) => {
        const k = String(i + 1);
        return `<label>第 ${k} 天<input name="day_bonus.${k}" data-path="rules.streak.day_bonus.${k}" type="number" step="1" min="0" max="1000" required value="${esc(bonus[k] ?? 0)}"></label>`;
      }).join("")}</div>` : "";
    };
    renderDays(cur.rules.streak.day_bonus);
    form.elements["streak.cycle_days"].addEventListener("change", () => {
      const keep = {};
      dayBox.querySelectorAll("input").forEach((i) => { keep[i.name.split(".")[1]] = i.value; });
      renderDays(keep);
    });

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const rules = {};
      for (const [, fields] of RULE_GROUPS) {
        for (const [path] of fields) {
          const [g, k] = path.split(".");
          const raw = form.elements[path].value.trim();
          (rules[g] ||= {})[k] = raw === "" ? null : Number(raw);
        }
      }
      rules.streak.day_bonus = {};
      dayBox.querySelectorAll("input").forEach((i) => {
        const v = Number(i.value || 0);
        if (v !== 0) rules.streak.day_bonus[i.name.split(".")[1]] = v;
      });
      const note = form.note.value.trim();
      const err = form.querySelector(".error");
      if (!note) { err.textContent = "请填写修改说明"; err.hidden = false; form.note.focus(); return; }
      const res = await submitForm(e.submitter, form, () => api("/admin/flower-rules", { method: "PUT", body: { rules, note } }));
      if (res) {
        toast(`已保存为第 ${res.version} 版`);
        if (live(card)) { rulesState.page = 1; renderRulesForm(res); loadRuleVersions(); }
      }
    });
    card._load = (rules) => { renderRulesForm({ ...cur, rules }); };
  }

  async function loadRuleVersions() {
    const list = $("#rules-versions");
    const pagerEl = $("#rules-pager");
    if (!list) return;
    const data = await busy(null, null, () => api("/admin/flower-rules/versions", { params: { page: rulesState.page, page_size: PAGE_SIZE } }));
    if (!live(list)) return;
    if (!data) { list.innerHTML = `<p class="empty">加载失败</p>`; return; }
    list.innerHTML = "";
    data.items.forEach((v, i) => {
      const card = document.createElement("article");
      card.className = "card";
      const isCur = rulesState.page === 1 && i === 0;
      card.innerHTML = `<div class="card-head"><div><h2>第 ${v.version} 版 ${isCur ? `<span class="badge approved">当前生效</span>` : ""}</h2>
          <div class="meta"><span>${fmtTime(v.created_at)}</span><span>${v.created_by == null ? "系统（种子）" : `后台账号 ID ${v.created_by}`}</span></div>
          <p class="desc">${esc(v.note)}</p></div>
          ${isCur ? "" : `<button class="btn small" data-load>载入到表单</button>`}</div>
        <details><summary class="hint">查看参数</summary><pre class="json">${esc(JSON.stringify(v.rules, null, 2))}</pre></details>`;
      card.querySelector("[data-load]")?.addEventListener("click", () => {
        const rc = $("#rules-card");
        if (rc) rc._load(v.rules);
        toast(`已把第 ${v.version} 版参数载入表单，填写说明后保存才会生效`);
        window.scrollTo({ top: 0, behavior: "smooth" });
      });
      list.append(card);
    });
    pagerEl.replaceChildren(data.total > PAGE_SIZE ? pager(rulesState.page, data.total, (p) => { rulesState.page = p; loadRuleVersions(); }) : "");
  }

  // ---------- admin accounts ----------

  const PASSWORD_MIN = 8;

  function passwordDialog({ title, intro = "", needOld = false, submitText, onSubmit }) {
    const dlg = $("#dialog");
    dlg.innerHTML = `<form method="dialog">
      <h2>${esc(title)}</h2>${intro ? `<p class="hint" style="margin:0">${intro}</p>` : ""}
      ${needOld ? `<label>原密码<input name="old" type="password" autocomplete="current-password" required></label>` : ""}
      <label>新密码（至少 ${PASSWORD_MIN} 位）<input name="pw" type="password" autocomplete="new-password" minlength="${PASSWORD_MIN}" maxlength="128" required></label>
      <label>再输一次<input name="pw2" type="password" autocomplete="new-password" required></label>
      <p class="error" hidden></p>
      <div class="foot"><button class="btn ghost" value="cancel" formnovalidate>取消</button><button class="btn primary" value="save">${esc(submitText)}</button></div>
    </form>`;
    const form = dlg.querySelector("form");
    const err = form.querySelector(".error");
    form.addEventListener("submit", async (e) => {
      if (e.submitter?.value !== "save") return;
      e.preventDefault();
      if (form.pw.value !== form.pw2.value) { err.textContent = "两次输入的新密码不一致"; err.hidden = false; return; }
      const ok = await busy(e.submitter, err, () => onSubmit(form.pw.value, needOld ? form.old.value : undefined));
      if (ok) dlg.close();
    });
    dlg.showModal();
  }

  function changeOwnPassword() {
    passwordDialog({
      title: "修改我的密码",
      intro: "改完后，其他电脑上用这个账号登录的会话会被退出。",
      needOld: true,
      submitText: "确认修改",
      onSubmit: async (pw, old) => {
        const res = await api("/admin/me/password", { method: "POST", body: { old_password: old, new_password: pw } });
        setSession(res.token);
        setMe(res.account);
        toast("密码已修改");
        return true;
      },
    });
  }

  const roles = {editor:"赛事与内容",reviewer:"审核与风控",commerce:"商品与订单",service:"线上服务",members:"会员与积分",support:"客服与帮助",admin:"管理员"};
  function roleForm(a) {
    ops.edit("调整岗位",[ops.word("role","岗位","text",Object.entries(roles))],a,async data=>{
      await api("/admin/accounts/"+a.id,{method:"PATCH",body:data}); await loadAccounts();
    });
  }
  function renderAccounts() {
    main.innerHTML = `<div class="page-head"><div><h1>后台账号</h1><p class="hint">按岗位分配菜单与操作权限。停用或重置密码后，对方已登录的会话立即失效；密码连续输错 5 次锁定 15 分钟，重置密码可立即解锁。</p></div>
      <button class="btn primary small" id="acc-new">新增账号</button></div>
      <div class="table-wrap"><table class="nowrap"><thead><tr><th>用户名</th><th>显示名 / 岗位</th><th>状态</th><th>最后登录</th><th>创建时间</th><th>操作</th></tr></thead>
      <tbody id="acc-body"></tbody></table></div>`;
    $("#acc-new").addEventListener("click", newAccount);
    loadAccounts();
  }

  async function loadAccounts() {
    const body = $("#acc-body");
    const rows = await busy(null, null, () => api("/admin/accounts"));
    if (!rows || !body) return;
    body.innerHTML = "";
    rows.forEach((a) => {
      const self = me && a.id === me.id;
      const state = !a.is_active ? ["disabled", "已停用"] : a.locked ? ["locked", "已锁定"] : ["active", "正常"];
      const tr = document.createElement("tr");
      tr.innerHTML = `<td>${esc(a.username)}${self ? ` <span class="hint">（我）</span>` : ""}</td><td>${esc(a.display_name)} · ${esc(roles[a.role])}</td>
        <td><span class="badge ${state[0]}">${state[1]}</span></td><td>${a.last_login_at ? fmtTime(a.last_login_at) : "—"}</td>
        <td>${fmtTime(a.created_at).split(" ")[0]}</td>
        <td><div class="actions">${self
          ? `<button class="btn small" data-do="mine">修改密码</button><button class="btn small" data-do="rename">改显示名</button>`
          : `<button class="btn small" data-do="role">调整岗位</button><button class="btn small" data-do="reset">重置密码</button><button class="btn small" data-do="rename">改显示名</button>
             <button class="btn small ${a.is_active ? "danger" : ""}" data-do="toggle">${a.is_active ? "停用" : "启用"}</button>`}</div></td>`;
      tr.addEventListener("click", (e) => {
        const b = e.target.closest("[data-do]");
        if (!b) return;
        ({ mine: changeOwnPassword, role: () => roleForm(a), reset: () => resetPassword(a), rename: () => renameAccount(a), toggle: () => toggleAccount(a, b) })[b.dataset.do]();
      });
      body.append(tr);
    });
  }

  function newAccount() {
    const dlg = $("#dialog");
    dlg.innerHTML = `<form method="dialog">
      <h2>新增后台账号</h2><label>岗位<select name="role">${Object.entries(roles).map(([id,n])=>`<option value="${id}">${n}</option>`).join("")}</select></label>
      <div class="grid2"><label>用户名<input name="username" autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="32" required placeholder="3-32 位字母、数字或 _ . -"></label>
        <label>显示名<input name="display_name" maxlength="40" placeholder="如：小王（选填）"></label></div>
      <label>初始密码（至少 ${PASSWORD_MIN} 位）<input name="password" type="text" autocomplete="off" minlength="${PASSWORD_MIN}" maxlength="128" required></label>
      <p class="hint" style="margin:0">把用户名和初始密码私下发给对方，提醒对方登录后点左下角「修改密码」。</p>
      <p class="error" hidden></p>
      <div class="foot"><button class="btn ghost" value="cancel" formnovalidate>取消</button><button class="btn primary" value="save">创建</button></div>
    </form>`;
    const form = dlg.querySelector("form");
    form.addEventListener("submit", async (e) => {
      if (e.submitter?.value !== "save") return;
      e.preventDefault();
      const body = { username: form.username.value.trim(), display_name: form.display_name.value.trim(), password: form.password.value,role:form.role.value };
      const res = await busy(e.submitter, form.querySelector(".error"), () => api("/admin/accounts", { method: "POST", body }));
      if (res) { dlg.close(); toast(`已创建账号 ${res.username}`); loadAccounts(); }
    });
    dlg.showModal();
  }

  function resetPassword(a) {
    passwordDialog({
      title: `重置密码 · ${a.display_name}（${a.username}）`,
      intro: "重置后对方已登录的会话会被退出，账号如被锁定也会解锁。",
      submitText: "重置",
      onSubmit: async (pw) => {
        await api(`/admin/accounts/${a.id}/password`, { method: "POST", body: { new_password: pw } });
        toast("密码已重置");
        loadAccounts();
        return true;
      },
    });
  }

  async function renameAccount(a) {
    const name = window.prompt(`「${a.username}」的显示名：`, a.display_name);
    if (name === null || name.trim() === a.display_name) return;
    const res = await busy(null, null, () => api(`/admin/accounts/${a.id}`, { method: "PATCH", body: { display_name: name.trim() } }));
    if (!res) return;
    if (me && res.id === me.id) setMe(res);
    toast("已保存");
    loadAccounts();
  }

  async function toggleAccount(a, btn) {
    const active = !a.is_active;
    if (!active && !confirm(`停用「${a.display_name}（${a.username}）」？对方会立即被退出，之后无法登录，可以随时再启用。`)) return;
    const res = await busy(btn, null, () => api(`/admin/accounts/${a.id}`, { method: "PATCH", body: { is_active: active } }));
    if (res) { toast(active ? "已启用" : "已停用"); loadAccounts(); }
  }

  // ---------- boot ----------

  if (token) {
    api("/admin/me").then(enter).catch((e) => showLogin(e instanceof ApiError ? e.message : "无法连接后端"));
  } else {
    showLogin();
  }
})();
