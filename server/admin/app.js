/* 龄花里运营后台 — vanilla SPA over /api/v1/admin (username/password login, bearer token). */
(() => {
  "use strict";

  const API = "/api/v1";
  const TOKEN_KEY = "lhl_admin_session";
  const PAGE_SIZE = 20;
  const REJECT_REASONS = ["视频链接打不开", "非本人作品", "内容与赛事不符", "重复投稿", "画面或声音不清晰"];
  const $ = (sel, root = document) => root.querySelector(sel);
  const main = $("#main");

  // ---------- utils ----------

  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtTime = (iso) => (iso ? new Date(iso).toLocaleString("zh-CN", { hour12: false }) : "");
  const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "");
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
    const headers = { "Content-Type": "application/json" };
    if (token) headers.Authorization = `Bearer ${token}`;
    const res = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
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

  const TABS = { overview: renderOverview, submissions: renderSubmissions, orders: renderOrders, events: renderEvents, users: renderUsers, accounts: renderAccounts };

  function route() {
    const tab = location.hash.slice(1) in TABS ? location.hash.slice(1) : "overview";
    document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.tab === tab));
    main.innerHTML = "";
    TABS[tab]();
    refreshCounts();
  }

  async function refreshCounts() {
    try {
      const s = await api("/admin/stats");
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
    $("#login").hidden = true;
    $("#shell").hidden = false;
    route();
  }

  window.addEventListener("hashchange", () => { if (token) route(); });

  // ---------- overview ----------

  async function renderOverview() {
    main.innerHTML = `<div class="page-head"><div><h1>概览</h1><p class="hint">“今日”按北京时间 0 点起算</p></div>
      <button class="btn small" id="reload">刷新</button></div><div class="stats" id="stats"></div>`;
    const box = $("#stats");
    const load = async () => {
      const s = await refreshCounts();
      if (!s) return;
      box.innerHTML = [
        ["pending_submissions", "待审核投稿", "submissions", s.pending_submissions > 0],
        ["pending_shipments", "待发货订单", "orders", s.pending_shipments > 0],
        ["users_today", "今日新用户", "users", false],
        ["flowers_today", "今日送出小红花", "", false],
      ].map(([k, label, tab, alert]) => `<button class="stat ${alert ? "alert" : ""}" data-tab="${tab}"><b>${s[k]}</b><span>${label}</span></button>`).join("");
    };
    box.addEventListener("click", (e) => {
      const b = e.target.closest("[data-tab]");
      if (b && b.dataset.tab) location.hash = b.dataset.tab;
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
    list.innerHTML = `<p class="empty">加载中…</p>`;
    const data = await busy(null, null, () => api("/admin/submissions", {
      params: { status: subState.status, q: subState.q, page: subState.page, page_size: PAGE_SIZE },
    }));
    if (!data) { list.innerHTML = `<p class="empty">加载失败</p>`; return; }
    if (!data.items.length && subState.page > 1) { subState.page -= 1; loadSubmissions(); return; }
    list.innerHTML = data.items.length ? "" : `<p class="empty">${subState.status === "pending" ? "没有待审核的投稿 🎉" : "没有记录"}</p>`;
    data.items.forEach((s) => list.append(submissionCard(s)));
    $("#sub-pager").replaceChildren(data.total > PAGE_SIZE ? pager(subState.page, data.total, (p) => { subState.page = p; loadSubmissions(); }) : "");
  }

  const STATUS_TEXT = { pending: "待审核", approved: "已通过", rejected: "已驳回" };

  function feedSummary(s) {
    const parts = [];
    if (s.feed_token) parts.push(`视频 token：<b>${esc(s.feed_token)}</b>`);
    return parts.length ? parts.join("<br>") : "尚未填写视频号信息";
  }

  function feedFields(s) {
    return `<label>视频 token <span class="hint">（必填，作品页内播放）</span>
        <input name="feed_token" value="${esc(s.feed_token || "")}" placeholder="手机打开该视频 →「在小程序中引用该视频」复制，带不带 token/ 前缀都行"></label>
`;
  }

  /** Client-side mirror of the server rule, so operators get told before the round trip. */
  function readFeed(form) {
    const v = (n) => form.elements[n].value.trim();
    const body = { feed_token: v("feed_token") };
    return { body, ok: !!body.feed_token, missing: "feed_token" };
  }

  function submissionCard(s) {
    const card = document.createElement("article");
    card.className = "card";
    const link = safeUrl(s.video_url);
    card.innerHTML = `<div class="card-head"><div>
        <h2>#${s.id} ${esc(s.title)}</h2>
        <div class="meta"><span>赛事：${esc(s.event_title)}</span><span>作者：${esc(s.author.nickname)}（ID ${s.author.id}${s.author.city ? " · " + esc(s.author.city) : ""}）</span>
          <span>投稿于 ${fmtTime(s.created_at)}</span>${s.status === "approved" ? `<span>收到 ${s.flower_count} 朵</span>` : ""}</div>
      </div><span class="badge ${s.status}">${STATUS_TEXT[s.status] || s.status}</span></div>
      ${s.description ? `<p class="desc">${esc(s.description)}</p>` : ""}
      <div class="link-row">${link ? `<a href="${esc(link)}" target="_blank" rel="noopener noreferrer">${esc(s.video_url)}</a>` : `<span>${esc(s.video_url)}</span>`}
        <button class="btn small" type="button" data-copy>复制链接</button></div>
      ${s.status === "rejected" ? `<p class="feed-info">驳回原因：<b>${esc(s.reject_reason || "")}</b></p>` : ""}
      ${s.status !== "pending" ? `<p class="feed-info">${feedSummary(s)}</p>` : ""}
      <div class="review-slot"></div>`;
    card.querySelector("[data-copy]").addEventListener("click", () => copy(s.video_url));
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
      <div class="actions"><button class="btn primary" data-do="approve">通过（作者 +50 朵）</button></div>`}
      <div class="actions"><input class="grow" name="reason" placeholder="驳回原因（必填，作者可见）" maxlength="200">
        <button class="btn danger" data-do="reject">驳回</button></div>
      <div class="chips">${REJECT_REASONS.map((r) => `<button type="button" class="chip">${esc(r)}</button>`).join("")}</div>
      <p class="error" hidden></p>`;
    const err = form.querySelector(".error");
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
        if (s.status === "approved" && !confirm("撤回后作品从榜单下架，已发放的 50 朵投稿奖励不会扣回。确定驳回？")) return;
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
    $("#ord-bar").append(seg([["pending_shipment", "待发货"], ["shipped", "已发货"], ["completed", "已完成"], ["cancelled", "已取消"], ["all", "全部"]], orderState.status, (v) => {
      orderState.status = v; orderState.page = 1; renderOrders();
    }));
    loadOrders();
  }

  async function loadOrders() {
    const list = $("#ord-list");
    list.innerHTML = `<p class="empty">加载中…</p>`;
    const data = await busy(null, null, () => api("/admin/orders", { params: { status: orderState.status, page: orderState.page, page_size: PAGE_SIZE } }));
    if (!data) { list.innerHTML = `<p class="empty">加载失败</p>`; return; }
    if (!data.items.length && orderState.page > 1) { orderState.page -= 1; loadOrders(); return; }
    list.innerHTML = data.items.length ? "" : `<p class="empty">${orderState.status === "pending_shipment" ? "没有待发货的订单" : "没有记录"}</p>`;
    data.items.forEach((o) => list.append(orderCard(o)));
    $("#ord-pager").replaceChildren(data.total > PAGE_SIZE ? pager(orderState.page, data.total, (p) => { orderState.page = p; loadOrders(); }) : "");
  }

  function orderCard(o) {
    const card = document.createElement("article");
    card.className = "card";
    const addr = addressText(o.address);
    card.innerHTML = `<div class="card-head"><div>
        <h2>#${o.id} ${esc(o.product.name)} × ${o.quantity}</h2>
        <div class="meta"><span>${o.total_price} 朵</span><span>用户：${esc(o.user_nickname)}（ID ${o.user_id}）</span><span>下单于 ${fmtTime(o.created_at)}</span>
          ${o.tracking_no ? `<span>快递单号：${esc(o.tracking_no)}</span>` : ""}</div>
      </div><span class="badge ${o.status}">${esc(o.status_text)}</span></div>
      ${addr ? `<div class="link-row"><span style="flex:1">${esc(addr)}</span><button class="btn small" type="button" data-copy>复制地址</button></div>` : `<p class="feed-info">公益项目，无需发货</p>`}`;
    card.querySelector("[data-copy]")?.addEventListener("click", () => copy(addr));
    if (o.status === "pending_shipment") {
      const form = document.createElement("form");
      form.className = "review";
      form.innerHTML = `<div class="actions"><input class="grow" name="tracking_no" placeholder="快递单号（选填，用户可见）" maxlength="64">
        <button class="btn primary">确认发货</button></div><p class="error" hidden></p>`;
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const no = form.tracking_no.value.trim();
        const res = await busy(e.submitter, form.querySelector(".error"), () => api(`/admin/orders/${o.id}/ship`, { method: "POST", body: { tracking_no: no || null } }));
        if (res) { toast(`#${o.id} 已发货`); loadOrders(); refreshCounts(); }
      });
      card.append(form);
    }
    return card;
  }

  // ---------- events ----------

  const evState = { q: "", category: "", featured: false, page: 1 };
  let categories = null;

  async function renderEvents() {
    main.innerHTML = `<div class="page-head"><div><h1>赛事运营</h1><p class="hint">精选赛事出现在小程序首页瀑布流；封面可填完整 URL，或图片目录下的文件名。</p></div></div>
      <form class="toolbar" id="ev-bar">
        <input type="search" name="q" placeholder="搜索赛事名称" value="${esc(evState.q)}">
        <select name="category"><option value="">全部分类</option></select>
        <label class="check"><input type="checkbox" name="featured" ${evState.featured ? "checked" : ""}> 只看精选</label>
        <button class="btn small">筛选</button>
      </form>
      <div class="table-wrap"><table><thead><tr><th>ID</th><th>封面</th><th>赛事</th><th>分类</th><th class="num">热度</th><th class="num">参与</th><th class="num">小红花</th><th>精选</th><th></th></tr></thead>
      <tbody id="ev-body"></tbody></table></div><div id="ev-pager"></div>`;
    const bar = $("#ev-bar");
    bar.addEventListener("submit", (e) => {
      e.preventDefault();
      Object.assign(evState, { q: bar.q.value.trim(), category: bar.category.value, featured: bar.featured.checked, page: 1 });
      loadEvents();
    });
    bar.featured.addEventListener("change", () => bar.requestSubmit());
    bar.category.addEventListener("change", () => bar.requestSubmit());
    loadEvents();
    if (!categories) categories = await api("/categories").catch(() => []);
    bar.category.insertAdjacentHTML("beforeend", categories.map((c) => `<option ${c.name === evState.category ? "selected" : ""}>${esc(c.name)}</option>`).join(""));
  }

  async function loadEvents() {
    const body = $("#ev-body");
    const data = await busy(null, null, () => api("/admin/events", { params: { q: evState.q, category: evState.category, featured: evState.featured || "", page: evState.page, page_size: PAGE_SIZE } }));
    if (!data) return;
    body.innerHTML = data.items.length ? "" : `<tr><td colspan="9" class="empty">没有匹配的赛事</td></tr>`;
    data.items.forEach((ev) => {
      const tr = document.createElement("tr");
      const cover = safeUrl(ev.cover_url);
      tr.innerHTML = `<td>${ev.id}</td><td>${cover ? `<img class="thumb" src="${esc(cover)}" alt="" loading="lazy">` : `<span class="thumb"></span>`}</td>
        <td><b>${esc(ev.emoji)} ${esc(ev.title)}</b><div class="meta">${esc(ev.geo)} · ${esc(ev.status_text)}</div></td>
        <td>${esc(ev.category)}</td><td class="num">${ev.heat}</td><td class="num">${ev.participant_count}</td><td class="num">${ev.flower_count}</td>
        <td><label class="check"><input type="checkbox" data-featured ${ev.featured ? "checked" : ""}></label></td>
        <td><button class="btn small" data-edit>编辑</button></td>`;
      tr.querySelector("[data-featured]").addEventListener("change", async (e) => {
        const box = e.target;
        box.disabled = true;
        try {
          await api(`/admin/events/${ev.id}`, { method: "PATCH", body: { featured: box.checked } });
          ev.featured = box.checked;
          toast(box.checked ? "已设为精选" : "已取消精选");
        } catch (err) {
          box.checked = ev.featured;
          toast(err.message, true);
        } finally { box.disabled = false; }
      });
      tr.querySelector("[data-edit]").addEventListener("click", () => editEvent(ev));
      body.append(tr);
    });
    $("#ev-pager").replaceChildren(data.total > PAGE_SIZE ? pager(evState.page, data.total, (p) => { evState.page = p; loadEvents(); }) : "");
  }

  const EVENT_FIELDS = [
    ["heat", "热度", "number"], ["participant_count", "参与人数", "number"], ["flower_count", "小红花数", "number"],
    ["reward_text", "奖励说明", "text", 100], ["track", "赛道", "text", 100], ["video_status", "视频状态文案", "text", 40],
    ["ai_label", "AI 标签", "text", 40], ["cover_url", "封面", "text", 500],
  ];

  function editEvent(ev) {
    const dlg = $("#dialog");
    dlg.innerHTML = `<form method="dialog">
      <h2>编辑赛事 · ${esc(ev.title)}</h2>
      <div class="grid2">${EVENT_FIELDS.map(([k, label, type, max]) => `<label ${["reward_text", "track", "cover_url"].includes(k) ? 'style="grid-column:1/-1"' : ""}>${label}
        <input name="${k}" type="${type}" ${type === "number" ? 'min="0" step="1" required' : `maxlength="${max}"`} value="${esc(ev[k])}"></label>`).join("")}</div>
      <div class="actions"><label class="check"><input type="checkbox" name="ai_allowed" ${ev.ai_allowed ? "checked" : ""}> 允许 AI 辅助</label>
        <label class="check"><input type="checkbox" name="featured" ${ev.featured ? "checked" : ""}> 首页精选</label></div>
      <p class="error" hidden></p>
      <div class="foot"><button class="btn ghost" value="cancel" formnovalidate>取消</button><button class="btn primary" value="save">保存</button></div>
    </form>`;
    const form = dlg.querySelector("form");
    form.addEventListener("submit", async (e) => {
      if (e.submitter?.value !== "save") return;
      e.preventDefault();
      const changes = {};
      EVENT_FIELDS.forEach(([k, , type]) => {
        const raw = form.elements[k].value.trim();
        const val = type === "number" ? Number(raw) : raw;
        if (String(val) !== String(ev[k] ?? "")) changes[k] = val;
      });
      ["ai_allowed", "featured"].forEach((k) => { if (form.elements[k].checked !== ev[k]) changes[k] = form.elements[k].checked; });
      if (!Object.keys(changes).length) { dlg.close(); return; }
      const res = await busy(e.submitter, form.querySelector(".error"), () => api(`/admin/events/${ev.id}`, { method: "PATCH", body: changes }));
      if (res) { dlg.close(); toast("已保存"); loadEvents(); }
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
    const data = await busy(null, null, () => api("/admin/users", { params: { q: userState.q, page: userState.page, page_size: PAGE_SIZE } }));
    if (!data) return;
    body.innerHTML = data.items.length ? "" : `<tr><td colspan="7" class="empty">没有匹配的用户</td></tr>`;
    data.items.forEach((u) => {
      const tr = document.createElement("tr");
      tr.className = "clickable" + (u.id === userState.selected ? " selected" : "");
      const avatar = safeUrl(u.avatar_url);
      tr.innerHTML = `<td>${u.id}</td><td>${avatar ? `<img class="avatar" src="${esc(avatar)}" alt=""> ` : ""}${esc(u.nickname)}</td>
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
    $("#u-pager").replaceChildren(data.total > PAGE_SIZE ? pager(userState.page, data.total, (p) => { userState.page = p; loadUsers(); }) : "");
  }

  async function loadUserPanel(uid, user, reveal = false) {
    const panel = $("#u-panel");
    if (!panel) return;
    if (!user) {
      const found = await api("/admin/users", { params: { q: String(uid), page_size: 100 } }).catch(() => null);
      user = found && found.items.find((u) => u.id === uid);
      if (!user) { panel.innerHTML = ""; return; }
    }
    const ledger = await busy(null, null, () => api(`/admin/users/${uid}/ledger`, { params: { page: userState.ledgerPage, page_size: PAGE_SIZE } }));
    if (!ledger) return;
    panel.innerHTML = `<article class="card">
      <h2>${esc(user.nickname)} <span class="hint">ID ${user.id}</span></h2>
      <div class="meta"><span>openid：${esc(user.openid)}</span><span>${esc(user.level_name)}</span><span>${esc([user.city, user.district, user.community].filter(Boolean).join(" "))}</span></div>
      <p style="margin:12px 0 0">当前余额 <b style="font-size:22px;color:var(--olive-dark)">${ledger.balance}</b> 朵</p>
      <form class="adjust" id="adjust">
        <label>增减数量<input name="delta" type="number" step="1" required placeholder="如 50 或 -20"></label>
        <label>备注（必填，用户可见）<input name="note" maxlength="200" required placeholder="如：线下活动补发"></label>
        <button class="btn primary">确认</button>
      </form><p class="error" id="adjust-err" hidden></p>
      <h2 style="margin-top:16px">小红花账本</h2>
      <div id="ledger">${ledger.items.map((l) => `<div class="ledger-row"><div>${esc(l.reason_text)}${l.note ? `<div class="hint" style="margin:0">${esc(l.note)}</div>` : ""}
        <div class="hint" style="margin:0">${fmtTime(l.created_at)}</div></div>
        <div style="text-align:right"><span class="${l.delta > 0 ? "plus" : "minus"}">${l.delta > 0 ? "+" : ""}${l.delta}</span><div class="hint" style="margin:0">余 ${l.balance_after}</div></div></div>`).join("") || `<p class="empty">暂无记录</p>`}</div>
      <div id="ledger-pager"></div></article>`;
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

  function renderAccounts() {
    main.innerHTML = `<div class="page-head"><div><h1>后台账号</h1><p class="hint">所有账号权限相同。停用或重置密码后，对方已登录的会话立即失效；密码连续输错 5 次锁定 15 分钟，重置密码可立即解锁。</p></div>
      <button class="btn primary small" id="acc-new">新增账号</button></div>
      <div class="table-wrap"><table class="nowrap"><thead><tr><th>用户名</th><th>显示名</th><th>状态</th><th>最后登录</th><th>创建时间</th><th>操作</th></tr></thead>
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
      tr.innerHTML = `<td>${esc(a.username)}${self ? ` <span class="hint">（我）</span>` : ""}</td><td>${esc(a.display_name)}</td>
        <td><span class="badge ${state[0]}">${state[1]}</span></td><td>${a.last_login_at ? fmtTime(a.last_login_at) : "—"}</td>
        <td>${fmtTime(a.created_at).split(" ")[0]}</td>
        <td><div class="actions">${self
          ? `<button class="btn small" data-do="mine">修改密码</button><button class="btn small" data-do="rename">改显示名</button>`
          : `<button class="btn small" data-do="reset">重置密码</button><button class="btn small" data-do="rename">改显示名</button>
             <button class="btn small ${a.is_active ? "danger" : ""}" data-do="toggle">${a.is_active ? "停用" : "启用"}</button>`}</div></td>`;
      tr.addEventListener("click", (e) => {
        const b = e.target.closest("[data-do]");
        if (!b) return;
        ({ mine: changeOwnPassword, reset: () => resetPassword(a), rename: () => renameAccount(a), toggle: () => toggleAccount(a, b) })[b.dataset.do]();
      });
      body.append(tr);
    });
  }

  function newAccount() {
    const dlg = $("#dialog");
    dlg.innerHTML = `<form method="dialog">
      <h2>新增后台账号</h2>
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
      const body = { username: form.username.value.trim(), display_name: form.display_name.value.trim(), password: form.password.value };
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
