function opcPanel({main,api,esc,busy,toast}) {
  const icon=path=>`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
  const metrics=[
    ["net_profit","已结算订单净利","M4 5h15v14H4a2 2 0 0 1-2-2V6a3 3 0 0 1 3-3h12M21 10h-6a2 2 0 0 0 0 5h6z"],
    ["platform_amt","平台发展池","M3 20h18M5 16v-4m6 4V9m6 7v-5M3 9l6-5 5 3 6-5m-4 0h4v4"],
    ["risk_amt","风险保障池","M12 2l8 3v6q0 7-8 11-8-4-8-11V5zM8 11l3 3 5-5"],
    ["manager_amt","主理人分润","M15 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0M3 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2"],
    ["channel_amt","渠道服务中心","M9 2h6v6H9zM3 16h6v6H3zM15 16h6v6h-6zM6 16v-4h12v4m-6-4V8"]
  ];
  const docIcon=icon("M5 3h14v18l-3-2-4 2-4-2-3 2zM9 8h6M9 12h4");
  const states={waiting:"待过退货期",ready:"待结算",adjusting:"下期冲回",excluded:"不计分润",settled:"已结算",pending_hold:"暂挂",reversed:"已冲正"};
  const yuan=value=>"¥"+Number(value??0).toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2});
  const percent=rate=>Math.round(Number(rate)*100)+"%";
  const empty=(title,desc)=>`<div class="opc-empty">${docIcon}<strong>${title}</strong>${desc}</div>`;
  const table=(labels,rows)=>`<div class="opc-scroll"><table><thead><tr>${labels.map(l=>`<th>${l}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
  return async function render(){
    const root=document.createElement("section");
    root.className="opc-overview";
    main.replaceChildren(root);
    const $=s=>root.querySelector(s);
    root.innerHTML=`
      <header class="page-head">
        <div><h1>OPC 主理人与分润</h1><p class="hint">累计已结算金额 · 单位为人民币元</p></div>
        <div class="actions">
          <a class="btn" href="#opc-finance">分润结算与对账</a>
          <a class="btn" href="#opc-applications">入驻申请审核 <span id="opc-pending"></span></a>
          <a id="opc-policy" class="btn" href="#opc-policy">${icon("M3 7h4m4 0h10M3 17h10m4 0h4M7 4h4v6H7zM13 14h4v6h-4z")} 分润比例与档位</a>
          <button id="opc-settle-btn" class="btn">核定上月档位</button>
          <button id="opc-new-btn" class="btn primary" disabled>＋ 新增推广角色</button>
        </div>
      </header>
      <div id="opc-summary" aria-label="累计已结算金额"></div>
      <section class="opc-sheet">
        <header><h2>主理人与渠道中心 <small id="opc-count"></small></h2>
          <div class="opc-filter"><input type="search" aria-label="搜索推广角色" placeholder="搜索名称或专属码">
            <select aria-label="角色类型"><option value="">全部角色</option><option value="OPC_MANAGER">主理人</option><option value="CHANNEL_CENTER">渠道服务中心</option></select>
            <select id="opc-actor-status" aria-label="推广状态"><option value="">全部状态</option><option value="ACTIVE">正常</option><option value="INACTIVE">已暂停</option></select></div>
        </header>
        <div id="opc-promoters">正在加载…</div>
      </section>
      <section class="opc-sheet">
        <header><h2>分润流水 <small>最近 50 笔</small></h2>
          <select aria-label="流水状态" id="opc-status"><option value="">全部状态</option><option value="waiting">待过退货期</option><option value="ready">待结算</option><option value="adjusting">下期冲回</option><option value="excluded">不计分润</option><option value="settled">已结算</option><option value="pending_hold">暂挂</option><option value="reversed">已冲正</option></select>
        </header>
        <div id="opc-ledgers">正在加载…</div>
      </section>`;
    const search=$(".opc-filter input"), role=$(".opc-filter select"), status=$("#opc-status");
    const actorStatus=$("#opc-actor-status");
    let actors=[],ticket=0;
    function drawPeople(){
      const keyword=search.value.trim().toLowerCase();
      const items=actors.filter(p=>(!actorStatus.value||p.status===actorStatus.value)&&(!role.value||p.type===role.value)&&[p.name,p.invite_code].some(v=>String(v).toLowerCase().includes(keyword)));
      $("#opc-count").textContent=items.length+" 个";
      $("#opc-promoters").innerHTML=items.length?table(
        ["名称 / 编号","角色","专属码","档位 / 比例","本月归属成交额","归属用户","已结分润","状态","操作"],
        items.map(p=>{
          const manager=p.type==="OPC_MANAGER",active=p.status==="ACTIVE";
          return `<tr>
            <td><b>${esc(p.name)}</b><small>#${p.id}${p.channel_center_name?"　"+esc(p.channel_center_name):""}</small></td>
            <td><span class="opc-tag ${manager?"mgr":"ch"}">${manager?"主理人":"渠道服务中心"}</span></td>
            <td><code>${esc(p.invite_code)}</code></td>
            <td>${manager?esc(p.effective_tier_label||"—")+" · "+percent(p.manager_rate):percent(p.channel_rate)}</td>
            <td>${manager?yuan(p.current_month_gmv):"—"}</td><td>${p.attributed_users} 人<small>待首单 ${p.pending_users || 0} 人</small></td>
            <td><b>${yuan(p.settled_commission)}</b></td>
            <td><span class="opc-state ${active?"settled":""}">${active?"正常":"已暂停"}</span></td>
            <td><button class="btn small" data-source="${p.id}">推广码与归属</button> <button class="btn small" data-toggle="${p.id}">${active?"暂停":"启用"}</button></td></tr>`;
        })):empty("暂无匹配的推广角色",actors.length?"请调整搜索条件":"可在右上角新增主理人或渠道中心");
    }
    async function loadPeople(){
      const response=await api("/admin/opc/promoters");
      actors=response.items;
      drawPeople();
      $("#opc-new-btn").disabled=false;
    }
    async function loadLedger(){
      const request=++ticket;
      const result=await api("/admin/opc/ledgers",{params:{limit:50}});
      // The API computes live return-window and after-sale states after reading the ledger.
      if(status.value)result.items=result.items.filter(r=>r.status===status.value);
      if(request!==ticket||!root.isConnected)return;
      $("#opc-summary").innerHTML=metrics.map(([key,label,path])=>`<div class="opc-metric"><div>${icon(path)} ${label}</div><strong>${yuan(result.summary[key])}</strong></div>`).join("");
      $("#opc-ledgers").innerHTML=result.items.length?table(
        ["订单 / 规则","来源","档位","净利润","平台","风险池","主理人","渠道中心","状态","操作"],
        result.items.map(r=>`<tr>
          <td><b>#${r.order_id}</b><small>版本 ${r.revision}</small></td>
          <td>${r.source_type==="MANAGER"?"主理人促成":"渠道自营"}</td><td>${r.tier_snapshot?r.tier_snapshot+" 档":"—"}</td>
          <td>${yuan(r.net_profit)}</td><td>${yuan(r.platform_amt)}</td><td>${yuan(r.risk_amt)}</td>
          <td>${yuan(r.manager_amt)}</td><td>${yuan(r.channel_amt)}<small>${esc(r.channel_account_label)}</small></td>
          <td><span class="opc-state ${esc(r.status)}">${states[r.status]||"—"}</span></td>
          <td>${r.monthly?`<a class="btn small" href="#opc-finance?order=${r.order_id}">计算明细</a>`:r.status==="pending_hold"?`<button class="btn small" data-release="${r.id}">释放结算</button>`:"—"}</td></tr>`)):
        empty(status.value?"暂无"+states[status.value]+"流水":"暂无分润流水",status.value?"可切换状态，或进入「分润结算与对账」查询更多订单":"符合分润条件的现金订单支付后，流水会显示在这里。");
    }
    async function loadData(){
      const queue=api("/admin/opc/applications",{params:{status:"pending",limit:1}}).then(res=>{
        $("#opc-pending").textContent=res.counts.pending || "";
      });
      await Promise.all([loadPeople(),loadLedger(),queue]);
    }
    search.oninput=role.onchange=actorStatus.onchange=drawPeople;
    status.onchange=()=>busy(null,null,loadLedger);
    $("#opc-promoters").onclick=e=>{
      const source=e.target.closest("[data-source]");
      if(source)return promotionDialog(actors.find(p=>p.id===Number(source.dataset.source)),{api,esc,busy,toast});
      const b=e.target.closest("[data-toggle]");
      if(!b)return;
      const actor=actors.find(p=>p.id===Number(b.dataset.toggle));
      if(!confirm(`确认${b.textContent}「${actor.name}」？`))return;
      busy(b,null,async()=>{
        await api("/admin/opc/promoters/"+actor.id,{method:"PATCH",body:{status:actor.status==="ACTIVE"?"INACTIVE":"ACTIVE"}});
        toast("状态已更新");await loadPeople();
      });
    };
    $("#opc-ledgers").onclick=e=>{
      const b=e.target.closest("[data-release]");
      if(!b||!confirm("确认将这笔暂挂分润转为已结算？"))return;
      busy(b,null,async()=>{
        await api(`/admin/opc/ledgers/${b.dataset.release}/release`,{method:"POST"});
        toast("已释放结算");await loadData();
      });
    };
    $("#opc-settle-btn").onclick=e=>{
      if(!confirm("确认按上月成交额核定主理人档位？"))return;
      busy(e.currentTarget,null,async()=>{
        const result=await api("/admin/opc/settle-monthly-tiers",{method:"POST",body:{}});
        toast(`已核定 ${result.count} 位主理人档位`);await loadPeople();
      });
    };
    $("#opc-new-btn").onclick=()=>{
      const dlg=document.querySelector("#dialog");
      dlg.innerHTML=`<form id="opc-create-form">
        <h2>新增推广角色</h2>
        <label>角色类型<select name="type"><option value="OPC_MANAGER">OPC 主理人</option><option value="CHANNEL_CENTER">渠道服务中心</option></select></label>
        <label>名称<input name="name" required maxlength="80" placeholder="请输入名称"></label>
        <label data-center>所属渠道服务中心<select name="channel_center_id"><option value="">暂不关联</option>
          ${actors.filter(p=>p.type==="CHANNEL_CENTER").map(p=>`<option value="${p.id}">${esc(p.name)}（#${p.id}）</option>`).join("")}</select></label>
        <label>关联会员 ID（选填）<input name="user_id" type="number" min="1"></label>
        <label>专属码<input name="invite_code" maxlength="32" placeholder="留空自动生成"></label>
        <p class="error" hidden></p>
        <div class="foot"><button type="button" class="btn">取消</button><button class="btn primary">保存创建</button></div></form>`;
      const form=dlg.querySelector("form");
      form.elements.type.onchange=()=>{form.querySelector("[data-center]").hidden=form.elements.type.value!=="OPC_MANAGER";};
      form.querySelector('[type="button"]').onclick=()=>dlg.close();
      form.onsubmit=e=>{
        e.preventDefault();
        const f=Object.fromEntries(new FormData(form));
        busy(e.submitter,form.querySelector(".error"),async()=>{
          await api("/admin/opc/promoters",{method:"POST",body:{
            type:f.type,name:f.name.trim(),user_id:Number(f.user_id)||null,invite_code:f.invite_code.trim()||null,
            channel_center_id:f.type==="OPC_MANAGER"?Number(f.channel_center_id)||null:null
          }});
          dlg.close();toast("已创建");search.value=role.value=actorStatus.value="";await loadPeople();
        });
      };
      dlg.showModal();
    };
    await loadData();
  };
}
