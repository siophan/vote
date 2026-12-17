/* Dedicated operator workspace for the four-period campaign. */
async function yanggePanel({main, api, esc, busy, toast, fmtTime}) {
  const base = "/admin/yangge";
  const dialog = document.querySelector("#dialog");
  const root = document.createElement("section");
  root.className = "yg";
  main.replaceChildren(root);
  const $ = s => root.querySelector(s);
  const status = {pending:"待审核", approved:"已通过", rejected:"已驳回"};
  const tabs = ["专题与赛程", "投稿审核", "预约名单", "榜单与奖励"];
  let tab = 0, selected = 1, filter = "", state = "pending", offset = 0, seq = 0;
  let cfg, info, canEdit, canReview;
  function button(text, action, primary=false) {
    return `<button type="button" class="btn small ${primary?"primary":""}" data-do="${action}">${text}</button>`;
  }
  function field(key, label, value, type="text", required=true) {
    const attr = `name="${key}" ${required?"required":""}`;
    return `<label>${label}${type==="textarea"
      ? `<textarea rows="3" ${attr}>${esc(value)}</textarea>`
      : `<input type="${type}" ${attr} value="${esc(value)}">`}</label>`;
  }
  function edit(title, fields, submit, scope="events", confirmText="保存") {
    dialog.innerHTML = `<form class="yg-form"><h2>${esc(title)}</h2>${fields}<p hidden class="error"></p>
      <div class="foot"><button type="button" class="btn">取消</button><button class="btn primary" type="submit">${confirmText}</button></div></form>`;
    const form = dialog.querySelector("form");
    form.querySelector(".foot button").onclick = () => dialog.close();
    form.querySelectorAll("[name=image],[name=cover]").forEach(el => imagePicker(el,scope,api));
    form.onsubmit = e => {
      e.preventDefault();
      busy(e.submitter, form.querySelector(".error"), async()=>{
        const data = Object.fromEntries(new FormData(form));
        await submit(data);
        dialog.close();
        toast("已保存");
        if(root.isConnected) await refresh();
      });
    };
    dialog.showModal();
  }
  async function save(change) {
    const data = structuredClone(cfg);
    change(data);
    await api(base+"/settings", {method:"PUT",body:data});
  }
  function basics() {
    edit("专题设置", field("title","专题名称",cfg.title)+field("subtitle","副标题",cfg.subtitle)+
      field("venue","启动地点与说明",cfg.venue)+field("start","首日（后续按每期 15 天连续编排）",cfg.periods[0].start,"date")+
      field("rules","计奖说明",cfg.rules,"textarea")+
      `<label><input type="checkbox" name="published" ${cfg.published?"checked":""}> 发布专题</label>
       <label><input type="checkbox" name="hide_legacy_banner" ${cfg.hide_legacy_banner?"checked":""}> 对不支持专题的旧版小程序隐藏秧歌轮播，避免误投常规赛事</label>`,
      ({start,published,hide_legacy_banner,...rest}) => save(data=>{
        Object.assign(data,rest,{published:!!published,hide_legacy_banner:!!hide_legacy_banner});
        const day = n => new Date(Date.parse(start+"T00:00:00Z")+n*86400000).toISOString().slice(0,10);
        data.periods.forEach((p,i)=>{p.start=day(i*15);p.end=day(i*15+14);});
      }));
  }
  function eventEditor(i) {
    const p = cfg.periods[selected-1], item = p.events[i] || {};
    edit(`第${selected}期 · ${i<0?"新增赛事":"编辑赛事"}`,
      field("title","赛事名称",item.title)+
      `<div class="grid2">${field("category","分类",item.category)}${field("label","角标",item.label)}</div>`+
      field("brief","报名页短句",item.brief)+field("summary","中心卡片介绍",item.summary,"textarea")+
      field("description","赛事说明",item.description,"textarea")+
      field("image","赛事卡片和报名背景",item.image,"text",false)+field("cover","详情封面",item.cover,"text",false)+
      `<label><input type="checkbox" name="enabled" ${item.enabled!==false?"checked":""}> 上架赛事</label>`,
      values=>save(data=>{
        const list=data.periods[selected-1].events;
        const record={...values,enabled:!!values.enabled,key:item.key||"entry-"+Date.now()};
        if(i<0) list.push(record); else list[i]=record;
      }));
  }
  function setup() {
    const p = cfg.periods[selected-1];
    return `<div class="yg-slots">${cfg.periods.map(period=>`<button data-period="${period.id}" class="${period.id===selected?"chosen":""}">
      <small>第 ${period.id} 期 · ${info.today<period.start?"未开始":info.today>period.end?"已结束":"进行中"}</small>
      <strong>${esc(period.name)}</strong>${period.start.slice(5)} — ${period.end.slice(5)}
      <small>${period.events.filter(e=>e.enabled).length} 场已上架　${info.reservations[period.id]||0} 人预约</small></button>`).join("")}</div>
      <section class="yg-box"><div class="yg-row"><div><h2>${esc(p.name)}</h2><p class="hint">${esc(p.theme)}</p></div>
      ${canEdit?button("编辑赛期","phase")+button("＋ 新增赛事","new",true):""}</div>
      ${p.events.map((e,i)=>`<article class="yg-row" data-i="${i}">
        ${e.image?`<img src="${esc(adminImageUrl(e.image))}" alt="">`:`<b class="yg-number">0${i+1}</b>`}
        <div><strong>${esc(e.title)}</strong><small>${esc(e.category)} · ${esc(e.label)} · ${e.enabled?"已上架":"已下架"}</small></div>
        ${canEdit?(i?button("上移","up"):"")+button("编辑","edit")+button(e.enabled?"下架":"上架","toggle"):""}
      </article>`).join("")}</section>
      <section class="yg-box"><h2>专题规则</h2><p>${esc(cfg.rules)}</p><small>首页第四张轮播进入。五期赛事和常规赛事保持独立。</small></section>`;
  }
  function review(w, reject) {
    edit(reject?"驳回专题投稿":"审核专题投稿",`<p>${esc(w.name)} · ${esc(w.eventTitle)}</p>`+
      (reject?field("reason","驳回原因（用户可见）","","textarea"):
        field("title","作品名称",w.title)+field("feed_token","视频号播放凭证",w.feed_token)+field("cover","作品封面",w.cover,"text",false)),
      data=>api(base+"/works/"+w.id+"/review",{method:"POST",body:{...data,status:reject?"rejected":"approved"}}),
      "submissions",reject?"确认驳回":"确认通过");
  }
  function award(w) {
    const options = [["stage","赛期阶段奖",cfg.periods[w.period-1]],["final","60天终极大奖",cfg.periods[3]]]
      .filter(([kind,,p])=>info.today>p.end&&!w.awards.some(a=>a.kind===kind));
    if(!options.length) return toast("请在对应赛期或专题结束后发奖，已发的奖项不可重复发放",true);
    edit("发放奖励",`<p>${esc(w.name)} · ${esc(w.title)}（作品 #${w.id}）</p><label>奖励类型<select name="kind">${options.map(([k,n])=>`<option value="${k}">${n}</option>`).join("")}</select></label>`+
      field("title","奖项名称","")+field("flowers","小红花数量（仅登记奖项填 0）",0,"number")+
      '<p class="hint">确认后立即记入会员账本，每件作品每类奖只能发一次。</p>',
      data=>{
        if(!confirm("确认向 "+w.name+" 发放 "+data.title+" 和 "+data.flowers+" 朵小红花？")) throw Error("已取消发放");
        return api(base+"/works/"+w.id+"/award",{method:"POST",body:{...data,flowers:Number(data.flowers)}});
      },"events","发放奖励");
  }
  async function records(el) {
    const ticket=++seq, roster=tab===2, board=tab===3;
    const res=await api(base+(roster?"/reservations":"/works"),{params:{period:filter,board,status:roster?"":board?"approved":state,offset}});
    if(ticket!==seq||!el.isConnected)return;
    const headings=roster?["会员 ID","会员昵称","预约时间"]:board?["名次","作品","作者","有效赞","已发奖励","操作"]:["投稿","作者","视频号","状态","操作"];
    el.innerHTML=`<div class="yg-scroll"><table><thead><tr>${headings.map(x=>`<th>${x}</th>`).join("")}</tr></thead>
      <tbody>${res.items.map((w,i)=>{
        const label=`<td>${esc(w.title)}<small>第${w.period}期 · ${esc(w.eventTitle)} · #${w.id}</small></td><td>${esc(w.name)}<small>ID ${w.user_id}</small></td>`;
        const row=roster?`<td>${w.user_id}</td><td>${esc(w.name)}</td><td>${fmtTime(w.created_at)}</td>`:
          board?`<td>${offset+i+1}</td>${label}<td>${w.score}</td><td>${w.awards.map(a=>esc(a.title)+" · "+a.flowers+"朵").join("<br>")||"—"}</td><td>${info.role==="admin"&&w.enabled&&w.awards.length<2?button("发奖","award"):"—"}</td>`:
          `${label}<td><a href="${esc(w.video_url)}" rel="noreferrer" target="_blank">打开链接 ↗</a><small>${fmtTime(w.created_at)}</small></td><td>${status[w.status]}<small>${esc(w.reason)}</small></td>
          <td>${canReview&&w.status!=="rejected"&&!w.awards.length?button(w.status==="approved"?"编辑":"通过","review",true)+" "+button("驳回","reject"):"—"}</td>`;
        return `<tr data-i="${i}">${row}</tr>`;
      }).join("")}</tbody></table></div>${res.items.length?"":'<p class="yg-empty">暂无符合条件的记录</p>'}
      <div class="yg-pages">${offset?button("上一页","prev"):""} 第 ${offset/30+1} 页 ${res.more?button("下一页","next"):""}</div>`;
    el.onclick=e=>{
      const action=e.target.dataset.do;
      if(!action)return;
      if(["prev","next"].includes(action)){offset+=action==="next"?30:-30;return reload();}
      const w=res.items[e.target.closest("tr").dataset.i];
      if(action==="award")award(w);else review(w,action==="reject");
    };
  }
  function reload() {
    const el=$("#yg-records");
    el.innerHTML='<p class="hint">正在读取…</p>';
    busy(null,null,()=>records(el));
  }
  function draw() {
    root.innerHTML=`<div class="yg-row"><div><h1>${esc(cfg.title)}</h1><small>${esc(cfg.subtitle)} · ${cfg.periods[0].start} — ${cfg.periods[3].end} · 北京时间</small></div>
      <span class="yg-state">${cfg.published?"已发布":"已下线"} · 版本 ${cfg.revision}</span>${canEdit?button("专题设置","settings",true):""}</div>
      <div class="yg-menu">${tabs.map((name,i)=>`<button class="${tab===i?"chosen":""}" data-nav="${i}">${name}${i===1?" ("+(info.counts.pending||0)+")":""}</button>`).join("")}</div>
      ${tab===0?setup():`<div class="yg-box"><div class="yg-row">
        <select aria-label="选择赛期" id="yg-period">${tab===2?"":'<option value="">60 天全部赛期</option>'}${cfg.periods.map(p=>`<option value="${p.id}">第${p.id}期 · ${esc(p.name)}</option>`).join("")}</select>
        ${tab===1?'<select aria-label="审核状态" id="yg-status"><option value="pending">待审核</option><option value="approved">已通过</option><option value="rejected">已驳回</option><option value="">全部</option></select>':""}
        ${tab===3?'<small>按有效点赞排序，同票按投稿顺序。阶段奖、终极奖各限一次。</small>':""}
        ${button("刷新","refresh")}</div><div id="yg-records"></div></div>`}`;
    if(tab){
      const sel=$("#yg-period");sel.value=filter;
      sel.onchange=()=>{filter=sel.value;offset=0;reload();};
      if(tab===1){const status=$("#yg-status");status.value=state;status.onchange=()=>{state=status.value;offset=0;reload();};}
      reload();
    }
  }
  async function refresh(){
    info=await api(base); cfg=info.config;
    canEdit=info.role!=="reviewer";canReview=info.role!=="editor";
    if(root.isConnected)draw();
  }
  root.onclick=e=>{
    const btn=e.target.closest("button");
    if(!btn||btn.closest("#yg-records"))return;
    const {nav,period,do:action}=btn.dataset;
    if(nav!==undefined){tab=Number(nav);offset=0;filter=tab===2?String(selected):"";return draw();}
    if(period){selected=Number(period);return draw();}
    if(action==="refresh")return busy(btn,null,refresh);
    if(action==="settings")return basics();
    const p=cfg.periods[selected-1];
    if(action==="phase")return edit("编辑第"+selected+"期",field("name","赛期名称",p.name)+field("theme","赛期介绍",p.theme),
      data=>save(d=>Object.assign(d.periods[selected-1],data)));
    const i=Number(btn.closest("article")?.dataset.i);
    if(action==="edit"||action==="new")return eventEditor(action==="new"?-1:i);
    if(action==="toggle"||action==="up")busy(btn,null,async()=>{
      await save(d=>{
        const list=d.periods[selected-1].events;
        if(action==="toggle") list[i].enabled=!list[i].enabled;
        else [list[i-1],list[i]]=[list[i],list[i-1]];
      });
      await refresh();
    });
  };
  await refresh();
}
