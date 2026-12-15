async function opcPolicy({main,api,esc,busy,toast,back}) {
  const path="/admin/content/distribution";
  const root=document.createElement("section");
  root.className="op-policy";
  root.innerHTML='<div class="empty">正在读取分润规则…</div>';
  main.replaceChildren(root);
  const $=s=>root.querySelector(s);
  const tierNames=["一档","二档","三档","四档","五档"];
  const pools=[["platform","平台发展池"],["risk","风险保障池"],["pool","渠道池"]];
  const shares=[...pools.slice(0,2),["manager","主理人"],["channel","渠道服务中心"]];
  const number=n=>n.toLocaleString("zh-CN");
  const money=n=>"¥"+(n/100).toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2});
  const version=r=>r===0?"系统默认":"版本 "+r;
  const clock='<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 5v5h5M3 10a9 9 0 1 1 1.5 7M12 7v6l3 2"/></svg>';
  const field=(key,label,val,amount=false,locked=false)=>`<span class="op-field">
    ${amount?"<span>¥</span>":""}<input aria-label="${label}" name="${key}" inputmode="numeric"
      value="${esc(amount?number(val):val)}" ${locked?"readonly":""} autocomplete="off">${amount?"":"<span>%</span>"}</span>`;
  let saved,dirty=false,saving=false;
  try {saved=await api(path);}
  catch(err){if(root.isConnected)root.innerHTML=`<p class="error">${esc(err.message)}</p>`;return;}
  if(!root.isConnected)return;
  const data=saved.content;
  root.innerHTML=`
    <button class="op-back" type="button">←　OPC 主理人与分润</button>
    <header><div class="op-title"><h1>分润比例与档位</h1><span data-version></span></div>
      <div class="op-actions"><button type="button" data-reset hidden>撤销修改</button>
        <button type="button" class="btn" data-history>${clock} 历史版本</button>
        <button type="submit" class="btn primary" data-save form="op-form">保存并发布</button></div>
    </header>
    <p class="error" role="alert" hidden></p>
    <div class="op-layout">
      <form id="op-form" novalidate>
        <section class="op-card op-base">
          <div class="op-heading"><h2>净利润分配</h2><strong data-sum aria-live="polite"></strong></div>
          <div class="op-pools">${pools.map(([key,name])=>`<label><b><i class="op-${key}"></i>${name}</b>${field(key,name,data[key])}</label>`).join("")}</div>
          <div class="op-bar" aria-hidden="true">${pools.map(([k])=>`<i class="op-${k}"></i>`).join("")}</div>
        </section>
        <section class="op-card op-tiers">
          <div class="op-heading"><h2>月成交额档位</h2><span data-check></span></div>
          <p>起算金额逐档递增。主理人和渠道的比例均按订单净利润计算，合计应为 <b data-pool></b>。</p>
          <table><thead><tr><th>档位</th><th>月成交额起点</th><th>主理人</th><th>渠道中心</th><th>合计</th></tr></thead>
          <tbody>${data.tiers.map((t,i)=>`<tr><td><b>${tierNames[i]}</b></td>
            <td>${field("gmv"+i,tierNames[i]+"起算金额（元）",t.min_gmv,true,!i)}</td>
            <td>${field("manager"+i,tierNames[i]+"主理人占比",t.manager)}</td>
            <td>${field("channel"+i,tierNames[i]+"渠道中心占比",t.channel)}</td>
            <td><strong data-total></strong></td></tr>`).join("")}</tbody></table>
          <p data-warning aria-live="polite" hidden></p>
        </section>
        <p class="op-note">发布后仅用于新计提。已核定月份沿用原门槛，历史流水保持不变。</p>
      </form>
      <aside class="op-card op-trial">
        <div class="op-heading"><h2>分润试算</h2><span>仅预览</span></div>
        <div class="op-example">
          <label>订单净利润（元）<span class="op-field"><span>¥</span><input aria-label="试算净利润" inputmode="decimal" value="1000.00"></span></label>
          <label>主理人档位<select aria-label="试算档位">${tierNames.map((name,i)=>`<option value="${i}">${name}</option>`).join("")}</select></label>
        </div>
        <div class="op-result"><div class="op-ring"><div><small>主理人分润</small><b></b></div></div>
          <div class="op-legend">${shares.map(([key,label])=>`<div><i class="op-${key}"></i>${label}<span></span><b></b></div>`).join("")}</div>
          <div class="op-total">合计<b></b></div>
        </div>
        <p class="op-unavailable" hidden></p>
      </aside>
    </div>`;
  const form=$("#op-form"),save=$("[data-save]"),reset=$("[data-reset]"),trial=$(".op-trial");
  const input=k=>form.elements.namedItem(k);
  const rows=[...form.querySelectorAll("tbody tr")];
  const status=(el,text,ok)=>{el.textContent=text;el.classList.toggle("op-bad",!ok);};
  function read(key,amount=false){
    const el=input(key),raw=el.value.trim();
    const val=amount?raw.replaceAll(",",""):raw;
    const valid=/^\d+$/.test(val) && (!amount||/^\d+$|^\d{1,3}(,\d{3})+$/.test(raw)) && Number(val)<=(amount?1e12:100);
    el.setAttribute("aria-invalid",String(!valid));
    return valid?Number(val):null;
  }
  function check(){
    const rates=pools.map(([k])=>read(k)),[platform,risk,pool]=rates;
    const sum=rates.includes(null)?null:platform+risk+pool;
    status($("[data-sum]"),sum===null?"请填写 0 至 100 的整数":sum===100?"✓ 合计 100%":`合计 ${sum}% ，应为 100%`,sum===100);
    $(".op-bar").classList.toggle("op-blank",sum!==100);
    [...$(".op-bar").children].forEach((el,i)=>el.style.width=(sum===100?rates[i]:0)+"%");
    $("[data-pool]").textContent=pool===null?"渠道池占比":pool+"%";
    const warnings=[];
    const tiers=rows.map((tr,i)=>{
      const min_gmv=read("gmv"+i,true),manager=read("manager"+i),channel=read("channel"+i);
      const prev=i?readPrevious(i):null;
      const threshold=min_gmv!==null && (i?prev!==null&&min_gmv>prev:min_gmv===0);
      input("gmv"+i).setAttribute("aria-invalid",String(!threshold));
      const total=manager===null||channel===null?null:manager+channel;
      const ok=total!==null&&total===pool;
      if(!threshold)warnings.push(tierNames[i]+"起算金额须为整数，并高于上一档");
      if(!ok)warnings.push(tierNames[i]+(total===null?"比例须为 0 至 100 的整数":"占比合计应等于渠道池比例"));
      status(tr.querySelector("[data-total]"),total===null?"—":total+"%",ok);
      return {min_gmv,manager,channel};
    });
    status($("[data-check]"),warnings.length?"请核对档位":"✓ 全部匹配",!warnings.length);
    $("[data-warning]").hidden=!warnings.length;
    $("[data-warning]").textContent=warnings[0]||"";
    const draft={platform,risk,pool,tiers};
    const valid=sum===100&&!warnings.length;
    dirty=pools.some(([k])=>draft[k]!==saved.content[k]) ||
      tiers.some((t,i)=>Object.keys(t).some(k=>t[k]!==saved.content.tiers[i][k]));
    reset.hidden=!dirty;
    save.disabled=saving||!valid||!dirty;
    $("[data-version]").textContent=dirty?"未发布修改":version(saved.revision);
    $("[data-version]").classList.toggle("op-dirty",dirty);
    simulate(valid?draft:null);
    return valid?draft:null;
  }
  function readPrevious(i){
    const v=input("gmv"+(i-1)).value.trim().replaceAll(",","");
    return /^\d+$/.test(v)?Number(v):null;
  }
  function simulate(draft){
    const raw=trial.querySelector("input").value.trim();
    const cents=Math.round(Number(raw)*100);
    const good=/^\d+(\.\d{1,2})?$/.test(raw)&&cents>0&&cents<=1e12;
    const msg=$(".op-unavailable");
    trial.querySelector("input").setAttribute("aria-invalid",String(!good));
    msg.hidden=!!draft&&good;
    $(".op-result").hidden=!msg.hidden;
    if(!msg.hidden){
      msg.textContent=good?"请先修正分润比例或档位":"请输入 0.01 元至 100 亿元的金额，最多两位小数";
      return;
    }
    const selected=Number(trial.querySelector("select").value);
    rows.forEach((row,i)=>row.classList.toggle("op-current",i===selected));
    const tier=draft.tiers[selected];
    const rates=[draft.platform,draft.risk,tier.manager,tier.channel];
    // Match the ledger's rounding in cents. The channel receives the residual.
    let left=cents;
    const parts=rates.map((r,i)=>{
      const amount=i===3?left:Math.min(left,Math.round(cents*r/100));
      left-=amount;
      return amount;
    });
    let angle=0;
    const stops=rates.map((r,i)=>{
      const start=angle;
      angle+=r;
      return `var(--op-${shares[i][0]}) ${start}% ${angle}%`;
    });
    $(".op-ring").style.background="conic-gradient("+stops.join(",")+")";
    $(".op-ring b").textContent=money(parts[2]);
    $(".op-ring b").classList.toggle("op-long",money(parts[2]).length>10);
    [...$(".op-legend").children].forEach((el,i)=>{
      el.querySelector("span").textContent=rates[i]+"%";
      el.querySelector("b").textContent=money(parts[i]);
    });
    $(".op-total b").textContent=money(cents);
  }
  function restore(){
    for(const [k] of pools)input(k).value=saved.content[k];
    saved.content.tiers.forEach((t,i)=>{
      input("gmv"+i).value=number(t.min_gmv);
      input("manager"+i).value=t.manager;
      input("channel"+i).value=t.channel;
    });
    $(".error").hidden=true;
    check();
  }
  form.addEventListener("focusin",({target:t})=>{
    if(t.name?.startsWith("gmv")&&!t.readOnly && /^\d{1,3}(,\d{3})+$/.test(t.value))t.value=t.value.replaceAll(",","");
  });
  form.addEventListener("focusout",({target:t})=>{
    if(t.name?.startsWith("gmv")&&/^\d+$/.test(t.value)&&Number(t.value)<=1e12)t.value=number(Number(t.value));
  });
  form.oninput=trial.oninput=check;
  trial.querySelector("select").onchange=check;
  reset.onclick=()=>{if(confirm("撤销本次修改，恢复已发布的比例与档位？"))restore();};
  $(".op-back").onclick=()=>{
    if(!dirty||confirm("本次修改尚未发布，确定离开？"))busy(null,null,back);
  };
  form.onsubmit=async e=>{
    e.preventDefault();
    const content=check();
    if(saving||!dirty||!content)return;
    if(!confirm("确认发布新分润规则？新计提立即生效，历史流水不变。"))return;
    saving=true;
    root.inert=true;
    try{
      const result=await busy(save,$(".error"),()=>api(path,{method:"PUT",body:{revision:saved.revision,content}}));
      if(result&&root.isConnected){saved=result;restore();toast("分润规则已发布");}
    }finally{saving=false;root.inert=false;check();}
  };
  $("[data-history]").onclick=e=>busy(e.currentTarget,null,async()=>{
    const past=await api(path+"/versions");
    if(!root.isConnected)return;
    const dialog=document.querySelector("#dialog");
    dialog.innerHTML=`<form class="op-history" method="dialog"><div class="op-heading"><h2>历史版本</h2><button class="btn small">关闭</button></div>
      ${past.map(({revision,content:c})=>`<details><summary>${version(revision)}　<span>平台 ${c.platform}%　风险 ${c.risk}%　渠道池 ${c.pool}%</span></summary>
      <table><thead><tr><th>档位</th><th>起算金额</th><th>主理人</th><th>渠道中心</th></tr></thead><tbody>
      ${c.tiers.map((t,i)=>`<tr><td>${tierNames[i]}</td><td>¥${number(t.min_gmv)}</td><td>${t.manager}%</td><td>${t.channel}%</td></tr>`).join("")}
      </tbody></table></details>`).join("")||'<p class="hint">尚无历史版本。首次发布后，可在这里查看原规则。</p>'}</form>`;
    dialog.showModal();
  });
  check();
}
