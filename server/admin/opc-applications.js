async function opcApplications({main, api, esc, busy, toast, fmtTime}) {
  const path = "/admin/opc/applications";
  const labels = {pending:"待审核", approved:"已通过", rejected:"已驳回", all:"全部"};
  const role = type => type === "OPC_MANAGER" ? "OPC 主理人" : "渠道服务商";
  const root = document.createElement("section");
  root.className = "opc-overview";
  main.replaceChildren(root);
  const $ = selector => root.querySelector(selector);
  root.innerHTML = `
    <header class="page-head">
      <div><h1>入驻申请审核</h1><p class="hint">审核通过后，系统将为该会员开通对应身份并生成专属服务码。</p></div>
      <div class="actions"><a class="btn" href="#opc">主理人与分润</a><button class="btn primary" id="refresh-opc">刷新</button></div>
    </header>
    <section class="opc-sheet">
      <header>
        <div class="intake-tabs"></div>
        <select aria-label="申请身份"><option value="">全部身份</option><option value="OPC_MANAGER">OPC 主理人</option><option value="CHANNEL_CENTER">渠道服务商</option></select>
      </header>
      <div class="intake-list">正在读取申请…</div>
      <footer class="intake-pages"><small></small><button class="btn small" data-step="-1">上一页</button><button class="btn small" data-step="1">下一页</button></footer>
    </section>`;
  const limit = 20;
  let status = "pending", offset = 0, ticket = 0;
  async function load() {
    const request = ++ticket;
    const params = {type:$("select").value, status:status === "all" ? "" : status, offset, limit};
    const {items, counts} = await api(path, {params});
    if (request !== ticket || !root.isConnected) return;
    counts.all = Object.values(counts).reduce((a,b)=>a+b,0);
    const total = counts[status] || 0;
    if (offset && offset >= total) { offset = Math.max(0, offset-limit); return load(); }
    $(".intake-tabs").innerHTML = Object.entries(labels).map(([key,label]) =>
      `<button class="btn small ${key===status?"primary":""}" data-status="${key}" aria-pressed="${key===status}">${label} ${counts[key] || 0}</button>`).join("");
    $(".intake-list").innerHTML = !items.length
      ? '<div class="opc-empty"><strong>暂无符合条件的申请</strong>新申请提交后，点击刷新即可查看。</div>'
      : `<div class="opc-scroll"><table><thead><tr><th>会员 / 编号</th><th>申请身份</th><th>手机号</th><th>城市 / 服务方向</th><th>提交时间</th><th>状态</th><th>操作</th></tr></thead>
        <tbody>${items.map(a=>`<tr>
          <td><b>${esc(a.nickname)}</b><small>会员 #${a.user_id} · 申请 #${a.id}</small></td>
          <td><span class="opc-tag ${a.type==="OPC_MANAGER"?"mgr":"ch"}">${role(a.type)}</span></td>
          <td>${esc(a.phone)}</td><td>${esc(a.city)}<small>${esc(a.direction)}</small></td>
          <td>${esc(fmtTime(a.created_at))}</td>
          <td><span class="opc-state ${a.status==="approved"?"settled":a.status==="pending"?"pending_hold":"reversed"}">${labels[a.status]}</span></td>
          <td><button class="btn small ${a.status==="pending"?"primary":""}" data-id="${a.id}">${a.status==="pending"?"审核":"查看详情"}</button></td>
        </tr>`).join("")}</tbody></table></div>`;
    $(".intake-pages small").textContent = total ? `第 ${offset+1}–${offset+items.length} 条，共 ${total} 条` : "共 0 条";
    $('[data-step="-1"]').disabled = offset === 0;
    $('[data-step="1"]').disabled = offset + items.length >= total;
  }

  async function detail(id) {
    const a = await api(path+"/"+id);
    const pending = a.status === "pending";
    const manager = a.type === "OPC_MANAGER";
    const centers = pending && manager ? (await api("/admin/opc/promoters",{params:{type:"CHANNEL_CENTER"}})).items
      .filter(c=>c.status==="ACTIVE" && c.user_id!==a.user_id) : [];
    const dlg = document.querySelector("#dialog");
    if (!root.isConnected || dlg.open) return;
    const fields = [
      ["申请人",a.real_name+" · 会员 #"+a.user_id], ["手机号码",a.phone],
      ["所在社区",[...new Set(a.region),a.community].join(" · ")], ["服务方向",a.direction],
      ["申请说明",a.note || "未填写"], ["提交时间",fmtTime(a.created_at)]
    ];
    if (!pending) fields.push(["审核人",a.reviewer],["审核时间",fmtTime(a.reviewed_at)]);
    if (a.reason) fields.push(["驳回原因",a.reason]);
    if (a.promoter_name) fields.push(["开通名称",a.promoter_name],["专属码",a.invite_code]);
    dlg.innerHTML = `<form class="intake-review">
      <h2>${role(a.type)} · ${labels[a.status]}</h2>
      <dl>${fields.map(([k,v])=>`<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
      ${pending?`<div class="intake-grant">
        <label>开通名称<input name="display" required maxlength="80" value="${esc(a.nickname)}"></label>
        ${manager?`<label>所属渠道服务中心<select name="channel"><option value="">暂不关联</option>${centers.map(c=>`<option value="${c.id}">${esc(c.name)} · #${c.id}</option>`).join("")}</select></label>`:""}
      </div>
      <label class="intake-reject" hidden>驳回原因<textarea name="reason" disabled maxlength="300" required placeholder="请说明需要修改的资料，申请人可查看并重新提交"></textarea></label>`:""}
      <p class="error" hidden></p>
      <div class="foot">
        <button class="btn" type="button" data-close>${pending?"取消":"关闭"}</button>
        ${pending?`<button type="button" class="btn danger" data-mode>驳回</button>
        <button class="btn primary" type="submit">通过并开通</button>`:""}
      </div></form>`;
    const form = dlg.querySelector("form");
    form.querySelector("[data-close]").onclick = () => dlg.close();
    dlg.addEventListener("close", () => form.remove(), {once:true});
    dlg.showModal();
    if (!pending) return;
    const mode = form.querySelector("[data-mode]");
    const submit = form.querySelector('[type="submit"]');
    const error = form.querySelector(".error");
    const {reason, display, channel} = form.elements;
    mode.onclick = () => {
      const reject = reason.disabled;
      form.querySelector(".intake-reject").hidden = !reject;
      form.querySelector(".intake-grant").hidden = reject;
      display.disabled = reject;
      reason.disabled = !reject;
      error.hidden = true;
      mode.textContent = reject ? "返回" : "驳回";
      submit.className = reject ? "btn danger solid" : "btn primary";
      submit.textContent = reject ? "确认驳回" : "通过并开通";
      if (reject) reason.focus();
    };
    form.onsubmit = async e => {
      e.preventDefault();
      if (submit.disabled) return;
      const reject = !reason.disabled;
      const body = reject ? {action:"reject",reason:reason.value.trim()} :
        {action:"approve",name:display.value.trim(),channel_center_id:Number(channel?.value)||null};
      if (reject && !body.reason) {
        error.textContent = "请填写驳回原因";
        error.hidden = false;
        return;
      }
      if (!reject && !confirm(`确认为会员 #${a.user_id} 开通${role(a.type)}？`)) return;
      mode.disabled = true;
      await busy(submit,error,async()=>{
        const result = await api(path+"/"+id+"/review",{method:"POST",body});
        if (form.isConnected) dlg.close();
        toast((reject?"申请已驳回，申请人可修改重提":"身份已开通，专属码已生成") + (result.sms_queued?" · 短信已排队":""));
        if (root.isConnected) await busy(null,null,load);
      });
      mode.disabled = false;
    };
  }
  root.onclick = e => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.id) return busy(b,null,()=>detail(b.dataset.id));
    if (b.dataset.status) { status = b.dataset.status; offset = 0; }
    if (b.dataset.step) offset += Number(b.dataset.step)*limit;
    busy(b,null,load);
  };
  $("select").onchange = () => { offset = 0; busy(null,null,load); };
  await load();
}
