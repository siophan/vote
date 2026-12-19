async function financePanel({main,api,esc,busy,toast,fmtTime,admin}) {
  const base = '/admin/opc/finance'
  const root = document.createElement('section')
  root.className='opc-overview finance'
  main.replaceChildren(root)
  const $ = s => root.querySelector(s)
  const dlg = document.querySelector('#dialog')
  const money = n => '¥'+(n/100).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})
  const badge = (text,ok) => `<span class="opc-state ${ok?'settled':''}">${esc(text)}</span>`
  const table = (cols,rows) => `<div class="opc-scroll"><table><thead><tr>${cols.map(c=>'<th>'+c+'</th>').join('')}</tr></thead>
    <tbody>${rows.join('')}</tbody></table></div>`
  const metrics = values=>`<div class="fin-metrics">${values.map(([label,val])=>`<div><small>${label}</small><b>${esc(val)}</b></div>`).join('')}</div>`
  const oid = Number(new URLSearchParams(location.hash.split('?')[1]).get('order')) || ''
  root.innerHTML=`<header class="page-head"><div><h1>分润结算与对账</h1><p class="hint">北京时间每月 10 日起，结算上月及更早已过退货期的订单。</p></div>
    <div class="actions"><a class="btn" href="#opc">推广角色与流水</a>${admin?'<button class="btn primary" data-close-month>补跑本月结算</button>':''}</div></header>
    <section class="opc-sheet">
      <header><div class="actions"><button class="btn primary" data-orders>订单核算</button><button class="btn" data-bills>月度对账单</button></div>
      <button data-export class="btn">导出 Excel</button></header>
      <form class="fin-filter">
        <label>推广角色<select name="pid"><option value="">全部角色</option></select></label>
        <label>订单号<input type="number" name="order_id" min="1" value="${oid}" placeholder="输入订单号"></label>
        <label>分润状态<select name="status"><option value="">全部状态</option><option value="waiting">待过退货期</option><option value="ready">待结算</option><option value="pending_hold">暂挂</option><option value="settled">已结算</option><option value="adjusting">下期冲回</option><option value="reversed">已退款或取消</option><option value="excluded">不计分润</option><option value="unpaid">未支付</option></select></label>
        <label hidden>结算月份<input name="period" type="month"></label><button class="btn">查询</button>
      </form>
      <p class="hint" data-help></p><div data-list></div>
      <footer class="actions"><button class="btn small" data-prev>上一页</button><span></span><button class="btn small" data-next>下一页</button></footer>
    </section>`
  const form=$('form'),list=$('[data-list]')
  let bills=false,offset=0,seq=0,filter={}
  const filters=()=>bills?{pid:form.pid.value,period:form.period.value}:
    {pid:form.pid.value,order_id:form.order_id.value,status:form.status.value}
  function orderRows(rows) {
    return table(['订单 / 商品','来源','商品实收','供货成本','物流支出','已退款','净利润','状态','操作'],rows.map(r=>`<tr>
      <td><b>#${r.id}</b><small>${esc(r.product)}</small></td><td>${esc(r.manager_name||r.channel_name||'自然用户')}<small>${r.tier?r.tier+' 档 · ':''}规则 V${r.revision}</small></td>
      <td>${r.paid_at?money(r.receipt):'—'}</td><td>${money(r.cost)}</td><td>${money(r.shipping)}<small>${r.shipping_source==='none'?'未发货':r.shipping_source==='template'?'模板回填':'实际运费'}</small></td>
      <td>${money(r.refunded)}</td><td><b>${r.paid_at?money(r.profit):'—'}</b></td><td>${badge(r.label,r.status==='settled')}</td>
      <td><button class="btn small" data-order="${r.id}">计算明细</button></td></tr>`))
  }
  const payee = b => b.owner_user_id ? '收款会员 #' + b.owner_user_id : '未关联收款会员，暂挂'
  function billRows(rows) {
    return table(['账期','推广者','本期变动','往期结转','应结合计','状态','打款凭证','操作'], rows.map(b=>`<tr>
      <td>${esc(b.period)}</td><td><b>${esc(b.name)}</b><small>${b.role==='OPC_MANAGER'?'主理人':'渠道商'} #${b.pid}</small><small>${payee(b)}</small></td>
      <td>${money(b.amount)}</td><td>${money(b.carry)}</td><td><b>${money(b.due)}</b></td><td>${badge(b.label,b.state==='paid')}</td>
      <td>${esc(b.reference||'—')}</td><td><button class="btn small" data-bill="${b.id}">查看账单</button></td></tr>`))
  }
  async function load(start=0) {
    const key=++seq
    offset=start
    if(!start) filter=filters()
    $('[data-orders]').classList.toggle('primary',!bills)
    $('[data-bills]').classList.toggle('primary',bills)
    $('[data-export]').hidden=bills
    form.order_id.parentElement.hidden=form.status.parentElement.hidden=bills
    form.period.parentElement.hidden=!bills
    $('[data-help]').textContent=bills?'按推广角色独立出账。负额抵扣后续分润，打款凭证在实际支付后登记。':'仅展示启用新规则后的现金订单。商品实收已扣优惠及用户运费，未录入实际运费时采用下单时的模板。'
    list.textContent='正在查询…'
    $('[data-prev]').disabled=$('[data-next]').disabled=true
    try {
      const result=await api(base+(bills?'/bills':'/orders'),{params:{...filter,offset}})
      if(key!==seq)return
      list.innerHTML=result.items.length?(bills?billRows:orderRows)(result.items):
        `<div class="opc-empty"><strong>${bills?'暂无符合条件的账单':'暂无符合条件的现金订单'}</strong><p>${bills?'结算后可在这里审核并登记打款。':'旧订单请到「推广角色与流水」查看。'}</p></div>`
      $('[data-prev]').disabled=!offset
      $('[data-next]').disabled=!result.more
      $('footer span').textContent='第 '+(1+offset/30)+' 页'
    } catch(e){if(key===seq)list.textContent=e.message}
  }
  async function download(bid) {
    const blob=await api(base+'/export',{method:'POST',params:bid?{bid}:filter})
    const link=document.createElement('a')
    link.href=URL.createObjectURL(blob)
    link.download=bid?'分润账单-'+bid+'.xlsx':'订单核算.xlsx'
    link.click()
    setTimeout(()=>URL.revokeObjectURL(link.href),30000)
  }
  function open(title,body) {
    if(!root.isConnected)return
    dlg.innerHTML=`<section class="fin-dialog"><header><h2>${esc(title)}</h2><button class="btn small" data-exit>关闭</button></header>${body}<p class="error" hidden></p></section>`
    dlg.querySelector('[data-exit]').onclick=()=>dlg.close()
    if(!dlg.open)dlg.showModal()
  }
  async function showOrder(id) {
    const path=base+'/orders/'+id,r=await api(path)
    const editable=['completed','shipped','pending_shipment'].includes(r.order_status)
    const freight=r.shipping_source==='actual'
    open('订单 #'+id+' · '+r.label,`<p>${esc(r.product)} · 规则 V${r.revision} · ${r.abnormal_payment?'异常支付，按微信核实的实收金额展示':r.paid_at?'支付于 '+fmtTime(r.paid_at):'未支付，仅展示报价'}</p>
      ${metrics([['商品金额',money(r.gross)],['小红花抵扣',money(r.deduct)],[r.quoted_paid!=null?'含运费应付':'含运费实付',money(r.quoted_paid??r.paid)],['用户运费',money(r.quoted_freight??r.freight)]])}
      ${r.abnormal_payment ? `<div class="fin-calc">异常支付实收 ${money(r.paid)} · 已退 ${money(r.refunded)} · 不计入销售及分润</div>` :
      !r.paid_at ? '<div class="fin-calc">尚未收款，本单不计入实收、成本及利润。</div>' :
      `<div class="fin-calc">商品实收 ${money(r.receipt)} − 供货成本 ${money(r.cost)} − ${freight?'实际运费':'模板运费'} ${money(r.shipping)} − 已退 ${money(r.refunded)}<br><b>订单净利润　${money(r.profit)}</b></div>`}
      <p>${esc(r.manager_name||'无主理人')} ${r.tier?r.tier+' 档':''} · ${esc(r.channel_name||(r.manager?'渠道待分配':'无渠道'))} · ${r.return_end?'退货期至 '+fmtTime(r.return_end):'确认收货后起算 7 天'}</p>
      ${metrics([['平台',money(r.platform_amt)],['风险池',money(r.risk_amt)],['主理人 '+r.manager_rate+'%',money(r.manager_amt)],['渠道 '+r.channel_rate+'%',money(r.channel_amt)]])}
      ${r.postings.length?'<h3>已入账变动</h3>'+table(['账期','净利润','主理人','渠道'],r.postings.map(p=>`<tr><td>${p.period}</td><td>${money(p.net_profit)}</td><td>${money(p.manager_amt)}</td><td>${money(p.channel_amt)}</td></tr>`)):''}
      ${r.changes.map(c=>`<p class="hint">${fmtTime(c.at)} · ${c.kind==='shipping'?'实际运费':'已退款'} ${money(c.amount)}${c.recorded_amount != null?'（历史记录 '+money(c.recorded_amount)+'，请核对）':''} · ${esc(c.reference)} · ${esc(c.note)} · ${c.actor?'操作员 #'+c.actor:'系统'}</p>`).join('')}
      ${editable&&(!r.period||admin)?`<form class="fin-filter">
        <label>登记项目<select name="kind">${r.period?'':'<option value="shipping">实际运费</option>'}${admin?'<option value="partial">已核实部分退款</option>':''}</select></label>
        <label>本次金额（元）<input name="amount" required inputmode="decimal" pattern="[0-9]+([.][0-9]{1,2})?"></label>
        <label>唯一凭证编号<input name="reference" maxlength="80" required></label><label>核实说明<input name="note" maxlength="200" required></label>
        <button class="btn primary">保存登记</button></form><p class="hint">实际运费按整单录入。部分退款只登记已实际退回的金额，不触发付款，后续退清会扣除已退金额。</p>`:''}`)
    const f=dlg.querySelector('form')
    if(f)f.onsubmit=e=>{
      e.preventDefault()
      const body=Object.fromEntries(new FormData(f))
      body.amount=Math.round(Number(body.amount)*100)
      body.before=freight?r.shipping:null
      if(!confirm((body.kind==='partial'?'确认已经退回并登记 ':'确认整单实际运费为 ')+money(body.amount)+'？'))return
      busy(e.submitter,dlg.querySelector('.error'),async()=>{
        await api(path,{method:'POST',body})
        dlg.close();toast('登记成功');await load(offset)
      })
    }
  }
  async function showBill(id) {
    const path=base+'/bills/'+id,{bill:b,items}=await api(path)
    const approve=b.state==='pending'
    const changed=b.owner_user_id!==b.current_user_id
    const warning=changed?'推广身份已改绑，当前关联会员 '+(b.current_user_id?'#'+b.current_user_id:'未设置')+'。请按原账单核对收款人。':''
    open(b.period+' · '+b.name,`<p>${badge(b.label,b.state==='paid')}　${b.role==='OPC_MANAGER'?'主理人':'渠道商'} #${b.pid}　<b>${payee(b)}</b></p><p class="hint">${warning}</p>
      ${metrics([['本期变动',money(b.amount)],['上期结转',money(b.carry)],['应结合计',money(b.due)]])}
      ${table(['订单','类型','规则','档位','净利变动','比例','应结变动'],items.map(i=>`<tr><td>#${i.order}</td><td>${i.kind}</td><td>V${i.revision}</td><td>${i.tier||'自营'}</td><td>${money(i.profit)}</td><td>${i.rate}%</td><td>${money(i.amount)}</td></tr>`))}
      <p class="hint">${b.reviewed_by?'审核人 #'+b.reviewed_by+' · '+fmtTime(b.reviewed_at):'审核前请核对订单明细。'} ${b.paid_at?'　打款登记人 #'+b.paid_by+' · '+fmtTime(b.paid_at)+' · '+esc(b.reference):''}</p>
      <div class="actions"><button class="btn" data-xlsx>导出账单 Excel</button>
      ${admin&&b.owner_user_id&&(approve||b.state==='approved')?`${approve?'':'<input aria-label="打款凭证" maxlength="100" placeholder="已完成打款的流水号">'}<button class="btn primary" data-review>${approve?'审核确认':'登记已打款'}</button>`:''}</div>`)
    dlg.querySelector('[data-xlsx]').onclick=e=>busy(e.currentTarget,null,()=>download(id))
    const review=dlg.querySelector('[data-review]')
    if(review)review.onclick=()=>busy(review,dlg.querySelector('.error'),async()=>{
      const reference=dlg.querySelector('input')?.value.trim()||''
      if(!approve&&!reference)throw new Error('请填写实际打款凭证')
      if(!confirm((approve?'确认审核此账单':'确认款项已汇出，仅登记凭证')+' · '+payee(b)+' · '+money(b.due)+'？'+warning))return
      await api(path,{method:'POST',body:{action:approve?'approve':'paid',expected_due:b.due,expected_owner_user_id:b.owner_user_id,expected_current_user_id:b.current_user_id,reference}})
      dlg.close();toast('已记录');await load(offset)
    })
  }
  list.onclick=e=>{
    const b=e.target.closest('button')
    if(b)busy(b,null,()=>b.dataset.bill?showBill(b.dataset.bill):showOrder(b.dataset.order))
  }
  form.onsubmit=e=>{e.preventDefault();load()}
  $('[data-orders]').onclick=()=>{bills=false;load()}
  $('[data-bills]').onclick=()=>{bills=true;load()}
  $('[data-prev]').onclick=()=>load(offset-30)
  $('[data-next]').onclick=()=>load(offset+30)
  $('[data-export]').onclick=e=>busy(e.currentTarget,null,()=>download())
  if(admin)$('[data-close-month]').onclick=e=>busy(e.currentTarget,null,async()=>{
    if(!confirm('按北京时间补跑本月结算？同一月份只生成一次，不发起打款。'))return
    const result=await api(base+'/close',{method:'POST'})
    toast(result.message); bills=true; await load()
  })
  const actors=await api('/admin/opc/promoters')
  for(const p of actors.items)form.pid.add(new Option(p.name+' #'+p.id,p.id))
  await load()
}
