async function homeEditor({main, api, busy, toast}) {
  const root = document.createElement("section");
  root.className = "home-editor";
  main.replaceChildren(root);
  root.innerHTML = `<header class="he-head"><div><h1>首页管理</h1><span class="he-version"></span></div>
    <div class="he-tools"><span role="status" class="he-status"></span><button type="button" class="btn" data-history>历史版本</button><button form="homepage-config" class="btn primary" data-publish>发布更改</button></div></header>
    <p class="error" role="alert" hidden></p><div class="he-layout"><div class="he-settings">
    <nav class="he-tabs" aria-label="首页配置模块"></nav><form id="homepage-config" novalidate></form></div>
    <details class="he-preview"><summary>首页预览</summary><div class="he-device">
      <div class="he-appbar"><img alt=""><div><b></b><small></small></div><span aria-hidden="true">•••　◉</span></div>
      <div class="he-endorsement"></div><div class="he-poster"><img class="he-art" alt=""><div class="he-shade"></div>
        <div class="he-partners"><b>★ 媒体共建</b> <span></span></div><div class="he-sponsor"></div><div class="he-stamp">源头直供 · 平价</div>
        <div class="he-copy"><small></small><strong></strong><div></div><p></p></div><div class="he-actions"></div><div class="he-perks"></div></div>
      <div class="he-dots"></div><div class="he-fresh"><h3>最新上传</h3><small>伙伴们的最新投稿</small></div>
      <div class="he-works"></div></div></details></div>`;
  const $ = sel => root.querySelector(sel);
  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const button = (label, fn, cls="btn small") => {
    const b = el("button", label, cls); b.type = "button"; b.onclick = fn; return b;
  };
  const form = $("form"), save = $("[data-publish]"), error = $(".error");
  save.disabled = true;
  $(".he-preview").open = window.matchMedia("(min-width: 840px)").matches;
  const posters = document.createElement("button");
  posters.type = "button";
  posters.className = "btn";
  posters.textContent = "邀请海报";
  posters.disabled = true;
  root.querySelector(".he-tools").prepend(posters);
  const [record,calendar] = await Promise.all([api("/admin/content/brand"),api("/seasons").catch(()=>null)]);
  if (!root.isConnected) return;
  const data = record.content, slides = data.banners;
  let revision = record.revision, baseline = JSON.stringify(data), slide = slides[0], tab = "banners";
  posters.disabled = false;
  posters.onclick = () => {
    if (saving || (baseline !== JSON.stringify(data) && !confirm("首页有未发布修改，离开后将丢失。继续吗？"))) return;
    const back = () => homeEditor({main,api,busy,toast});
    busy(posters,null,()=>contentEditor({main,api,busy,toast,back},["posters"]));
  };
  let saving = false, works = [], feedMessage = "正在读取作品…";
  const sections = {banners:"首页轮播", brand:"品牌资料", feed:"最新作品"};
  const destinations = {events:"赛事中心",mall:"商城",submit:"投稿参赛",home_events:"首页赛事",home_rewards:"首页好礼",services:"服务",support:"客服与社群"};
  for(const event of [...(calendar?.regular_events || []), ...(calendar?.seasons || []).flatMap(s=>s.entries || [])]){
    destinations["event_submit:"+event.id]="报名 · "+event.title;
    destinations["event_detail:"+event.id]="详情 · "+event.title;
  }
  for(const s of slides) for(const target of [s.primary_target,s.secondary_target]){
    if(!destinations[target]) destinations[target]="未在赛程中找到 · "+target;
  }
  const titles = {name:"品牌名称",tagline:"品牌副标题",logo:"品牌标志",endorsement:"联合推荐说明",partners:"共建单位",sponsor:"冠名单位",sponsor_caption:"冠名说明",feed_limit:"最多展示作品数",batch_size:"旧版每批展示数量",image:"轮播背景图",kicker:"眉题",line:"第一行标题",prefix:"第二行前缀",highlight:"高亮文字",description:"说明文字",primary:"主按钮文字",secondary:"次按钮文字",primary_target:"主按钮去向",secondary_target:"次按钮去向",title:"标题",detail:"说明"};
  const panes = {}, editors = new Map(), choices = new Map(), dots = new Map();
  function card(parent,title,fold=false) {
    const box = el(fold?"details":"section",null,"he-card");
    box.append(el(fold?"summary":"h2",title));
    const grid = el("div",null,"he-grid"); box.append(grid); parent.append(box);
    return grid;
  }
  function field(grid, obj, key, {title=titles[key],kind="text",wide=false,min,max}={}) {
    const wrap = el("label",title,wide || kind==="image" ? "he-wide":"");
    const input = el(kind==="select"?"select":kind==="long"?"textarea":"input");
    if (kind==="select") for (const [v,t] of Object.entries(destinations)) input.add(new Option(t,v));
    if (kind==="number") { input.type="number"; input.min=min; input.max=max; }
    if (kind==="long") input.rows=2;
    input.value=obj[key] ?? ""; input.name=key;
    input.required = key!=="image" && key!=="prefix";
    if (kind!=="number" && kind!=="select") input.maxLength=key==="image"?500:key==="prefix"?80:4000;
    input.oninput=()=>{
      obj[key]=kind==="number" ? (input.value===""?null:Number(input.value)) : input.value;
      if(key==="feed_limit" && obj[key]>=1) data.batch_size=Math.min(legacyBatchSize,obj[key]);
      refresh();
    };
    wrap.append(input); grid.append(wrap);
    if (kind==="image") imagePicker(input,"content",api);
    return input;
  }
  function move(items,item,step) {
    const i=items.indexOf(item), j=i+step;
    if(j<0 || j>=items.length) return;
    [items[i],items[j]]=[items[j],items[i]];
  }
  function select(next,active=slide) {
    tab=next; slide=active;
    for(const [id,pane] of Object.entries(panes)) pane.hidden=id!==tab;
    for(const b of $(".he-tabs").children) b.setAttribute("aria-pressed",String(b.dataset.tab===tab));
    for(const [s,pane] of editors) pane.hidden=s!==slide;
    refresh();
  }
  for(const [id,title] of Object.entries(sections)) {
    const b=button(title,()=>select(id),"he-tab");
    b.dataset.tab=id; $(".he-tabs").append(b);
    const pane=el("section"); pane.dataset.section=id; panes[id]=pane; form.append(pane);
  }
  const pick=el("div",null,"he-slides");
  const maxSlides=10;
  const add=button("＋ 新增轮播",()=>{
    if(saving || slides.length>=maxSlides)return;
    const item={
      id:"custom-"+Date.now().toString(36), name:"轮播 "+(slides.length+1),
      image:"", kicker:"", line:"", prefix:"", highlight:"", description:"",
      primary:"立即报名",primary_target:"submit",secondary:"了解赛事",secondary_target:"events",
      features:slide.features.map(f=>({...f}))
    };
    slides.push(item);
    createSlide(item);
    select("banners",item);
    editors.get(item).querySelector('[name="name"]').select();
  },"he-add");
  pick.append(add);
  panes.banners.append(pick);
  const orderBar=el("div",null,"he-order");
  const orderText=el("span");
  const reorder=step=>{move(slides,slide,step); select("banners");};
  const prev=button("前移",()=>reorder(-1)), next=button("后移",()=>reorder(1));
  const remove=button("移除轮播",()=>{
    if(saving || !slide.id.startsWith("custom-"))return;
    if(!confirm("移除「"+slide.name+"」？发布更改后才会从首页移除。"))return;
    const pos=slides.indexOf(slide);
    slides.splice(pos,1);
    for(const map of [choices,dots,editors]){
      map.get(slide).remove();
      map.delete(slide);
    }
    select("banners",slides[Math.min(pos,slides.length-1)]);
  },"btn small he-remove");
  orderBar.append(orderText,prev,next,remove); panes.banners.append(orderBar);
  function createSlide(s) {
    const choice=button("",()=>select("banners",s),"he-slide");
    choice.append(el("small"),el("strong"),el("span"));
    choices.set(s,choice);
    const dot=button("",()=>select("banners",s),"he-dot");
    dots.set(s,dot);
    const panel=el("section"); panel.dataset.slide=s.id; panes.banners.append(panel); editors.set(s,panel);
    const title=card(panel,"轮播内容");
    if(s.id.startsWith("custom-")){
      title.append(el("p","请填写文案并上传背景图，发布前请核对按钮跳转和底部三项卖点。","hint he-wide"));
    }
    field(title,s,"name",{title:"轮播名称"}); field(title,s,"kicker");
    field(title,s,"line",{wide:true}); field(title,s,"prefix"); field(title,s,"highlight");
    field(title,s,"description",{kind:"long",wide:true});
    field(title,s,"image",{kind:"image"}).required=s.id.startsWith("custom-");
    const links=card(panel,"按钮与跳转",true);
    for(const key of ["primary","secondary"]) {
      field(links,s,key);
      field(links,s,key+"_target",{kind:"select",title:(s.id==="custom-yangge"?"旧版兼容 · ":"")+titles[key+"_target"]});
    }
    if (s.id==="custom-yangge") links.prepend(el("p","新版小程序的主按钮打开专题报名，副按钮和海报打开专题中心。专题下线时自动隐藏此轮播。","he-wide hint"));
    const perks=card(panel,"底部卖点",true);
    const paintPerks=()=>{
      perks.replaceChildren();
      s.features.forEach((item,i)=>{
        const group=el("div",null,"he-feature");
        const head=el("div",null,"he-order");
        head.append(el("b","卖点 "+(i+1)));
        for(const [step,label] of [[-1,"前移"],[1,"后移"]]){
          const b=button(label,()=>{move(s.features,item,step);paintPerks();refresh();});
          b.disabled=i+step<0 || i+step>=s.features.length;head.append(b);
        }
        group.append(head);field(group,item,"title");field(group,item,"detail");perks.append(group);
      });
    };
    paintPerks();
  }
  slides.forEach(createSlide);
  const identity=card(panes.brand,"品牌标识");
  field(identity,data,"logo",{kind:"image"});field(identity,data,"name");field(identity,data,"tagline");
  const partners=card(panes.brand,"媒体共建与冠名");
  field(partners,data,"endorsement",{wide:true});field(partners,data,"partners");field(partners,data,"sponsor");field(partners,data,"sponsor_caption",{wide:true});
  const limits=card(panes.feed,"最新上传");
  const limit=field(limits,data,"feed_limit",{kind:"number",min:1,max:40});
  // 保留旧版小程序读取的批次大小，缩小作品池时仍满足接口约束。
  const legacyBatchSize=data.batch_size || 2;
  limit.addEventListener("input",drawWorks);
  limits.append(el("p","已审核作品按投稿时间从新到旧展示，单行显示两件，超过两件时每 3 秒向左滚动一件。","hint he-wide"));

  function setImage(img,value) {
    const src=adminImageUrl(value); img.hidden=!src;
    if(src && img.getAttribute("src")!==src) img.src=src;
    if(!src) img.removeAttribute("src");
  }
  function drawWorks() {
    const pool=works.slice(0,Math.max(0,data.feed_limit||0));
    const cards=$(".he-works");
    cards.replaceChildren();
    cards.scrollLeft=0;
    if(!pool.length) {cards.append(el("small",feedMessage));return;}
    for(const work of pool){
      const card=el("article"),image=el("img");image.alt="";setImage(image,work.cover_url||work.cover);
      card.append(image,el("b",work.title),el("small",work.nickname));cards.append(card);
    }
  }
  const previewTimer=setInterval(()=>{
    if(!root.isConnected) return clearInterval(previewTimer);
    const cards=$(".he-works");
    if(cards.childElementCount<=2 || !cards.clientWidth || cards.matches(":hover") || document.hidden) return;
    const step=cards.children[1].offsetLeft-cards.children[0].offsetLeft;
    const atEnd=cards.scrollLeft+cards.clientWidth>=cards.scrollWidth-1;
    cards.scrollTo({left:atEnd?0:cards.scrollLeft+step,behavior:atEnd?"instant":"smooth"});
  },3000);
  function refresh() {
    const changed=JSON.stringify(data)!==baseline;
    $(".he-version").textContent=revision?"版本 "+revision:"初始版本";
    $(".he-status").textContent=changed?"有未发布修改":"已发布";
    $(".he-status").classList.toggle("changed",changed);
    save.disabled=saving || !changed;
    const pos=slides.indexOf(slide);
    add.hidden=slides.length>=maxSlides;
    remove.hidden=!slide.id.startsWith("custom-");
    pick.style.setProperty("--slide-columns",Math.min(5,slides.length+1));
    orderText.textContent="展示顺序　"+(pos+1)+" / "+slides.length;
    prev.disabled=pos===0;next.disabled=pos===slides.length-1;
    slides.forEach((s,i)=>{
      const choice=choices.get(s);
      choice.children[0].textContent="轮播 "+(i+1);choice.children[1].textContent=s.name || "未命名";choice.children[2].textContent=s.line || "待填写标题";
      choice.setAttribute("aria-pressed",String(s===slide));
      if(pick.children[i]!==choice)pick.insertBefore(choice,pick.children[i]||null);
      const dot=dots.get(s);dot.setAttribute("aria-label","预览"+s.name);dot.setAttribute("aria-pressed",String(s===slide));
      const strip=$(".he-dots");if(strip.children[i]!==dot)strip.insertBefore(dot,strip.children[i]||null);
    });
    setImage($(".he-appbar img"),data.logo);$(".he-appbar b").textContent=data.name;$(".he-appbar small").textContent=data.tagline;
    $(".he-endorsement").textContent=data.endorsement;$(".he-partners span").textContent=data.partners;
    const sponsor=$(".he-sponsor");sponsor.hidden=slide.id!=="sponsor";sponsor.replaceChildren(el("b",data.sponsor),el("small",data.sponsor_caption));
    $(".he-stamp").hidden=slide.id!=="shop";$(".he-poster").dataset.template=slide.id;setImage($(".he-art"),slide.image);
    $(".he-poster").classList.toggle("he-custom",slide.id.startsWith("custom-"));
    $(".he-copy small").textContent=slide.kicker;$(".he-copy strong").textContent=slide.line;
    if(slide.id.startsWith("custom-") && slide.line.endsWith("，")){
      $(".he-copy strong").replaceChildren(slide.line.slice(0,-1),el("em","，"));
    }
    $(".he-copy div").replaceChildren(slide.prefix,el("em",slide.highlight));$(".he-copy p").textContent=slide.description;
    $(".he-actions").replaceChildren(...["primary","secondary"].map(key=>{
      const target=el("span",slide[key]);
      editTarget(target,"编辑按钮："+slide[key],()=>editPreviewField("banners",key+"_target"));
      return target;
    }));
    $(".he-perks").replaceChildren(...slide.features.map((f,i)=>{
      const box=el("div");box.append(el("b",f.title),el("small",f.detail));
      editTarget(box,"编辑卖点："+f.title,()=>editPreviewField("banners","title",i));return box;
    }));

  }
  function editPreviewField(section,key,featureIndex) {
    select(section);
    let container=section==="banners"?editors.get(slide):panes[section];
    if(featureIndex!=null) container=container.querySelectorAll(".he-feature")[featureIndex];
    const input=container.querySelector('[name="'+key+'"]');
    for(let node=input.parentElement;node && node!==form;node=node.parentElement) {
      if(node.tagName==="DETAILS")node.open=true;
    }
    input.focus(); input.scrollIntoView({block:"nearest"});
  }
  function editTarget(node,title,fn) {
    node.tabIndex=0;node.setAttribute("role","button");
    node.setAttribute("aria-label",title);node.title=title;node.classList.add("he-editable");
    node.onclick=fn;
    node.onkeydown=e=>{if(e.key==="Enter" || e.key===" "){e.preventDefault();fn();}};
  }
  editTarget($(".he-appbar"),"编辑品牌资料",()=>editPreviewField("brand","name"));
  editTarget($(".he-endorsement"),"编辑联合推荐说明",()=>editPreviewField("brand","endorsement"));
  editTarget($(".he-partners"),"编辑媒体共建单位",()=>editPreviewField("brand","partners"));
  editTarget($(".he-sponsor"),"编辑冠名资料",()=>editPreviewField("brand","sponsor"));
  editTarget($(".he-copy"),"编辑轮播文案",()=>editPreviewField("banners","line"));
  editTarget($(".he-fresh h3"),"编辑最新作品规则",()=>editPreviewField("feed","feed_limit"));
  select(tab);
  drawWorks();
  api("/works/feed",{params:{order:"latest",prioritize_recommended:false,limit:40}}).then(rows=>{works=rows;feedMessage="暂无已审核作品";}).catch(()=>{feedMessage="暂时无法读取作品";}).finally(()=>{if(root.isConnected)drawWorks();});
  form.onsubmit=async e=>{
    e.preventDefault();if(saving || save.disabled)return;
    const invalid=Array.from(form.elements).find(input=>input.willValidate && !input.validity.valid);
    if(invalid){
      const section=invalid.closest("[data-section]").dataset.section;
      const id=invalid.closest("[data-slide]")?.dataset.slide;
      select(section,slides.find(s=>s.id===id)||slide);
      for(let n=invalid.parentElement;n && n!==form;n=n.parentElement)if(n.tagName==="DETAILS")n.open=true;
      invalid.reportValidity();return;
    }
    saving=true;form.inert=true;refresh();
    try {
      const saved=await api("/admin/content/brand",{method:"PUT",body:{revision,content:data}});
      revision=saved.revision;baseline=JSON.stringify(data);error.hidden=true;toast("首页配置已发布");
    } catch(err){error.textContent=err.message;error.hidden=false;error.scrollIntoView({block:"nearest"});}
    finally{saving=false;form.inert=false;if(root.isConnected)refresh();}
  };
  $("[data-history]").onclick=e=>busy(e.currentTarget,error,async()=>{
    const rows=await api("/admin/content/brand/versions");
    if(!root.isConnected)return;
    const dialog=document.querySelector("#dialog");
    const box=el("form");box.method="dialog";box.append(el("h2","发布历史"));
    if(!rows.length)box.append(el("p","暂无历史版本","hint"));
    for(const row of rows){
      const details=el("details");details.append(el("summary",row.revision?"版本 "+row.revision:"初始版本"));
      function describe(obj,parent){
        const list=el("dl",null,"he-history");
        parent.append(list);
        for(const [key,value] of Object.entries(obj)){
          if(key==="id")continue;
          if(Array.isArray(value)){
            const nested=el("details");nested.append(el("summary",key==="banners"?"轮播内容":"底部卖点"));
            value.forEach(item=>{nested.append(el("h3",item.name||item.title));describe(item,nested);});
            parent.append(nested);
          }else{
            list.append(el("dt",key==="name" && obj.id?"轮播名称":titles[key]||key),el("dd",destinations[value]||String(value)||"未设置"));
          }
        }
      }
      describe(row.content,details);box.append(details);
    }
    box.append(button("关闭",()=>dialog.close()));dialog.replaceChildren(box);dialog.showModal();
  });
}
