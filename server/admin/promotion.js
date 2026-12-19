function promotionDialog(actor, {api, esc, busy, toast}) {
  const dlg = document.querySelector('#dialog')
  const source = actor.promotion_source
  const type = actor.type === 'CHANNEL_CENTER' ? '渠道服务中心' : 'OPC 主理人'
  const path = 'pages/home/home?src=' + source
  const base = '/admin/opc/promoters/' + actor.id + '/sources'
  const date = v => v ? new Date(v).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai',hour12:false}) : '—'
  const origins = {code:'服务编号',direct:'推广码',share:'转发'}
  const states = {pending_shipment:'待发货',shipped:'待收货',completed:'已完成',refunding:'退款中',refunded:'已退款',cancelled:'已取消'}
  const cols = {
    users:['会员 ID','昵称','来源','归属状态','来源登记 / 生效时间','首次投稿','有效期至'],
    history:['会员 ID','来源','归属变动','记录时间','订单号'],
    orders:['订单号','会员 ID','支付时间','实付（元）','订单状态']
  }
  function row(v,r) {
    if (v === 'history') return [r.uid, origins[r.origin] || '—', r.action === 'captured' ? '登记来源' : '首单生效', date(r.at), r.order || '—']
    return v === 'users' ? [r.uid,r.name,origins[r.origin] || '历史绑定',r.state,date(r.start),date(r.participated),date(r.until)] :
      [r.order,r.uid,date(r.paid),(r.amount / 100).toFixed(2),states[r.status] || r.status]
  }
  dlg.innerHTML = `<section class="promo-detail">
    <header><h2>推广码与归属</h2><button class="btn small" data-close>关闭</button></header>
    <div class="promo-card">
      <div class="promo-image"></div>
      <div class="promo-meta"><h3>${esc(actor.name)} · ${type}</h3>
        <p>服务编号 <code>${esc(actor.invite_code)}</code>
          <select aria-label="小程序码环境"><option value="trial">体验版</option><option value="release">正式版</option></select></p>
        <p class="hint" data-info></p>
        <div class="actions"><button class="btn primary" data-download disabled>下载小程序码</button>
        <button class="btn" data-copy>复制小程序路径</button></div></div>
    </div>
    <div class="promo-tabs"><div class="actions"><button class="btn" data-users>归属用户</button>
      <button class="btn" data-orders>归属订单</button><button class="btn" data-history>归属记录</button></div>
      <button class="btn" data-export>导出明细 CSV</button></div>
    <div class="promo-list"></div>
    <footer><span>首笔现金订单支付后生效 · 归属期 12 个月</span>
    <div class="actions"><button class="btn small" data-prev>上一页</button>
    <span data-page></span><button class="btn small" data-next>下一页</button></div></footer></section>`
  const root = dlg.firstElementChild
  const el = s => root.querySelector(s)
  el('[data-close]').onclick = () => dlg.close()
  dlg.showModal()
  const env = el('select'), dl = el('[data-download]'), copy = el('[data-copy]')
  const image = el('.promo-image')
  function loadCode() {
    dl.disabled = true
    copy.disabled = env.disabled = !source
    if (!source) {
      image.textContent = '推广已暂停'
      el('[data-info]').textContent = '暂停期间无法新增绑定，可查看历史记录。'
      return
    }
    el('[data-info]').textContent = env.value === 'trial' ? '仅限体验成员。复制的路径需配合对应版本使用。' : '面向正式版，请在发布后扫码验证。'
    const pic = new Image()
    image.textContent = '正在获取小程序码…'
    const version = env.value
    pic.onload = () => {
      if (env.value !== version) return
      image.replaceChildren(pic)
      dl.disabled = false
    }
    pic.onerror = () => {
      if (env.value !== version) return
      const retry = document.createElement('button')
      retry.className = 'btn small'
      retry.textContent = '重新获取'
      retry.onclick = loadCode
      image.replaceChildren('出码不可用，请检查微信配置',retry)
    }
    pic.src = '/api/v1/opc/qr/' + source + '?env=' + version
  }
  env.onchange = loadCode
  loadCode()
  function download(blob,name) {
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob)
    link.download = name
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href),30000)
  }
  dl.onclick = () => busy(dl,null,async () => {
    const res = await fetch(image.querySelector('img').src)
    if (!res.ok) throw new Error('下载失败，请刷新后重试')
    const blob = await res.blob()
    download(blob, actor.invite_code + '-' + env.value + (blob.type === 'image/jpeg'?'.jpg':'.png'))
  })
  copy.onclick = () => busy(copy,null,async () => {
    await navigator.clipboard.writeText(path)
    toast('已复制带参小程序路径')
  })
  let view = 'users', offset = 0, seq = 0
  const limit = 20
  async function show(v, start) {
    const n = ++seq
    view = v
    offset = start
    const list = el('.promo-list')
    list.textContent = '正在加载…'
    el('[data-prev]').disabled = el('[data-next]').disabled = true
    for (const tab of ['users','orders','history']) el('[data-'+tab+']').classList.toggle('primary',v === tab)
    try {
      const result = await api(base,{params:{view:v,offset:start,limit}})
      if (n !== seq) return
      const total = result[v]
      el('[data-users]').textContent = '归属用户 ' + result.users
      el('[data-orders]').textContent = '归属订单 ' + result.orders
      el('[data-page]').textContent = total ? (start+1)+'–'+(start+result.items.length)+' / '+total : '共 0 条'
      el('[data-prev]').disabled = start === 0
      el('[data-next]').disabled = start + limit >= total
      list.innerHTML = result.items.length ?
        '<table><thead><tr>' + cols[v].map(c=>'<th>'+c+'</th>').join('') + '</tr></thead><tbody>' +
        result.items.map(r=>'<tr>'+row(v,r).map(c=>'<td>'+esc(c)+'</td>').join('')+'</tr>').join('') +
        '</tbody></table>' : '<div class="promo-note">暂无相关记录</div>'
    } catch (err) { if (n === seq) list.textContent = err.message }
  }
  el('[data-users]').onclick = () => show('users',0)
  el('[data-orders]').onclick = () => show('orders',0)
  el('[data-history]').onclick = () => show('history',0)
  el('[data-prev]').onclick = () => show(view,offset-limit)
  el('[data-next]').onclick = () => show(view,offset+limit)
  el('[data-export]').onclick = e => busy(e.currentTarget,null,async () => {
    const v = view
    const records = [['推广者','身份','专属码',...cols[v]]]
    for (let i=0; ; i+=500) {
      const result = await api(base+'/export',{method:'POST',params:{view:v,limit:500,offset:i}})
      for (const r of result.items) records.push([actor.name,type,actor.invite_code,...row(v,r)])
      if (i+500 >= result[v] || !result.items.length) break
    }
    const field = value => '"' + String(value).replace(/^(?=\s*[=+@-])/,"'").replaceAll('"','""') + '"'
    const csv = records.map(r=>r.map(field).join(',')).join('\r\n')
    download(new Blob(['\uFEFF',csv],{type:'text/csv;charset=utf-8'}),actor.invite_code+'-'+v+'.csv')
  })
  show(view,0)
}
