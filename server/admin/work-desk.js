function createWorkDesk({main, api, esc, busy, toast, copy, pager, fmtTime, safeUrl, showLikes, refreshCounts, reasons, allowed, pageSize}) {
  const titles = {review:"投稿审核", works:"作品管理", ranking:"榜单管理", awards:"获奖管理", stats:"赛事数据统计"};
  const sub = {
    review:"核对投稿内容、视频号和参赛组别。通过后按规则发放小红花。",
    works:"管理展示与推荐。下架保留审核结果和奖励，移入回收站后可以恢复。",
    ranking:"全国与同城榜 · 仅统计公开作品，按有效点赞降序，同赞数按投稿编号升序。排名以当前筛选范围为准。",
    awards:"按作品设置奖项、荣誉证书和奖品，公示后显示在小程序赛事详情。",
    stats:"按赛事汇总，人数在每场内去重。统计包含下架作品，不含回收站。"
  };
  const labels = {all:"全部", pending:"待审核", approved:"已通过", rejected:"已驳回", hidden:"已下架", flag:"异常复核", playback:"播放报错（24小时）",
    online:"公开展示", bin:"回收站", home:"首页推荐", popular:"热门推荐", won:"已设奖", draft:"未公示", published:"公示中", unissued:"待发放", issued:"已发放"};
  const commands = {show:"上架",hide:"下架",recycle:"移入回收站",restore:"恢复",home:"首页推荐",unhome:"取消首页推荐",
    popular:"热门推荐",unpopular:"取消热门推荐",broken:"标记播放异常",fixed:"解除播放异常",tag:"设置分类"};
  const option = (key,title) => `<option value="${esc(key)}">${esc(title)}</option>`;
  const btn = (act,label,type="") => `<button type="button" class="btn small ${type}" data-act="${act}">${label}</button>`;
  const chip = (t, cls="")=>`<span class="wd-chip ${cls}">${esc(t)}</span>`;
  const state = w => w.recycled ? "回收站" : w.hidden ? "已下架" : !w.current ? "历史赛事" : w.frozen ? "账号不可用" : w.online ? "公开展示" : "未展示";
  const flags = w => [
    w.risk && chip("风控复核","warn"), w.broken && chip("播放异常","warn"), w.test && chip("测试标记","warn"),
    w.homepage && chip("首页"), w.popular && chip("热门"), w.tag && chip(w.tag)
  ].filter(Boolean).join("");
  const previewCover = id => api("/admin/work-desk/"+id+"/cover");
  const thumb = w => {
    if (w.member_cover) return '<span class="wd-cover"><img data-member-cover="'+w.id+'" alt="作品封面"></span>';
    const image = safeUrl(w.cover || w.fallback);
    return `<span class="wd-cover">${image?`<img src="${esc(image)}" loading="lazy" alt="作品封面">`:""}${!w.cover?`<i>${image?"赛事图":"无封面"}</i>`:""}</span>`;
  };
  const awardTag = p => !p ? "未设奖" : !p.published_at ? "未公示" : p.issued_at ? "已发放" : p.prize ? "待发放" : "公示中";
  const idRef = w=>({id:w.id,revision:w.revision});
  function playbackSection(reports) {
    if (!reports?.length) return "";
    const env = {release:"正式版",trial:"体验版",develop:"开发版",unknown:"版本未知"};
    const os = {ios:"iOS",android:"Android",ohos:"鸿蒙",windows:"Windows",mac:"macOS",devtools:"开发者工具",other:"其他平台"};
    return `<section class="wd-group"><h3>播放异常记录</h3>
      <p class="hint">按小程序环境和设备平台保留最近一次上报，仅供排查。</p>
      ${reports.map(r=>{
        const reason = r.code==="missing_token"?"缺少播放凭证":r.code==="unknown"?"播放器未返回错误码":"微信错误码 "+r.code;
        const versions = [env[r.environment],r.app_version,os[r.platform],r.wechat_version && "微信 "+r.wechat_version];
        return `<div class="wd-history"><b>${esc(reason)}</b>
          <small>${fmtTime(r.at)} · ${esc(versions.filter(Boolean).join(" · "))}</small></div>`;
      }).join("")}</section>`;
  }
  return async function render(view) {
    const root = document.createElement("section");
    root.className = "wd";
    main.replaceChildren(root);
    const isStats=view==="stats", isRank=view==="ranking", isAward=view==="awards", isWorks=view==="works";
    const tabs = isAward ? ["all","won","draft","published","unissued","issued"] : isWorks ?
      ["all","online","hidden","home","popular","flag","playback","bin"] : ["all","pending","approved","rejected","flag","playback"];
    let status = view==="review"?"pending":"all", page=1, items=[], ticket=0, query={};
    const $=key=>root.querySelector(key);
    const select=(key,label,values="")=>`<select aria-label="${label}" name="${key}">${option("",label)}${values}</select>`;
    root.innerHTML=`<div class="page-head"><div><h1>${titles[view]}</h1><p class="hint">${sub[view]}</p></div>
      <button class="btn" id="wd-export" disabled>↓ 导出${isStats?"作品明细":""} Excel</button></div>
      <div class="wd-metrics" id="wd-metrics"></div>
      <div class="wd-box"><form class="wd-filter">
      ${select("scope","全部范围",option("current","现行目录")+option("regular","常规赛事")+(!isRank?option("history","历史赛事"):""))}
      ${select("season","全部赛期")}${select("event","全部赛事")}${select("group","全部组别")}
      ${select("mode","投稿方式",option("link","链接投稿")+option("platform_find","平台代找"))}
      <input type="search" name="q" placeholder="标题、作者、视频号或编号" aria-label="关键词">
      <button class="btn primary">查询</button><button type="reset" class="wd-link">重置</button>
      <div class="wd-more">${select("tag","作品分类")}${select("marker","全部标记",option("test","有测试标记")+option("other","无测试标记"))}<input name="city" placeholder="城市，留空全国" aria-label="城市">
      <label>投稿时间 <input type="date" name="start" aria-label="开始日期"> 至 <input type="date" name="end" aria-label="结束日期"></label></div>
      </form>
      <div id="wd-batch" hidden></div>
      <div id="wd-grid" class="wd-grid"><p class="empty">加载中…</p></div></div><div id="wd-page"></div>`;
    const form=$("form"), fields=form.elements, grid=$("#wd-grid"), metrics=$("#wd-metrics"), batch=$("#wd-batch");
    let opts=await api("/admin/work-desk/options");
    if(!root.isConnected)return;
    fields.season.innerHTML+=opts.seasons.map(s=>option(s.id,s.title)).join("");
    fields.tag.innerHTML+=opts.tags.map(t=>option(t,t)).join("");
    if(isAward || isRank) fields.scope.value="current";
    function groups(){
      const event=opts.events.find(e=>e.id===Number(fields.event.value));
      const values=event?event.groups:[...new Set([...opts.groups, ...opts.events.flatMap(e=>e.groups)])];
      fields.group.innerHTML=option("","全部组别")+values.filter(Boolean).map(g=>option(g,g)).join("");
    }
    function events(){
      const scope=fields.scope.value;
      fields.season.disabled=scope==="regular";
      if(fields.season.disabled)fields.season.value="";
      const options=opts.events.filter(e=>(!fields.season.value||Number(fields.season.value)===e.season) &&
        (!scope || (scope==="regular"?e.regular:scope==="current"?e.current:!e.current)));
      fields.event.innerHTML=option("","全部赛事")+options.map(e=>option(e.id,(e.current?"":"[历史] ")+e.title+" #"+e.id)).join("");
      groups();
    }
    function capture(){
      query=Object.fromEntries([...new FormData(form)].filter(([,v])=>v));
      query.view=view;
    }
    function filter(){capture();page=1;load();}
    fields.scope.onchange=fields.season.onchange=()=>{events();filter();};
    fields.event.onchange=()=>{groups();filter();};
    for(const k of ["mode","group","tag","marker"])fields[k].onchange=filter;
    form.onsubmit=e=>{e.preventDefault();filter();};
    form.onreset=()=>queueMicrotask(()=>{status=view==="review"?"pending":"all";if(isRank||isAward)fields.scope.value="current";events();filter();});
    $("#wd-export").onclick=e=>busy(e.target,null,async()=>{
      const blob=await api("/admin/work-desk/export",{params:{...query,status}});
      const href=URL.createObjectURL(blob),link=document.createElement("a");
      link.href=href;link.download=titles[view]+"-"+labels[status]+".xlsx";link.click();
      setTimeout(()=>URL.revokeObjectURL(href),5000);
    });
    metrics.onclick=e=>{
      const b=e.target.closest("[data-status]");
      if(b){status=b.dataset.status;page=1;load();}
    };
    function table(head, rows){
      grid.innerHTML=`<table><thead><tr>${head.map(h=>`<th>${h}</th>`).join("")}</tr></thead>
        <tbody>${rows}</tbody></table>`;
      grid.querySelectorAll("img").forEach(img=>{img.onerror=()=>{img.parentElement.textContent="图失效";};});
    }
    function drawStats(rows){
      const sums=Object.fromEntries(["total","approved","online","likes","visits","awards"].map(k=>[k,rows.reduce((n,r)=>n+r[k],0)]));
      metrics.innerHTML=Object.keys(sums).map((k,i)=>`<div>${["投稿","通过","公开","有效赞","分享访问","获奖记录"][i]}<strong>${sums[k]}</strong></div>`).join("");
      table(["赛期 / 赛事","投稿","参赛作者","待审","通过","驳回","公开","有效赞","分享访问","获奖","已发放"],
        rows.map(r=>`<tr><td><b>${esc(r.title)}</b><small>${esc(r.is_regular?"常规赛事":r.period||"未关联赛期")} · #${r.event_id}</small></td>
        ${["total","authors","pending","approved","rejected","online","likes","visits","awards","issued"].map(k=>`<td>${r[k]}</td>`).join("")}</tr>`).join(""));
    }
    function drawList(data){
      items=data.items;
      if(!isRank)metrics.innerHTML=tabs.map(t=>`<button data-status="${t}" aria-pressed="${t===status}">${labels[t]}<strong>${data.counts[t]}</strong></button>`).join("");
      const cols=[...(isWorks?['<input type="checkbox" id="wd-all" aria-label="全选本页">']:[]),...(isRank?["排名"]:[]),
        "作品","赛期 / 赛事","作者 / 投稿方式","有效赞 / 分享访问",isAward?"奖项 / 发放":"状态","投稿时间","操作"];
      table(cols,items.map((w,i)=>`<tr data-id="${w.id}">
        ${isWorks?`<td><input type="checkbox" value="${w.id}" aria-label="选择作品${w.id}"></td>`:""}
        ${isRank?`<td><b class="wd-rank">${(page-1)*pageSize+i+1}</b></td>`:""}
        <td><button class="wd-work" data-act="detail">${thumb(w)}<span><b>${esc(w.title)}</b><small>#${w.id} ${flags(w)}</small></span></button></td>
        <td>${esc(w.event_title)}<small>${esc(w.season)} · ${esc(w.entry_group)}</small></td>
        <td>${esc(w.nickname)}<small>${w.submit_mode==="link"?"链接投稿":"平台代找 · "+esc(w.finder_nickname)} ${esc(w.city)}</small></td>
        <td>${w.likes}　/　${w.visits}</td>
        <td>${isAward?esc(w.award?.name||"—")+chip(awardTag(w.award)):chip(labels[w.status],w.status==="approved"?"":w.status==="pending"?"wait":"warn")}<small>${state(w)}</small></td>
        <td>${fmtTime(w.created_at).split(" ").join("<br>")}</td>
        <td><button class="wd-link" data-act="detail">${isAward?"管理奖项":view==="review"&&w.status==="pending"?"审核":isWorks?"管理":"查看"} ›</button></td>
        </tr>`).join(""));
      grid.querySelectorAll("img[data-member-cover]").forEach(async img=>{
        try {
          const blob=await previewCover(img.dataset.memberCover);
          if(!img.isConnected)return;
          const src=URL.createObjectURL(blob);
          img.onload=img.onerror=()=>URL.revokeObjectURL(src);
          img.src=src;
        } catch { img.alt="封面加载失败"; }
      });
      $("#wd-page").replaceChildren(data.total>pageSize?pager(page,data.total,p=>{page=p;load();}):"");
    }
    async function load(){
      const t=++ticket;
      batch.hidden=true;grid.innerHTML='<p class="empty">正在加载…</p>';$("#wd-page").replaceChildren();
      const data=await busy(null,null,()=>api(isStats?"/admin/event-stats":"/admin/work-desk",{params:{...query,status,page,page_size:pageSize}}));
      if(t!==ticket||!root.isConnected)return;
      if(!data){grid.innerHTML='<p class="empty">加载失败，请重新查询</p>';return;}
      $("#wd-export").disabled=false;
      if(!isStats&&page>1&&!data.items.length){page--;return load();}
      if(isStats)drawStats(data);else drawList(data);
      if(!(isStats?data.length:data.total))grid.innerHTML=`<div class="wd-empty"><b>${isRank?"暂无公开作品":status==="pending"?"暂无待审核投稿":"暂无符合条件的记录"}</b><small>${isRank?"作品通过审核且所属赛事在现行目录中才可上榜。":"可切换筛选条件或点击重置。"}</small></div>`;
    }
    const picked=()=>[...grid.querySelectorAll("tbody input:checked")].map(el=>items.find(w=>w.id===Number(el.value)));
    grid.onchange=e=>{
      if(e.target.id==="wd-all")grid.querySelectorAll("tbody input").forEach(box=>box.checked=e.target.checked);
      const n=picked().length;
      $("#wd-all").checked=n===items.length;$("#wd-all").indeterminate=!!n&&n<items.length;
      batch.hidden=!n;
      batch.innerHTML=`<b>本页已选 ${n} 条</b> ${(status==="bin"?["restore"]:["show","hide","tag","home","popular","recycle"]).map(k=>btn(k,commands[k])).join("")}`;
    };
    batch.onclick=e=>{if(e.target.dataset.act)update(e.target,picked());};
    grid.onclick=e=>{
      const action=e.target.closest("[data-act]");
      if(action)busy(action,null,()=>openWork(Number(action.closest("tr").dataset.id)));
    };
    async function update(button, selected, dlg){
      const action=button.dataset.act;
      const hint={recycle:"保留历史和奖励，撤下公示。恢复后已审核作品需手动上架。",hide:"保留审核和小红花，取消推荐并撤下公示。",restore:"已通过的作品恢复后需手动上架。"};
      let note="";
      if(action==="tag"||action==="broken"){
        note=prompt(action==="tag"?"分类名称（40 字以内，留空清除，不改变参赛归属）":"播放异常说明",action==="tag"&&selected.length===1?selected[0].tag:"");
        if(note===null)return;
      }else if(!confirm(`确认对 ${selected.length} 条作品执行「${commands[action]}」？${hint[action]||""}`))return;
      await busy(button,dlg?.querySelector(".error"),async()=>{
        await api("/admin/works/batch",{method:"POST",body:{items:selected.map(idRef),action,note}});
        if(action==="tag"&&note.trim()&&!opts.tags.includes(note.trim())){opts.tags.push(note.trim());fields.tag.add(new Option(note.trim(),note.trim()));}
        dlg?.close();toast("已"+commands[action]);load();refreshCounts();
      });
    }
    function awardForm(w){
      const p=w.award, locked=p?.issued_at||p?.published_at;
      return `<section class="wd-group"><h3>奖项与荣誉证书　${chip(awardTag(p))}</h3>
        <fieldset ${locked||!w.online?"disabled":""}>
          <label>奖项名称<input name="award" maxlength="60" value="${esc(p?.name)}" placeholder="如 一等奖"></label>
          <label>证书名称<input name="certificate" maxlength="120" value="${esc(p?.certificate)}" placeholder="选填，公示时生成证书编号"></label>
          <label>奖品<input name="prize" maxlength="120" value="${esc(p?.prize)}" placeholder="填写奖品及数量，无实物可留空"></label>
        </fieldset>
        ${!w.online?'<p class="hint">作品当前不公开，不能设奖或发放。</p>':""}
        ${p?.published_at?`<p>公示于 ${fmtTime(p.published_at)} ${p.certificate?" · "+esc(p.number):""}</p>`:""}
        <div class="actions">
          ${!locked&&w.online?btn("save","保存奖项","primary"):""}
          ${p&&!locked?btn("remove","删除草稿","danger"):""}
          ${p?.published_at?btn("withdraw","撤下公示"):p&&w.online?btn("publish","发布公示","primary"):""}
        </div>
        ${p?.issued_at?`<p>已发放 · ${fmtTime(p.issued_at)}<br>${esc(w.receipt)}</p>`:p?.published_at&&p.prize&&w.online?
        `<label>实际发放凭证（内部可见）<input name="receipt" maxlength="200" placeholder="物流单号或签收记录"></label>
        <p class="hint">仅登记已实际发放的奖品，不会创建订单、扣库存或转账。</p>${btn("issue","登记已发放")}`:""}
      </section>`;
    }
    async function openWork(key){
      const w=await api("/admin/work-desk/"+key);
      const coverBlob=w.member_cover ? await previewCover(key).catch(()=>null) : null;
      if(!root.isConnected)return;
      const dlg=document.createElement("dialog");
      dlg.className="wd-drawer";
      root.append(dlg);dlg.addEventListener("close",()=>dlg.remove(),{once:true});
      const review=view==="review", editing=(review||isWorks)&&!w.recycled;
      const video=safeUrl(w.video_url), p=w.award;
      const actions=w.recycled?["restore"]:[
        ...(w.status==="approved"?[w.hidden?"show":"hide"]:[]),
        ...(w.online?[w.homepage?"unhome":"home",w.popular?"unpopular":"popular"]:[]),
        w.broken?"fixed":"broken","tag","recycle"
      ];
      const ledger=`<section class="wd-group"><h3>操作记录</h3>
        ${[...w.history].reverse().map(h=>`<div class="wd-history"><small>${fmtTime(h.at)}　${esc(h.actor)}</small><b>${esc(h.action)}</b> ${esc(h.note)}</div>`).join("")||
        `<p class="hint">${w.reviewed_at?"上次审核 "+fmtTime(w.reviewed_at)+"，早期记录未保存操作人。":"暂无操作记录"}</p>`}
      </section>`;
      dlg.innerHTML=`<div class="wd-dhead"><div><small>${titles[view]}　/　作品 #${key}</small><h2>${esc(w.title)}</h2></div>${btn("close","关闭")}</div>
        <form autocomplete="off">
          <div class="error" role="alert" hidden></div>
          <div class="wd-intro">${thumb(w)}<div><b>${esc(w.nickname)}　</b> ${chip(labels[w.status])} ${chip(state(w))} ${flags(w)}
          <small>会员 #${w.author_id}　${esc(w.city)}　${fmtTime(w.created_at)}</small>
          <div>${esc(w.season)} / ${esc(w.event_title)} / ${esc(w.entry_group)}</div></div></div>
          <div class="wd-info">有效赞 ${w.likes}　分享访问 ${w.visits}　互动奖励 ${w.interaction} 朵　投稿奖励${w.upload_rewarded?"已发":"未发"}
            ${allowed("submissions")&&w.status==="approved"?btn("likes","查看点赞明细"):""}</div>
          ${w.reject_reason?`<div class="wd-alert">驳回原因 · ${esc(w.reject_reason)}</div>`:""}
          ${playbackSection(w.playback_errors)}
          ${isAward?awardForm(w):""}
          ${isWorks?`<section class="wd-group"><h3>展示与分类</h3><div class="actions">${actions.map(k=>btn(k,commands[k],k==="recycle"?"danger":"")).join("")}</div></section>`:""}
          <section class="wd-group"><h3>${w.submit_mode==="platform_find"?"平台代找 · 视频号昵称　"+esc(w.finder_nickname):"视频号链接"}</h3>
          <div class="wd-video"><div class="wd-qr"></div><div>
          ${video?`<p class="hint">微信扫码核对原视频</p><a href="${esc(video)}" target="_blank" rel="noreferrer">打开视频链接 ↗</a> ${btn("copy","复制链接")}`:w.is_demo?"测试作品 · 仅供预览，未绑定真实视频。":"请按视频号昵称检索原作，找到后补录链接。"}
          <p class="hint">${w.has_token?"已填写播放凭证":"缺少播放凭证"} · ${w.cover?"独立封面":"暂无独立封面"}</p></div></div>
          ${w.description?`<p>${esc(w.description)}</p>`:""}</section>
          ${editing?`<section class="wd-group">
            <h3>${isWorks?"作品信息":"审核资料"}</h3>
            ${isWorks?`<label>作品标题<input name="title" maxlength="100" value="${esc(w.title)}"></label>
            <label>作品描述<textarea name="description" maxlength="2000" rows="3">${esc(w.description)}</textarea></label>
            <label>参赛组别<select name="entry_group">${[...new Set([w.entry_group,...w.groups])].filter(Boolean).map(g=>option(g,g)).join("")}</select></label>`:""}
            <label>视频号链接<input name="video_url" maxlength="1000" value="${esc(w.video_url)}" placeholder="粘贴微信视频号分享链接"></label>
            <label>播放凭证（通过时必填）<input name="feed_token" maxlength="1000" value="${esc(w.feed_token)}" placeholder="在微信视频号选择「在小程序中引用该视频」复制"></label>
            <label>作品独立封面<input name="cover_url" maxlength="500" value="${esc(w.cover_ref)}"></label>
            ${btn("edit",isWorks?"保存作品信息":"保存视频资料",isWorks?"primary":"")}</section>`:""}
          ${review?`<section class="wd-group"><h3>审核意见</h3>
            <label>驳回原因（作者可见）<input name="reason" maxlength="200"></label>
            <div class="actions">${reasons.map(r=>btn("reason",esc(r))).join("")}</div>
            <div class="actions">${w.status!=="approved"?btn("approve",w.status==="rejected"?"重新审核通过":"审核通过","primary"):""}
            ${w.status!=="rejected"?btn("reject",w.status==="approved"?"撤回并驳回":"驳回","danger"):""}</div></section>`:""}
          ${ledger}</form>`;
      const f=dlg.querySelector("form"), err=dlg.querySelector(".error");
      f.onsubmit=e=>e.preventDefault();
      const localCover=coverBlob ? URL.createObjectURL(coverBlob) : "";
      if(localCover){
        dlg.addEventListener("close",()=>URL.revokeObjectURL(localCover),{once:true});
        dlg.querySelector("img[data-member-cover]").src=localCover;
      }else if(w.member_cover){
        dlg.querySelector("img[data-member-cover]").alt="封面加载失败";
      }
      if(editing)imagePicker(f.elements.cover_url,"submissions",api,
        value=>w.member_cover && value===w.cover_ref ? localCover : adminImageUrl(value));
      if(video){
        try{dlg.querySelector(".wd-qr").append(workQR(video));}
        catch{dlg.querySelector(".wd-qr").textContent="请打开原链接";}
      }
      const val=k=>f.elements.namedItem(k)?.value.trim()||"";
      dlg.onclick=e=>{
        const b=e.target.closest("button[data-act]");
        if(!b)return;
        const k=b.dataset.act;
        if(k==="close")return dlg.close();
        if(k==="reason"){f.elements.reason.value=b.textContent;return;}
        if(k==="copy")return copy(w.video_url);
        if(k==="likes"){dlg.close();showLikes(w,load);return;}
        if(Object.hasOwn(commands,k))return update(b,[w],dlg);
        busy(b,err,async()=>{
          const body={revision:w.revision};
          let path="/admin/submissions/"+key,method="POST";
          if(["approve","edit","reject"].includes(k)){
            if(k==="reject"){
              if(!val("reason"))throw Error("请填写驳回原因");
              if(w.status==="approved"&&!confirm("撤回将取消展示、撤下公示并按规则追回投稿奖励。确定继续？"))return;
              body.reason=val("reason");
            }else{
              if(!f.reportValidity())return;
              Object.assign(body,{cover_url:val("cover_url"),feed_token:val("feed_token"),video_url:val("video_url")});
              if((k==="approve"||w.status==="approved")&&!body.feed_token)throw Error("请填写播放凭证");
              if(k==="approve"&&!body.video_url&&!confirm("未补录视频链接，播放异常时无法跳转原视频。仍要通过？"))return;
            }
            if(k==="edit"){
              method="PATCH";
              if(isWorks){
                path="/admin/works/"+key;
                Object.assign(body,{title:val("title"),description:val("description")});
                if(val("entry_group")!==w.entry_group)body.entry_group=val("entry_group");
              }
            }else{path+="/review";body.action=k;}
          }else{
            path="/admin/awards/"+key;
            Object.assign(body,{action:k,name:val("award"),certificate:val("certificate"),prize:val("prize"),receipt:val("receipt")});
            if(k==="publish"&&[body.name,body.certificate,body.prize].join("\n")!==[p.name,p.certificate,p.prize].join("\n"))throw Error("请先保存改动，再发布公示");
            if(k==="issue"&&!body.receipt)throw Error("请填写实际发放凭证");
            if(k!=="save"&&!confirm("确认"+b.textContent+"？"))return;
          }
          await api(path,{method,body});
          dlg.close();toast("操作成功");await load();refreshCounts();
          if(root.isConnected && ["save","publish","withdraw","issue"].includes(k))await openWork(key);
        });
      };
      dlg.showModal();
    }
    events();capture();await load();
  };
}
