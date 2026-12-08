function contentEditor({main, api, busy, toast}, names) {
  const titles = {levels:"等级成长",faq:"常见问题",user:"用户协议",privacy:"隐私政策"};
  const labels = {threshold:"成长值门槛",name:"名称",title:"标题",items:"条目",q:"问题",a:"解答",updated:"更新日期",intro:"引言",sections:"章节",h:"章节标题",p:"正文段落"};
  const templates = {levels:{name:"",threshold:0},sections:{h:"",p:[""]},p:""};
  const make=(tag,text)=>{const el=document.createElement(tag); if(text!=null)el.textContent=text;return el;};
  const root=make("section"),menu=make("div"),panel=make("form");
  main.replaceChildren(root); root.append(make("h1",titles[names[0]]),menu,panel);
  panel.className="panel";menu.className="toolbar";
  let current, data, revision, ticket=0;
  function action(label,fn){const b=make("button",label);b.type="button";b.className="btn small";b.onclick=fn;return b;}
  function field(parent,key,container){
    const val=parent[key], label=labels[key] || "";
    if(Array.isArray(val)){
      const box=make("fieldset");box.append(make("legend",label));container.append(box);
      val.forEach((row,i)=>{
        const line=make("fieldset");box.append(line);line.append(make("legend",String(i+1)));
        if(typeof row==="object")Object.keys(row).forEach(k=>field(row,k,line));
        else field(val,i,line);
        const swap=(a,b)=>{[val[a],val[b]]=[val[b],val[a]];draw();};
        if(i)line.append(action("上移",()=>swap(i,i-1)));
        if(i<val.length-1)line.append(action("下移",()=>swap(i,i+1)));
        line.append(action("删除",()=>{val.splice(i,1);draw();}));
      });
      const template=templates[key==="items"?current:key];
      if(template!==undefined)box.append(action("添加",()=>{val.push(structuredClone(template));draw();}));
      return;
    }
    const wrap=make("label",label);
    const el=make(typeof val==="number"?"input":"textarea");
    if(typeof val==="number")el.type="number";
    if(el.tagName==="TEXTAREA")el.rows=String(val).length>70?3:1;
    el.value=val;el.oninput=()=>{parent[key]=typeof val==="number"?Number(el.value):el.value;};
    wrap.append(el);container.append(wrap);
  }
  function drawFaq(){
    const items=data.items;
    const bar=make("div");bar.className="page-head";
    bar.append(make("h2","大家常问的几件事"),make("small",items.length+" 条问答 · 版本 "+revision));
    panel.append(bar);
    items.forEach((row,index)=>{
      const card=make("fieldset"), controls=make("div");
      card.className="faq-editor-card";controls.className="actions";
      card.append(make("legend","问答 "+(index+1)));panel.append(card);
      for(const [key,title] of [["q","问题"],["a","回答"]]){
        const label=make("label",title), input=make(key==="q"?"input":"textarea");
        input.value=row[key];input.required=true;input.maxLength=4000;
        if(key==="a")input.rows=3;
        input.oninput=()=>{row[key]=input.value;input.setCustomValidity(input.value.trim()?"":"请填写"+title);};
        label.append(input);card.append(label);
      }
      function move(step){
        const dest=index+step;
        [items[index],items[dest]]=[items[dest],items[index]];draw();
      }
      const up=action("上移",()=>move(-1)),down=action("下移",()=>move(1));
      up.disabled=index===0;down.disabled=index===items.length-1;
      controls.append(up,down,action("删除",()=>{items.splice(index,1);draw();}));card.append(controls);
    });
    const add=action("新增问答",()=>{
      items.push({q:"",a:""});draw();
      panel.querySelector(".faq-editor-card:last-of-type input").focus();
    });
    add.disabled=items.length>=60;panel.append(add);
  }
  function draw(){
    panel.replaceChildren();
    if(current==="faq")drawFaq();
    else{
      panel.append(make("h2",titles[current]+" · 版本 "+revision));
      Object.keys(data).forEach(k=>field(data,k,panel));
    }
    const save=make("button","保存并发布");save.type="submit";save.className="btn primary";panel.append(save);
    const history=make("div");
    panel.append(action("历史版本",()=>busy(null,null,async()=>{
      const rows=await api("/admin/content/"+current+"/versions");history.replaceChildren();
      rows.forEach(r=>{const v=make("details");v.append(make("summary","版本 "+r.revision),make("pre",JSON.stringify(r.content,null,2)));history.append(v);});
      if(!rows.length)history.textContent="暂无历史版本";
    })),history);
  }
  async function select(name){
    const seq=++ticket;panel.replaceChildren();current=name;
    root.querySelector("h1").textContent=titles[name];
    for(const b of menu.children)b.setAttribute("aria-pressed",String(b.textContent===titles[name]));
    const row=await api("/admin/content/"+name);
    if(!root.isConnected || seq!==ticket)return;
    data=row.content;revision=row.revision;draw();
  }
  panel.onsubmit=e=>{e.preventDefault();const name=current;busy(e.submitter,null,async()=>{
    panel.inert=true;menu.inert=true;
    try{
      const saved=await api("/admin/content/"+name,{method:"PUT",body:{revision,content:data}});
      if(root.isConnected && current===name){revision=saved.revision;data=saved.content;draw();toast("已发布");}
    }finally{panel.inert=false;menu.inert=false;}
  });};
  names.forEach(name=>menu.append(action(titles[name],()=>busy(null,null,()=>select(name)))));
  return select(names[0]);
}
