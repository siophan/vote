async function smsPanel({main, api, esc, busy, toast, fmtTime}) {
  const root = document.createElement("section");
  root.className = "sms-panel opc-overview";
  main.replaceChildren(root);
  const $ = s => root.querySelector(s);
  const path = "/admin/sms";
  const scenes = {approved:"审核通过", rejected:"审核驳回"};
  const variables = {role:"申请身份", status:"审核结果", name:"真实姓名", reason:"驳回原因"};
  const statuses = {queued:"排队中",sending:"发送中",accepted:"阿里云已受理",failed:"发送失败",
    unknown:"结果待核实",skipped:"已跳过"};
  let config = await api(path);
  if (!root.isConnected) return;
  root.innerHTML = `
    <header class="page-head">
      <div><h1>短信通知</h1><p class="hint">阿里云短信 · OPC 主理人及渠道服务商入驻审核</p></div>
      <div class="actions"><span id="sms-state"></span><button class="btn primary" form="sms-settings">保存配置</button></div>
    </header>
    <form id="sms-settings" autocomplete="off">
      <section class="sms-card">
        <header><h2>短信通道</h2><label class="sms-switch"><input type="checkbox" name="enabled"> 自动发送</label></header>
        <p class="hint">仅对开启后新审核的申请生效。使用具备短信发送权限的阿里云 RAM 用户，密钥保存后不再显示。</p>
        <div class="sms-grid">
          <label>短信签名<input name="sign" maxlength="60" placeholder="已审核通过的签名，不含方括号"></label>
          <label>AccessKey ID<input name="key_id" autocomplete="off" maxlength="128"></label>
          <label>AccessKey Secret<input name="secret" type="password" autocomplete="new-password" maxlength="256"></label>
        </div>
        <div class="sms-keys"><small></small><button type="button" class="btn small danger" id="sms-clear">删除凭据</button></div>
      </section>
      <div class="sms-pair">${Object.entries(scenes).map(([k,label])=>`
        <section class="sms-card">
          <header><h2>${label}</h2><label class="sms-switch"><input type="checkbox" name="${k}_enabled"> 启用</label></header>
          <label>模板 CODE<input name="${k}_template" placeholder="SMS_123456789" pattern="SMS_[0-9]{1,50}"></label>
          <div class="sms-vars" id="${k}-vars"></div>
          <button type="button" class="btn small" id="${k}-add">＋ 添加模板变量</button>
        </section>`).join("")}</div>
      <p class="hint">按阿里云已审核模板填写变量名。例如模板中的 \${role}，变量名填 role，内容选「申请身份」。无变量的模板可留空。仅添加有必要发送的信息。</p>
      <p class="error" hidden></p>
    </form>
    <section class="sms-card">
      <header><h2>测试短信</h2></header>
      <p class="hint">使用已保存的签名、模板和示例数据。即使自动发送关闭，手动测试仍会产生真实短信费用。</p>
      <form class="sms-test">
        <select aria-label="测试场景" name="scene"><option value="approved">审核通过</option><option value="rejected">审核驳回</option></select>
        <input name="phone" required inputmode="numeric" pattern="1[3-9][0-9]{9}" maxlength="11" placeholder="接收测试的手机号" aria-label="测试手机号">
        <button class="btn">发送测试短信</button>
      </form>
    </section>
    <section class="opc-sheet">
      <header><div><h2>发送记录</h2><p class="hint">受理后以运营商回执为准。超时或长时间发送中，请先在阿里云核实。</p></div><button id="sms-refresh" class="btn small">刷新记录</button></header>
      <div class="opc-scroll"></div>
      <div class="intake-pages"><button class="btn small" id="sms-prev">上一页</button><button class="btn small" id="sms-next">下一页</button></div>
    </section>`;
  const form = $("#sms-settings"), f = form.elements, error = $("#sms-settings .error");
  let dirty = false, offset = 0, ticket = 0;
  function changed() {
    dirty = true;
    $("#sms-state").textContent = "有未保存的修改";
  }
  function addVariable(scene, name="", source="role") {
    const row = document.createElement("div");
    row.className = "sms-var";
    row.innerHTML = `<input aria-label="变量名" required maxlength="32" placeholder="变量名" pattern="[A-Za-z][A-Za-z0-9_]{0,31}" value="${esc(name)}">
      <select aria-label="变量内容">${Object.entries(variables).filter(([v])=>scene==="rejected" || v!=="reason")
        .map(([v,label])=>`<option value="${v}">${label}</option>`).join("")}</select>
      <button type="button" class="btn small">移除</button>`;
    row.querySelector("select").value = source;
    row.querySelector("button").onclick = () => { row.remove(); changed(); };
    $("#"+scene+"-vars").append(row);
  }
  function fill() {
    dirty = false;
    $("#sms-state").textContent = config.enabled?"自动发送已开启":"自动发送已关闭";
    f.enabled.checked = config.enabled;
    f.sign.value = config.sign;
    f.key_id.value = f.secret.value = "";
    f.key_id.placeholder = config.has_key ? config.key_hint+" · 留空保留" : "填写 AccessKey ID";
    f.secret.placeholder = config.has_key ? "已加密保存 · 留空保留" : "填写 AccessKey Secret";
    $(".sms-keys small").textContent = config.has_key ? "已保存凭据 "+config.key_hint+"，更换时请同时填写两项。" : "尚未配置凭据";
    $("#sms-clear").hidden = !config.has_key;
    for (const key of Object.keys(scenes)) {
      f[key+"_enabled"].checked = config[key].enabled;
      f[key+"_template"].value = config[key].template;
      $("#"+key+"-vars").replaceChildren();
      Object.entries(config[key].variables).forEach(([name,source])=>addVariable(key,name,source));
      $("#"+key+"-add").onclick = () => {
        if ($("#"+key+"-vars").children.length>=4) return toast("每个模板最多配置 4 个变量",true);
        addVariable(key); changed();
      };
    }
  }
  form.oninput = changed;
  form.onchange = changed;
  const save = async body => {
    config = await api(path,{method:"PUT",body});
    fill();
    toast("短信配置已保存");
  };
  form.onsubmit = e => {
    e.preventDefault();
    busy(e.submitter,error,async()=>{
      const body = {revision:config.revision, enabled:f.enabled.checked, sign:f.sign.value.trim(),
        key_id:f.key_id.value.trim(), secret:f.secret.value.trim()};
      for (const k of Object.keys(scenes)) {
        const template = {enabled:f[k+"_enabled"].checked, template:f[k+"_template"].value.trim(), variables:{}};
        for (const row of $("#"+k+"-vars").children) {
          const name = row.querySelector("input").value.trim();
          if (Object.hasOwn(template.variables,name)) throw new Error(scenes[k]+"模板变量名重复");
          template.variables[name] = row.querySelector("select").value;
        }
        body[k] = template;
      }
      if (body.enabled && !config.enabled && !confirm("确认启用阿里云短信？新的审核结果将按所选模板发送，可能产生费用。")) return;
      await save(body);
    });
  };
  $("#sms-clear").onclick = e => {
    if (dirty) return toast("请先保存修改或刷新页面",true);
    if (!confirm("确认关闭自动发送并移除系统中保存的凭据？")) return;
    const {revision, sign, approved, rejected} = config;
    busy(e.currentTarget,error,()=>save({revision,sign,approved,rejected,enabled:false,clear_key:true}));
  };
  async function history() {
    const id = ++ticket;
    const {items,more} = await api(path+"/deliveries",{params:{offset}});
    if (id!==ticket || !root.isConnected) return;
    $("#sms-prev").disabled = offset===0;
    $("#sms-next").disabled = !more;
    $(".opc-scroll").innerHTML = !items.length?'<div class="opc-empty"><strong>暂无发送记录</strong>审核通知和手动测试的结果会显示在这里</div>':
      `<table><thead><tr><th>更新时间</th><th>场景</th><th>接收号码</th><th>模板</th><th>发送状态</th><th>操作</th></tr></thead>
        <tbody>${items.map(r=>`<tr>
          <td>${esc(fmtTime(r.updated_at))}<small>尝试 ${r.attempts} 次</small></td>
          <td>${scenes[r.scene]}<small>${r.application_id?"申请 #"+r.application_id:"手动测试"}</small></td>
          <td>${esc(r.recipient)}</td><td>${esc(r.template)}</td>
          <td>${esc(statuses[r.status])}<small>${esc(r.biz_id||r.result)}</small></td>
          <td>${r.application_id && (r.status==="failed" || (r.status==="queued" && Date.now()-Date.parse(r.updated_at)>60000))?
            `<button class="btn small" data-id="${r.id}" data-attempts="${r.attempts}">重试</button>`:"—"}</td></tr>`).join("")}</tbody></table>`;
  }
  $(".sms-test").onsubmit = e => {
    e.preventDefault();
    if (dirty) return toast("请先保存短信配置",true);
    const {scene,phone} = e.target.elements;
    if (!confirm("确认向 "+phone.value+" 发送一条真实的"+scenes[scene.value]+"测试短信？将产生费用。")) return;
    busy(e.submitter,null,async()=>{
      const r = await api(path+"/test",{method:"POST",body:{scene:scene.value,phone:phone.value,revision:config.revision,confirm:true}});
      toast(statuses[r.status] || "请刷新记录", r.status!=="accepted");
      offset = 0;
      await history();
    });
  };
  $(".opc-scroll").onclick = e => {
    const b = e.target.closest("[data-id]");
    if (!b || !confirm("使用已保存的配置重发该通知？可能产生费用。")) return;
    busy(b,null,async()=>{
      await api(path+"/deliveries/"+b.dataset.id+"/retry",{method:"POST",params:{attempts:b.dataset.attempts}});
      toast("已重新排队，请刷新记录查看结果");
      await history();
    });
  };
  $("#sms-refresh").onclick = () => busy(null,null,history);
  $("#sms-prev").onclick = () => { offset = Math.max(0,offset-20); busy(null,null,history); };
  $("#sms-next").onclick = () => { offset+=20; busy(null,null,history); };
  fill();
  await history();
}
