const storeRoutes = Object.freeze({
  products: {area:"cash", type:"list", mode:"cash", label:"商品管理"},
  "cash-settings": {area:"cash", type:"settings", label:"页面配置"},
  "cash-categories": {area:"cash", type:"categories", label:"商品分类"},
  "flower-products": {area:"flower", type:"list", mode:"exchange", label:"兑换商品"},
  "flower-settings": {area:"flower", type:"settings", label:"页面配置"},
  "flower-categories": {area:"flower", type:"categories", label:"兑换分类"},
  charity: {area:"flower", type:"list", mode:"charity", label:"公益项目"}
});

function storeEditor({root, api, esc, busy, toast, record, page, reload}) {
  const cash = page.area === "cash";
  const title = cash ? "龄花优选" : "小红花商城";
  const data = record.content;
  const active = data[page.area + "_enabled"];
  const links = Object.entries(storeRoutes).filter(([,v])=>v.area===page.area)
    .map(([key,v])=>`<a href="#${key}" ${v===page?'aria-current="page"':""}>${v.label}</a>`).join("");
  root.innerHTML = `<header><div><h1>${title}</h1>
    <p class="hint">${cash ? "底部商城入口 · 现金购买与小红花抵扣" : "我的 → 可兑奖 · 实物兑换与公益支持"}</p></div>
    <div class="sf-status">${cash?"商城":"实物兑换"}${active?"已开放":"已关闭"}${cash?"":" · 公益"+(data.charity_enabled?"已开放":"已关闭")}</div>
    </header><nav class="sf-tabs">${links}</nav><div class="sf-body"></div>`;
  const body = root.querySelector(".sf-body");
  if (page.type==="list") return body;

  const categoryPage = page.type==="categories";
  const key = page.area + "_categories";
  const groups = data[key].map(name=>({original:name, name}));
  const fields = cash ? [
    ["cash_enabled","开放龄花优选"],["cash_title","商城标题"],["cash_caption","标题旁说明"],
    ["cash_badge","横幅与商品直供标识"],["cash_headline","横幅主标题"],["cash_description","横幅说明"]
  ] : [
    ["flower_enabled","开放实物兑换"],["title","导航标题"],["flower_headline","余额卡标题"],
    ["tip","攒花提示"],["flower_title","兑换区标题"],["flower_caption","标题旁说明"],
    ["charity_enabled","开放公益专区"],["charity_tip","公益专区说明"]
  ];
  const banner = page.area + "_image";
  const input = ([k,label]) => typeof data[k]==="boolean"
    ? `<label class="check sf-toggle"><input type="checkbox" name="${k}" ${data[k]?"checked":""}>${label}</label>`
    : `<label>${label}<input name="${k}" required maxlength="${["tip","cash_description","cash_headline","charity_tip"].includes(k)?150:40}" value="${esc(data[k])}"></label>`;
  body.innerHTML = `<form class="sf-layout">
    <div class="panel sf-form"><div class="sf-row"><h2>${page.label}</h2><span class="hint">版本 ${record.revision}</span></div>
    ${categoryPage ? `<p class="hint">${cash?"新品上架按商品的新品开关筛选，每行展示四个分类。":"全部和公益专区由系统显示，无需另建。"} 分类改名会同步更新关联商品。</p>
      <div class="sf-groups"></div><button class="btn small" type="button" data-add>＋ 添加分类</button>`
      : `<div class="sf-fields">${fields.map(input).join("")}</div>
      <label>横幅背景图<input name="${banner}" maxlength="500" value="${esc(data[banner])}"></label>
      <span class="hint">清除图片后恢复默认渐变和装饰。建议使用横图，左侧预留文字空间。</span>`}
    <div class="error" role="alert" hidden></div>
    <div class="sf-actions"><button class="btn primary" type="submit">保存并发布</button>
    <button type="button" class="btn" data-reset>重置</button>
    <button type="button" class="btn ghost" data-history>历史版本</button></div></div>
    <aside class="panel sf-side"><h3>小程序预览</h3><div class="sf-preview"></div></aside>
    </form>`;
  const form = body.querySelector("form"), preview = form.querySelector(".sf-preview");
  const error = form.querySelector(".error");
  const values = () => {
    if (categoryPage) return {[key]:groups.map(g=>g.name.trim())};
    return Object.fromEntries([...fields.map(([k])=>k), banner].map(k=>{
      const el=form.elements.namedItem(k);
      return [k,el.type==="checkbox"?el.checked:el.value.trim()];
    }));
  };
  function draw() {
    const v = {...data,...values()};
    const chips = cash?v[key]:["全部",...(v.flower_enabled?v[key]:[]),...(v.charity_enabled?["公益专区"]:[])];
    const image = adminImageUrl(v[banner]);
    const heading = `<div class="sf-heading"><b>${esc(cash?v.cash_title:v.flower_enabled?v.flower_title:"公益专区")}</b> ${esc(cash?v.cash_caption:v.flower_enabled?v.flower_caption:v.charity_tip)}</div>`;
    if(cash ? !v.cash_enabled : !v.flower_enabled && !v.charity_enabled){
      preview.innerHTML = `<strong>${title}</strong><p class="hint">商城暂未开放</p>`;
      return;
    }
    preview.innerHTML = `<strong>${esc(cash?v.cash_title:v.title)}</strong>${cash?heading:""}
      <div class="sf-hero ${cash?"":"sf-red"}">
      ${image?`<img src="${esc(image)}" alt="">`:""}
      ${cash?`<span>${esc(v.cash_badge)}</span><b>${esc(v.cash_headline)}</b><small>${esc(v.cash_description)}</small>`
        :`<b>${esc(v.flower_headline)}</b><strong>登录查看 <small>可用小红花 ›</small></strong><small>${esc(v.tip)}</small>`}
      </div><div class="sf-chips ${cash?"":"sf-red"}">${chips.map(t=>`<span>${esc(t)||"新分类"}</span>`).join("")}</div>
      ${cash?"":heading}`;
  }
  function drawGroups() {
    const list=form.querySelector(".sf-groups");
    list.innerHTML=groups.map((g,i)=>`<div class="sf-group">
      <span>${i+1}</span><input aria-label="分类 ${i+1}" maxlength="40" required value="${esc(g.name)}" ${cash && g.original==="新品上架"?"readonly":""}>
      <button type="button" class="btn small" data-dir="-1" ${i===0?"disabled":""}>上移</button>
      <button type="button" class="btn small" data-dir="1" ${i===groups.length-1?"disabled":""}>下移</button>
      <button type="button" class="btn small" data-remove ${groups.length===1?"disabled":""}>移除</button></div>`).join("");
    Array.from(list.children).forEach((row,i)=>{
      row.querySelector("input").oninput=e=>groups[i].name=e.target.value;
      row.querySelectorAll("button").forEach(btn=>btn.onclick=()=>{
        const [group]=groups.splice(i,1);
        if(btn.dataset.dir) groups.splice(i+Number(btn.dataset.dir),0,group);
        drawGroups();
      });
    });
    form.querySelector("[data-add]").disabled=groups.length>=40;
    draw();
  }
  if(categoryPage){
    form.querySelector("[data-add]").onclick=()=>{
      groups.push({name:""}); drawGroups(); form.querySelector(".sf-group:last-child input").focus();
    };
    drawGroups();
  }else{
    imagePicker(form.elements.namedItem(banner),"products",api);
    draw();
  }
  form.oninput=draw;
  form.querySelector("[data-reset]").onclick=()=>busy(null,error,reload);
  form.querySelector("[data-history]").onclick=e=>busy(e.currentTarget,error,async()=>{
    const versions=await api("/admin/content/storefront/versions");
    if(!root.isConnected)return;
    const dlg=document.querySelector("#dialog");
    const labels=categoryPage?[[key,page.label]]:[...fields,[banner,"横幅背景图"]];
    dlg.innerHTML=`<form method="dialog"><h2>${title} · 历史版本</h2>${versions.map(r=>`<details><summary>版本 ${r.revision}</summary>${labels.map(([k,l])=>{
      const v=r.content[k];
      return `<p>${l}　${esc(typeof v==="boolean"?v?"已开放":"已关闭":Array.isArray(v)?v.join("、"):v||"—")}</p>`;
    }).join("")}</details>`).join("")||"暂无历史版本"}<button class="btn">关闭</button></form>`;
    dlg.showModal();
  });
  form.onsubmit=e=>{
    e.preventDefault();
    busy(e.submitter,error,async()=>{
      const payload={revision:record.revision,content:{...data,...values()}};
      if(categoryPage){
        if(cash && !payload.content[key].some(name=>name!=="新品上架"))throw Error("请至少保留一个商品分类");
        payload.category_area=page.area;
        payload.category_moves=Object.fromEntries(groups.filter(g=>g.original && g.original!==g.name.trim()).map(g=>[g.original,g.name.trim()]));
      }
      await api("/admin/content/storefront",{method:"PUT",body:payload});
      toast(title+"已发布");
      if(root.isConnected) await reload();
    });
  };
}

