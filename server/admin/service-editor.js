function serviceEditor({main,api,esc,busy,toast,beijingIso,beijingLocal}) {
  const kinds={
    academy:["杏林学堂","课程","管理讲师、视频与领衔课程"],
    diet:["药膳食养","药膳","管理食养视频、菜品介绍与特色标签"],
    retreat:["康养游学","团期","管理基地、出行时间、价格与名额"],
    bookings:["游学报名管理","报名","查看报名意向和同行人数，取消后释放相应名额"]
  };
  const time=v=>v?beijingLocal(v).replace("T"," "):"";
  const fee=v=>v?"¥"+(v/100).toFixed(2)+" / 人":"价格待定";
  const past=v=>v&&Date.parse(v)<=Date.now();
  const ended=c=>c.state==="ended"||past(c.ends_at);
  const departed=c=>past(c.starts_at);
  const plan=c=>[time(c.starts_at),time(c.ends_at)].filter(Boolean).join(" — ") || "团期待定";
  const chip=(label,style="")=>`<span class="sv-pill ${style}">${esc(label)}</span>`;
  let chosen="";
  return async function render(kind){
    const [title,unit,intro]=kinds[kind], booking=kind==="bookings", trip=kind==="retreat";
    const root=document.createElement("section");
    root.className="sv";
    main.replaceChildren(root);
    const $=s=>root.querySelector(s);
    root.innerHTML=`<header class="page-head"><div><h1>${title}</h1><p class="hint">${intro}</p></div>
      <div class="actions">${trip?'<a class="btn" href="#bookings">查看报名</a>':""}
      ${booking?'<a class="btn" href="#retreat">管理团期</a>':'<button class="btn primary" data-add>＋ 新增'+unit+'</button>'}</div></header>
      <div class="sv-box"><div class="sv-tools"><div data-filter></div>
        <input type="search" aria-label="搜索" placeholder="${booking?"搜索报名人、会员 ID 或城市":trip?"搜索基地、地点或标签":kind==="academy"?"搜索课程或讲师":"搜索药膳或标签"}"></div>
        <div class="sv-data"><p class="empty">正在加载…</p></div>
      </div>`;
    const filter=$("[data-filter]"),query=$("input"),list=$(".sv-data");
    let rows=[],records=[],state="all",selected=booking?chosen:"";
    chosen="";
    const add=$("[data-add]");
    if(add)add.onclick=()=>editor(kind,null,load);
    async function load(){
      if(!root.isConnected)return;
      const data=await busy(null,null,()=>Promise.all([
        api("/admin/services",{params:{kind:booking?"retreat":kind}}),
        booking?api("/admin/services/retreat-bookings"):Promise.resolve([]),
        booking?api("/admin/services",{params:{kind:"trip"}}):Promise.resolve([])
      ]));
      if(!root.isConnected)return;
      if(!data){list.innerHTML='<p class="empty">加载失败，请刷新重试</p>';return;}
      // Legacy 康养旅游 (trip) routes only appear here, so their remaining sign-ups can still be cancelled.
      [rows,records]=[data[0].concat(data[2].filter(r=>data[1].some(b=>b.item_id===r.id))),data[1]];
      if(booking){
        filter.innerHTML=`<select aria-label="选择游学团期"><option value="">全部团期</option>${rows.map(r=>`<option value="${r.id}">${esc(r.title)}${r.kind==="trip"?"（旧线路）":""} · ${plan(r.content)}${r.active?"":"（已下架）"}</option>`).join("")}</select>`;
        const select=filter.querySelector("select");
        select.value=selected;
        select.onchange=()=>{selected=select.value;draw();};
      }else{
        const active=rows.filter(r=>r.active).length;
        filter.innerHTML=[["all","全部",rows.length],["online","已发布",active],["offline","已下架",rows.length-active]].map(([v,l,n])=>`<button data-state="${v}" aria-pressed="${v===state}">${l} <b>${n}</b></button>`).join("");
        filter.onclick=e=>{
          const b=e.target.closest("button");
          if(!b)return;
          state=b.dataset.state;
          for(const el of filter.children)el.setAttribute("aria-pressed",el===b);
          draw();
        };
      }
      draw();
    }
    function draw(){
      const term=query.value.trim().toLowerCase();
      const match=(...values)=>values.join(" ").toLowerCase().includes(term);
      if(booking){
        const trips=new Map(rows.map(r=>[r.id,r]));
        const visible=records.filter(b=>(!selected||b.item_id===+selected)&&match(b.nickname,b.user_id,b.city,trips.get(b.item_id)?.title));
        const total=visible.reduce((n,b)=>n+b.party_size,0);
        list.innerHTML=`<div class="sv-sum">共 <b>${visible.length}</b> 笔报名　同行合计 <b>${total}</b> 人</div>`+
          (visible.length?`<div class="sv-scroll"><table><thead><tr><th>报名人</th><th>游学基地 / 团期</th><th>同行人数</th><th>报名时间（北京）</th><th>操作</th></tr></thead><tbody>${visible.map(b=>{
            const t=trips.get(b.item_id);
            return `<tr><td>${esc(b.nickname)}<small>ID ${b.user_id} · ${esc(b.city||"未填城市")}</small></td>
              <td>${esc(t?.title)} ${t&&!t.active?chip("已下架"):""}<small>${t?plan(t.content):""}</small></td><td>${b.party_size} 人</td><td>${time(b.created_at)}</td>
              <td><button class="btn small danger" data-cancel="${b.user_id}" data-id="${b.item_id}">取消报名</button></td></tr>`;
          }).join("")}</tbody></table></div>`:`<p class="empty">${term?"未找到对应报名":"暂无报名记录，小程序提交报名意向后会在这里显示。"}</p>`);
        return;
      }
      const lead=kind==="academy"&&(rows.find(r=>r.active&&r.content.featured)||rows.find(r=>r.active));
      const visible=rows.filter(r=>(state==="all"||r.active===(state==="online"))&&match(r.title,r.content.instructor,r.content.location,...(r.content.tags||[])));
      list.innerHTML=visible.map(r=>{
        const c=r.content,img=adminImageUrl(r.preview_image), status=trip?
          (ended(c)?"已结束":departed(c)?"已出发，停止报名":c.capacity&&r.booked>=c.capacity?"已满员":"报名开放"):(c.video_url?"视频已配置":"未配置视频");
        const detail=trip?[c.location,plan(c)]:kind==="academy"?[c.instructor,c.summary]:[c.summary,(c.tags||[]).join(" · ")];
        return `<article class="sv-row" data-id="${r.id}">
          <div class="sv-thumb">${img?`<img alt="" src="${esc(img)}">`:"暂无封面"}${!trip&&c.duration?`<span>${esc(c.duration)}</span>`:""}</div>
          <div class="sv-name"><h3>${esc(r.title)} ${lead===r?chip("领衔课程","gold"):trip&&c.category_label?chip(c.category_label):""}</h3>
          ${detail.filter(Boolean).map(t=>`<small>${esc(t)}</small>`).join("")}</div>
          <div class="sv-meta">${trip?`<b>${fee(c.price_cents)}</b><small>已报 ${r.booked} 人 · ${c.capacity?"限 "+c.capacity+" 人":"不限人数"}</small>`:""}<small>排序 ${r.sort_order}</small></div>
          <div>${chip(r.active?"已发布":"已下架",r.active?"ok":"")}<small class="${!trip&&!c.video_url?"sv-alert":""}">${r.active||!trip?status:"暂停展示"}</small></div>
          <div class="sv-actions">${trip?'<button class="btn small" data-act="book">报名</button>':""}
          <button class="btn small" data-act="edit">编辑</button><button class="btn small" data-act="toggle">${r.active?"下架":"发布"}</button></div>
          </article>`;
      }).join("")||'<p class="empty">暂无符合条件的记录</p>';
    }
    query.oninput=draw;
    list.onclick=e=>{
      const b=e.target.closest("button");
      if(!b)return;
      const id=Number(b.closest("[data-id]").dataset.id), row=rows.find(r=>r.id===id);
      if(!row)return;
      if(b.dataset.cancel){
        const user=Number(b.dataset.cancel),reg=records.find(x=>x.item_id===id&&x.user_id===user);
        if(!confirm(`确认取消${reg.nickname}在「${row.title}」的 ${reg.party_size} 人报名？名额将立即释放。`))return;
        return busy(b,null,async()=>{await api(`/admin/services/${id}/bookings/${user}`,{method:"DELETE"});toast("已取消报名");await load();});
      }
      if(b.dataset.act==="book"){chosen=String(id);location.hash="bookings";return;}
      if(b.dataset.act==="edit")return editor(kind,row,load);
      if(!confirm(`确认${row.active?"下架":"发布"}「${row.title}」？`))return;
      busy(b,null,async()=>{await api(`/admin/services/${id}/publication`,{method:"PATCH",body:{active:!row.active}});toast(row.active?"已下架":"已发布");await load();});
    };
    await load();
  };

  function editor(kind,row,refresh){
    const dlg=document.querySelector("#dialog"),c=row?.content||{},trip=kind==="retreat",course=kind==="academy";
    const [,unit]=kinds[kind],fields=[];
    function input(key,label,max,extra="",value=c[key]){
      fields.push(key);
      return `<label>${label}<input name="${key}" maxlength="${max}" ${extra} value="${esc(value)}"></label>`;
    }
    const pair=(a,b)=>`<div class="grid2">${a}${b}</div>`;
    dlg.innerHTML=`<form class="sv-form"><h2>${row?"编辑":"新增"}${unit}</h2>
      <label>${trip?"基地":unit}名称<input name="title" maxlength="100" required value="${esc(row?.title)}"></label>
      ${input("image",unit+"封面",500)}
      ${trip?pair(input("location","所在地",80),input("category_label","基地类型",40)):""}
      ${course?pair(input("instructor","讲师及职称",80),input("instructor_badge","讲师角标",8)):""}
      ${course?pair(input("badge","领衔标签",40),'<label class="sv-feature"><input type="checkbox" name="featured" '+(c.featured?"checked":"")+'> 设为领衔课程</label>')+'<small>多门领衔课程按排序取第一门，未设置时使用首门已发布课程。</small>':""}
      ${input("summary",unit+"简介",250)}
      ${!course?input("tags","特色标签（用 / 分隔，最多 10 个）",400,"",(c.tags||[]).join(" / ")):""}
      <label>${trip?"行程介绍":course?"课程内容":"食养介绍及做法"}<textarea name="body" rows="4" maxlength="6000">${esc(c.body)}</textarea></label>
      ${trip?
        pair(input("starts_at","出发时间（北京）",32,'type="datetime-local"',time(c.starts_at).replace(" ","T")),input("ends_at","结束时间（北京）",32,'type="datetime-local"',time(c.ends_at).replace(" ","T")))+
        pair(input("price_cents","每人费用（元）",14,'type="number" step="0.01" min="0" max="99999999"',(c.price_cents||0)/100),
        input("capacity","人数上限",6,`type="number" min="${Math.max(1,row?.booked||0)}" max="100000" placeholder="留空不限"`))+
        input("offer","优惠说明",60)+`<label>报名状态<select name="state"><option value="open">开放报名</option><option value="ended" ${c.state==="ended"?"selected":""}>已结束</option></select></label><small>已报 ${row?.booked||0} 人，到出发时间自动停止报名。</small>`:
        input("video_url","视频地址",1000,'type="url" placeholder="HTTPS 视频直链，留空只展示图文"')+input("duration","视频时长",20,'placeholder="例如 12:36"')}
      ${pair('<label>排序（数值小的在前）<input name="sort_order" type="number" required value="'+(row?.sort_order||0)+'"></label>',
      '<label class="sv-feature"><input type="checkbox" name="active" '+(!row||row.active?"checked":"")+'> 发布到小程序</label>')}
      <p class="error" role="alert" hidden></p><div class="foot"><button type="button" class="btn" data-close>取消</button><button class="btn primary">保存</button></div></form>`;
    const f=dlg.querySelector("form"),els=f.elements,val=k=>els.namedItem(k).value.trim();
    imagePicker(els.image,"services",api,ref=>adminImageUrl(row&&ref===c.image?row.preview_image:ref));
    f.querySelector("[data-close]").onclick=()=>dlg.close();
    f.onsubmit=e=>{
      e.preventDefault();
      busy(e.submitter,f.querySelector(".error"),async()=>{
        const content={...c,body:val("body")};
        for(const k of fields){
          const v=val(k);
          if(k==="tags")content.tags=v.split("/").map(s=>s.trim()).filter(Boolean);
          else if(k==="price_cents")content[k]=Math.round(Number(v)*100);
          else if(k==="capacity")content[k]=v?Number(v):null;
          else if(k.endsWith("_at"))content[k]=v?beijingIso(v):null;
          else content[k]=v;
        }
        if(content.tags?.length>10)throw Error("最多填写 10 个标签");
        if(course)content.featured=els.featured.checked;
        if(trip)content.state=val("state");
        const body={kind,title:val("title"),content,active:els.active.checked,sort_order:Number(val("sort_order"))};
        await api("/admin/services"+(row?"/"+row.id:""),{method:row?"PUT":"POST",body});
        dlg.close();toast("已保存"+unit);await refresh();
      });
    };
    dlg.showModal();
    dlg.scrollTop=0;
  }
}
