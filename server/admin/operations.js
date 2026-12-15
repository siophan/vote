/* Forms for structured operational content. Options carry database identifiers. */
function operationViews({main, api, esc, busy, toast, beijingLocal, beijingIso, canEditProducts}) {
  const dialog = document.querySelector("#dialog");
  const word = (k, title, type="text", options=null) => ({k,title,type,options});
  const options = rows => rows.map(x => [x.id,x.name || x.title]);
  function input(field, value) {
    const label = document.createElement("label");
    label.textContent = field.title;
    const el = document.createElement(field.options ? "select" : field.type === "lines" || field.type === "textarea" ? "textarea" : "input");
    if (field.options) {
      field.options.forEach(([id,title]) => el.add(new Option(title,id)));
    } else if (el.tagName === "INPUT") el.type = field.type === "id" ? "number" : field.type;
    if (el.type === "checkbox") el.checked = Boolean(value);
    else if (field.type === "datetime-local" && value) el.value = beijingLocal(value);
    else if (field.type === "lines") el.value = (value || []).join("\n");
    else if (value != null) el.value = value;
    el.name=field.k;
    label.append(el);
    return label;
  }
  function value(el, type) {
    if (type === "checkbox") return el.checked;
    if (type === "lines") return el.value.split("\n").map(x=>x.trim()).filter(Boolean);
    if (type === "datetime-local") return el.value ? beijingIso(el.value) : null;
    if (type === "id") return el.value ? Number(el.value) : null;
    if (type === "number") return Number(el.value);
    return el.value.trim();
  }
  function edit(title, fields, row, save) {
    dialog.innerHTML='<form><h2></h2><div class="fields"></div><p class="error" hidden></p><div class="foot"><button type="button" class="btn" data-close>取消</button><button class="btn primary">保存</button></div></form>';
    const f=dialog.querySelector("form");
    f.querySelector("h2").textContent=title;
    fields.forEach(field=>f.querySelector(".fields").append(input(field,row[field.k])));
    for (const key of ["cover", "badge_image", "entry_background"]) {
      if (f.elements[key]) imagePicker(f.elements[key], "events", api);
    }
    f.querySelector("[data-close]").onclick=()=>dialog.close();
    f.onsubmit=e=>{
      e.preventDefault();
      busy(e.submitter,f.querySelector(".error"),async()=>{
        await save(Object.fromEntries(fields.map(field=>[field.k,value(f.elements[field.k],field.type)])));
        dialog.close(); toast("已保存");
      });
    };
    dialog.showModal();
    return f;
  }
  async function programme(openId) {
    main.innerHTML = '<header class="page-head"><h1>赛期管理</h1><button class="btn primary" data-new>新增赛期</button></header><section class="period-list" data-list></section>';
    const list = main.querySelector("[data-list]");
    const showcase = document.createElement("button");
    showcase.className = "btn";
    showcase.textContent = "视频号精选";
    showcase.onclick = () => busy(showcase,null,()=>contentEditor({main,api,busy,toast,back:()=>programme(openId)},["showcase"]));
    const guide = document.createElement("button");
    guide.className = "btn";
    guide.textContent = "报名与分享";
    guide.onclick = () => busy(guide,null,()=>contentEditor({main,api,busy,toast,back:()=>programme(openId)},["guide"]));
    main.querySelector("[data-new]").before(showcase, guide);
    const data = await api("/admin/programme");
    if (!list.isConnected) return;
    const state = {draft:"草稿", published:"已发布", archived:"已归档"};
    const periods = [word("title","赛期名称"), word("cover","赛期封面"), word("sort_order","显示顺序","number"), word("starts_on","开始日期","date"), word("ends_on","结束日期","date"), word("publication","发布状态","text",Object.entries(state))];
    const fields = [word("title","赛事标题"), word("subtitle","副标题"), word("category","分类（文本）"),
      word("cover","赛事封面"), word("entry_background","报名投稿背景图（建议 2:1，留空使用默认图）"),
      word("badge_image","右上角图标"), word("ai_label","展示标签"),
      word("topic_tag","视频号话题"), word("interactive_tag","互动话题"),
      word("share_template","分享文案","textarea"), word("entry_groups","参赛组别（每行一项）","lines"),
      word("honor","荣誉证书名称（留空不显示）"),
      word("desc","参赛说明","textarea"), word("heat","热度","number"), word("sort_order","期内排序","number"),
      word("reward_product_id","关联奖品","id",[["","无"],...data.products.map(p=>[p.id, p.name+" · "+p.price+" 朵"])]), word("registration_ends_at","报名截止（北京时间）","datetime-local"),word("voting_ends_at","点赞截止（北京时间）","datetime-local")];
    async function write(path, method, body, period) {
      const result = await api("/admin/programme/" + path, {method, body});
      await programme(period || result.id);
    }
    main.querySelector("[data-new]").onclick = () => edit("新增赛期", periods, {sort_order:Math.max(0,...data.seasons.map(s=>s.sort_order))+1,publication:"draft"}, body=>write("seasons","POST",body));
    const button = (act,label,id) => '<button type="button" class="btn small" data-act="'+act+'" data-id="'+id+'">'+label+'</button>';
    for (const season of data.seasons) {
      const entries = data.events.filter(e=>e.season_id===season.id);
      const base = "seasons/"+season.id;
      const card = document.createElement("details");
      card.className = "period-card";
      card.open = season.id === (openId || data.seasons[0].id);
      card.innerHTML = '<summary><span class="period-title">'+esc(season.title)+'</span><span class="badge '+(season.publication==="published"?"active":"")+'">'+state[season.publication]+'</span><span class="period-meta">'+esc(season.starts_on)+' — '+esc(season.ends_on)+'　·　'+entries.length+' 场主题赛</span></summary>'+
        '<div class="period-body"><div class="period-actions">'+button("period","编辑赛期",season.id)+button("gifts","首页好礼",season.id)+button("reservations","预约名单",season.id)+button("retire","移除赛期",season.id)+'</div>'+
        '<div class="entry-head"><h2>主题赛</h2>'+button("add","新增主题赛",season.id)+'</div>'+
        (entries.map(e=>'<div class="entry-row"><strong>'+esc(e.title)+'</strong><span>'+button("edit","编辑",e.id)+' '+button("remove","移除",e.id)+'</span></div>').join("") || '<p class="hint">本期暂无主题赛</p>')+'</div>';
      list.append(card);
      card.onclick = e => {
        const btn = e.target.closest("[data-act]");
        if (!btn) return;
        const {act,id} = btn.dataset;
        const entry = entries.find(r=>r.id===Number(id));
        if (act==="period") edit("编辑赛期",periods,season,body=>write(base,"PUT",body,season.id));
        if (act==="add" || act==="edit") {
          const form = edit(season.title+" · "+(entry?"编辑主题赛":"新增主题赛"), fields,
            entry || {heat:0, sort_order:Math.max(0,...entries.map(x=>x.sort_order))+1},
            body=>write(entry?"events/"+entry.id:base+"/events",entry?"PUT":"POST",body,season.id));
          form.elements.title.required = true;
          const note = document.createElement("p");
          note.className = "hint";
          note.textContent = "截止时间留空沿用赛期结束日（北京时间）。"+
            (entry?"　"+entry.participant_count+" 人参与 · "+entry.like_count+" 个赞":"");
          form.querySelector(".fields").append(note);
        }
        if (act==="remove" || act==="retire") {
          if (confirm("确定移除「"+(entry?.title || season.title)+"」？已有报名和投稿记录将保留。")) busy(btn,null,()=>write(entry?"events/"+entry.id:base,"DELETE",undefined,season.id));
        }
        if (act==="gifts") {
          const slots = {}, images = new Map(), choices = [["","未选择"],...options(data.products)];
          const fields = Array.from({length:4},(_,i)=>{
            slots["slot"+i]=season.home_gifts[i];
            return word("slot"+i,"展示位 "+(i+1),"id",choices);
          });
          const f = edit(season.title+" · 首页好礼",fields,slots,body=>{
            const ids = Object.values(body).filter(Boolean);
            return write(base+"/gifts","PUT",{product_ids:ids, product_images:Object.fromEntries([...images].filter(([id])=>ids.includes(id)))},season.id);
          });
          if (canEditProducts()) {
            const note=document.createElement("p"); note.className="hint"; note.textContent="更换主图后，首页好礼和商城商品将使用同一张图。"; f.querySelector(".fields").after(note);
          }
          for (const select of f.querySelectorAll("select")) {
            const preview=document.createElement("div");
            preview.className="gift-preview";
            const wrap = select.parentElement;
            wrap.prepend(preview);
            const picker = document.createElement("input");
            picker.type="file"; picker.hidden=true; picker.accept="image/png,image/jpeg,image/webp"; wrap.after(picker);
            const replace = document.createElement("button");
            replace.type="button"; replace.className="gift-replace"; replace.textContent="换主图";
            replace.title="保存后同步更新商城商品主图";
            replace.onclick=()=>picker.click();
            let request=0;
            picker.onchange=async()=>{
              const selected = picker.files[0], id=Number(select.value), ticket=++request;
              if (!selected || !id) return;
              select.setCustomValidity("请等待主图上传完成");
              replace.textContent="上传中";
              try {
                if(selected.size>8*1024*1024) throw Error("图片超过 8 MB");
                const form=new FormData(); form.append("file",selected);
                const result=await api("/admin/products/image",{method:"POST",body:form});
                if(ticket===request && f.isConnected) images.set(id,result.image);
              } catch(err) { if(ticket===request) {const error=f.querySelector(".error"); error.hidden=false; error.textContent=err.message;} }
              finally { if(ticket===request) {select.setCustomValidity("");picker.value="";update();} }
            };
            function update() {
              const product=data.products.find(p=>p.id===Number(select.value));
              preview.replaceChildren();
              const image = images.get(product?.id);
              if (image || product?.image_url) {
                const img=new Image(); img.alt=""; img.src=image ? "/static/uploads/"+image.slice(7) : product.image_url; preview.append(img);
              } else preview.textContent="—";
              if(product && canEditProducts()) {replace.textContent="换主图"; preview.append(replace);}

            }
            select.onchange=()=>{request++; select.setCustomValidity(""); update();};
            update();
          }
        }
        if (act==="reservations") busy(btn,null,async()=>{
          const rows=await api("/admin/programme/"+base+"/reservations");
          dialog.innerHTML='<form method="dialog"><h2>预约名单</h2><div>'+ (rows.map(r=>'<p>'+esc(r.nickname)+' · '+esc(r.city)+'（'+r.id+'）</p>').join("") || '暂无预约')+'</div><div class="foot"><button class="btn">关闭</button></div></form>';
          dialog.showModal();
        });
      };
    }
    const regular = data.events.filter(e => e.regular);
    const panel = document.createElement("details");
    panel.className = "period-card";
    panel.open = openId === "regular" || !data.seasons.length;
    panel.innerHTML = '<summary><span class="period-title">常规赛事</span><span class="period-meta">独立于赛期 · 已上架 '+regular.filter(e=>e.published).length+' 场</span></summary>'+
      '<div class="period-body"><div class="entry-head"><h2>常规赛事</h2>'+button("add","新增常规赛事",0)+'</div>'+
      regular.map(e=>'<div class="entry-row"><strong>'+esc(e.title)+'</strong><span>'+button("edit","编辑",e.id)+' '+button("publish",e.published?"下架":"上架",e.id)+'</span></div>').join("")+'</div>';
    list.append(panel);
    panel.onclick = e => {
      const btn = e.target.closest("[data-act]");
      if (!btn) return;
      const entry = regular.find(r => r.id === Number(btn.dataset.id));
      if (btn.dataset.act === "publish") {
        if (entry.published && !confirm("下架后停止报名和点赞，保留历史投稿。确认下架？")) return;
        return busy(btn,null,()=>write("regular/"+entry.id+"/publication?published="+!entry.published,"PUT",undefined,"regular"));
      }
      const form = edit(entry ? "编辑常规赛事" : "新增常规赛事（保存即上架）", fields,
        entry || {heat:0, sort_order:regular.length+1},
        body=>write(entry?"events/"+entry.id:"regular",entry?"PUT":"POST",body,"regular"));
      form.elements.title.required = true;
    };
  }
  function report(title,path,columns,filters=[],kind="page"){
    main.innerHTML='<div class="page-head"><h1></h1></div><form class="toolbar"></form><div class="table-wrap"><table><thead></thead><tbody></tbody></table></div><button class="btn small" data-more hidden>查看更多</button>';
    main.querySelector("h1").textContent=title;
    const form=main.querySelector("form"),body=main.querySelector("tbody"),more=main.querySelector("[data-more]");
    filters.forEach(f=>form.append(input(f,"")));
    if(filters.length){const submit=document.createElement("button");submit.className="btn";submit.textContent="筛选";form.append(submit);}
    main.querySelector("thead").innerHTML="<tr>"+columns.map(c=>"<th>"+esc(c[1])+"</th>").join("")+"</tr>";
    let cursor=null,page=1,seq=0,applied={};
    async function read(reset){
      const ticket=++seq;
      if(reset){cursor=null;page=1;body.replaceChildren();applied=Object.fromEntries([...new FormData(form)].filter(([,v])=>v));}
      const params={...applied};
      if(kind==="audit" && cursor)params.before=cursor;
      if(kind==="rank")params.offset=(page-1)*50;
      if(kind==="page"){params.page=page;params.page_size=50;}
      const result=await api(path,{params});
      if(!body.isConnected || ticket!==seq)return;
      const rows=kind==="audit"?result:result.items;
      rows.forEach(r=>{const tr=body.insertRow();columns.forEach(([k,,fn])=>tr.insertCell().textContent=fn?fn(r[k]):(r[k]??""));});
      if(!body.children.length){const cell=body.insertRow().insertCell();cell.colSpan=columns.length;cell.textContent="暂无记录";}
      cursor=rows.at(-1)?.id;page++;more.hidden=kind==="audit"?rows.length<100:!result.more;
    }
    form.onsubmit=e=>{e.preventDefault();busy(e.submitter,null,()=>read(true));};
    more.onclick=()=>busy(more,null,()=>read(false));return read(true);
  }
  const audit=()=>report("操作记录","/admin/audit",[["created_at","操作时间",v=>new Date(v).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai"})],["actor","账号"],["method","方法"],["resource","操作对象"]],[],"audit");
  const selections=()=>report("会员兑换清单","/admin/selections",[["user_id","会员编号"],["nickname","会员"],["product","待兑换规格"],["stock","当前库存"],["active","商品状态",active=>active?"上架":"下架"]]);
  return {programme,edit,word,audit,selections};
}