async function editCharityNews({api,esc,busy,toast,product,root}) {
  const row=await api("/admin/content/storefront");
  if(!root.isConnected)return;
  const cfg=row.content;
  const old=cfg.projects.find(p=>p.product_id===product.id);
  const dlg=document.querySelector("#dialog");
  dlg.innerHTML=`<form method="dialog"><h2>${esc(product.name)} · 进度与结果</h2>
    <label>项目进度<textarea name="progress" maxlength="300" rows="3">${esc(old?.progress)}</textarea></label>
    <label>公益结果<textarea name="result" maxlength="500" rows="4">${esc(old?.result)}</textarea></label>
    <label class="check"><input type="checkbox" name="published" ${old?.published?"checked":""}> 在公益商品卡片公示</label>
    <p class="hint">仅在公益专区开放且项目上架时展示。</p>
    <div class="error" hidden></div><div class="foot"><button class="btn" value="cancel">取消</button>
    <button class="btn primary" value="save">保存</button></div></form>`;
  const form=dlg.querySelector("form");
  form.onsubmit=e=>{
    if(e.submitter?.value!=="save")return;
    e.preventDefault();
    busy(e.submitter,form.querySelector(".error"),async()=>{
      const item={product_id:product.id,progress:form.progress.value.trim(),result:form.result.value.trim(),published:form.published.checked};
      if(item.published && !item.progress && !item.result)throw Error("公示前请填写项目进度或结果");
      cfg.projects=cfg.projects.filter(p=>p.product_id!==product.id);
      if(item.progress || item.result)cfg.projects.push(item);
      await api("/admin/content/storefront",{method:"PUT",body:row});
      if(form.isConnected && dlg.open)dlg.close();
      toast("公益动态已保存");
    });
  };
  dlg.showModal();
}
