// node scripts/test-share.cjs — no network or WeChat credentials
const assert = require('node:assert/strict')
const { test } = require('node:test')
const base = require('node:path').resolve(__dirname, '../miniprogram') + '/'
const source = 'A'.repeat(27)
const store = new Map()
const load = name => require(base + name)

function start(clear = true) {
  if (clear) store.clear()
  for (const key of Object.keys(require.cache)) {
    if (key.startsWith(require('node:path').resolve(__dirname, '../miniprogram'))) delete require.cache[key]
  }
  let app, page
  const calls = []
  global.wx = {
    getStorageSync: k => store.get(k),
    setStorageSync: (k, v) => store.set(k, v),
    removeStorageSync: k => store.delete(k),
    getDeviceInfo: () => ({ platform: 'devtools' }),
    request: req => calls.push(req),
    showToast() {}
  }
  global.App = a => { app = a }
  global.getApp = () => app
  global.Page = p => { page = p }
  load('app')
  load('pages/home/home')
  const auth = load('utils/auth')
  const share = load('utils/share')
  const reply = (suffix, data) => {
    const i = calls.findIndex(c => c.url.endsWith(suffix))
    assert.ok(i >= 0, suffix)
    const req = calls.splice(i, 1)[0]
    req.success({statusCode: 200, data})
    return req.data
  }
  return {app, page, auth, share, reply, calls}
}

test('a late 401 cannot replay a scan on a different account', async () => {
  const {app, auth, calls} = start()
  store.set('lhl_token', 'first')
  auth.setUser({id: 12})
  app.captureInviteCode({query: {src: source}})
  await new Promise(resolve => setImmediate(resolve))
  const request = calls.shift()
  auth.logout()
  store.set('lhl_token', 'second')
  auth.setUser({id: 13})
  request.success({statusCode: 401, data: {detail: 'expired'}})
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(calls.length, 0)
  assert.equal(auth.getToken(), 'second')
  assert.equal(app.globalData.user.id, 13)
})

test('cold start uses the last confirmed source for this account only', () => {
  const {auth} = start()
  store.set('lhl_token', 'mock')
  auth.setUser({id: 12, share_source: source})
  const cold = start(false)
  assert.ok(cold.page.onShareAppMessage().path.includes('src=' + source))
  cold.auth.logout()
  assert.equal(cold.page.onShareAppMessage().path, '/pages/home/home')
  cold.auth.setUser({id: 13, share_source: null})
  assert.equal(cold.page.onShareAppMessage().path, '/pages/home/home?from=13')
})

test('older home response cannot undo a successful binding', async () => {
  const {app, page, auth, reply} = start()
  store.set('lhl_token', 'mock')
  auth.setUser({id: 12, share_source: null})
  load('utils/ui').syncTab = () => {}
  app.captureInviteCode({query: {src: source}})
  page.onShow.call({startRotation(){}, scrollToRequestedEvents(){}})
  const sharing = page.onShareAppMessage()
  await new Promise(resolve => setImmediate(resolve))
  reply('/opc/bind', {state: 'pending', share_source: source})
  await app.recordingSource
  reply('/me', {id: 12, share_source: null})
  await new Promise(resolve => setImmediate(resolve))
  assert.ok(page.onShareAppMessage().path.includes('src=' + source))
  assert.ok((await sharing.promise).path.includes('src=' + source))
})

test('poster code and direct scan survive either entry order and restart', () => {
  const code = {query: {scene: 'i%3DLH123'}}
  const scan = {query: {scene: 's%3D' + source}}
  for (const pair of [[code,scan],[scan,code]]) {
    const {app} = start()
    for (const opt of pair) app.onLaunch(opt)
    const saved = start(false).share.readEntry()
    assert.equal(saved.invite_code, 'LH123')
    assert.equal(saved.source, source)
  }
})

test('ordinary guest invite persists until registration but not logout', async () => {
  start().app.onLaunch({query: {from: '23'}})
  const {auth, reply, share} = start(false)
  const pending = auth.login()
  await new Promise(resolve => setImmediate(resolve))
  const data = reply('/auth/login', {token: 'mock', user: {id: 35}})
  await pending
  assert.equal(data.personal_from, 23)
  assert.deepEqual(share.readEntry(), {})
  auth.logout()
  assert.deepEqual(start(false).share.readEntry(), {})
})

test('a signed friend card after a direct scan retains both entries across restart', async () => {
  const {app} = start()
  const friend = 'B'.repeat(27)
  app.onLaunch({query: {src:source}})
  app.onShow({query: {src:friend, from:23}})
  const {auth,reply,share} = start(false)
  const pending = auth.login()
  await new Promise(resolve => setImmediate(resolve))
  const sent = reply('/auth/login', {token:'mock',user:{id:35}})
  await pending
  assert.deepEqual(sent.entries,[{source},{source:friend}])
  assert.equal(sent.personal_from,undefined)
  assert.deepEqual(share.readEntry(),{})
})

test('a rejected old code cannot clear a newer scan', async () => {
  const {app,auth,share,calls,reply} = start()
  store.set('lhl_token','mock')
  auth.setUser({id:12})
  app.captureInviteCode({query:{invite_code:'INVALID'}})
  await new Promise(resolve => setImmediate(resolve))
  app.captureInviteCode({query:{src:source}})
  const pending = app.recordingSource
  calls.shift().success({statusCode:400,data:{detail:'invalid'}})
  await new Promise(resolve => setImmediate(resolve))
  const sent = reply('/opc/bind',{state:'pending',share_source:source})
  assert.deepEqual(sent.entries,[{source}])
  await pending
  assert.deepEqual(share.readEntry(),{})
})

for (const statusCode of [401,200]) {
  test('late order response ' + statusCode + ' cannot continue under a different account', async () => {
    const {auth,calls} = start()
    store.set('lhl_token','first')
    auth.setUser({id:12})
    const pending = load('utils/request').post('/orders',{address:{name:'first'}})
    await new Promise(resolve => setImmediate(resolve))
    const original = calls.shift()
    auth.logout()
    store.set('lhl_token','second')
    auth.setUser({id:13})
    original.success({statusCode,data:{id:42}})
    await assert.rejects(pending,err => err.cancelled)
    assert.equal(calls.length,0)
    assert.equal(auth.getToken(),'second')
  })
}

test('checkout clears the previous address and quote on session change', () => {
  const {auth} = start()
  let checkout
  global.Page = p => { checkout = p }
  load('pages/checkout/checkout')
  checkout.setData = patch => Object.assign(checkout.data,patch)
  checkout.quoteToken = 'first'
  checkout.setData({quote:{buyer_id:12},address:{name:'first'}})
  store.set('lhl_token','second')
  auth.setUser({id:13})
  checkout.onShow()
  assert.equal(checkout.data.address,null)
  assert.equal(checkout.data.quote,null)
  assert.match(checkout.data.error,/账号/)
})

const tick = () => new Promise(resolve => setImmediate(resolve))
const quote = {buyer_id:12, cash_total:100, deduct_cash:0, deduct_flowers:0, pay_amount:100, flower_balance:0}

function checkoutPage() {
  const context = start()
  let checkout
  global.Page = p => { checkout = p }
  load('pages/checkout/checkout')
  checkout.setData = patch => Object.assign(checkout.data, patch)
  checkout.productId = 7
  checkout.setData({address:{name:'mock'},product:{id:7,stock:2}})
  store.set('lhl_token','first')
  context.auth.setUser({id:12})
  return {...context,checkout}
}

test('a failed scan blocks the quote and retries the original source on reload', async () => {
  const {app,share,checkout,calls,reply} = checkoutPage()
  app.captureInviteCode({query:{src:source}})
  const failed = assert.rejects(checkout.refreshQuote(), /服务来源/)
  await tick()
  calls.shift().fail()
  await failed
  assert.equal(calls.length,0)
  assert.equal(checkout.data.quote,null)
  assert.equal(share.readEntry().source,source)
  const retry = checkout.refreshQuote()
  await tick()
  assert.equal(reply('/opc/bind',{state:'pending',share_source:source}).source,source)
  await tick()
  reply('/orders/quote',{...quote,pending_promoter:'M',source_version:'verified'})
  await retry
  assert.equal(checkout.data.quote.source_version,'verified')
  assert.deepEqual(share.readEntry(),{})
})

test('a scan after a valid quote must also finish before order submission', async () => {
  const {app,checkout,calls,share} = checkoutPage()
  checkout.quoteToken = 'first'
  checkout.setData({quote})
  app.captureInviteCode({query:{src:source}})
  const attempt = checkout.submit()
  await tick()
  calls.shift().success({statusCode:503,data:{}})
  await attempt
  assert.equal(calls.length,0)
  assert.equal(checkout.data.submitting,false)
  assert.equal(share.readEntry().source,source)
})

test('changing accounts starts a new scan without waiting for the previous request', async () => {
  const {app,auth,share,calls,reply} = checkoutPage()
  app.captureInviteCode({query:{src:source}})
  await tick()
  const first = calls.shift()
  auth.logout()
  store.set('lhl_token','second')
  auth.setUser({id:13})
  const next = 'B'.repeat(27)
  const second = app.captureInviteCode({query:{src:next}})
  await tick()
  assert.equal(calls.length,1)
  assert.equal(calls[0].header.Authorization,'Bearer second')
  first.success({statusCode:200,data:{state:'pending',share_source:source}})
  await tick()
  assert.equal(app.recordingSource,second)
  assert.equal(share.readEntry().source,next)
  assert.equal(reply('/opc/bind',{state:'pending',share_source:next}).source,next)
  await second
  assert.equal(app.globalData.user.share_source,next)
  assert.deepEqual(share.readEntry(),{})
})

for (const query of [{src:'B'.repeat(27),from:23},{from:23},{invite_code:'LH23'}]) {
  test('invitation during login persists through a failed request: '+Object.keys(query)[0], async () => {
    const {app,auth,calls,reply,share} = start()
    app.onLaunch({query:{src:source}})
    const pending = auth.login()
    await tick()
    app.onShow({query})
    const login = reply('/auth/login',{token:'first',user:{id:35},signup_ticket:'signup'})
    assert.deepEqual(login.entries,[{source}])
    await pending
    await tick()
    const issued = calls.shift()
    assert.equal(issued.data.signup_ticket,'signup')
    if (query.src) assert.equal(issued.data.source,query.src)
    else if (query.from) assert.equal(issued.data.personal_from,23)
    else assert.equal(issued.data.invite_code,query.invite_code)
    issued.fail()
    await app.recordingSource
    assert.ok(share.readSignup())
    const restarted = start(false)
    const retry = restarted.app.ensureSource()
    await tick()
    assert.deepEqual(restarted.reply('/opc/bind',{state:'invitation'}),issued.data)
    await retry
    assert.equal(restarted.share.readSignup(),null)
    assert.deepEqual(restarted.share.readEntry(),{})
  })
}

test('first submission waits for the signup invitation even after reconnecting', async () => {
  const {share,reply,calls} = checkoutPage()
  share.rememberEntry({query:{from:7}})
  share.rememberSignup('signup',12)
  const api = load('utils/request')
  const failed = assert.rejects(api.post('/submissions',{}), /邀请登记/)
  await tick()
  assert.equal(calls.length,1)
  assert.ok(calls[0].url.endsWith('/opc/bind'))
  calls.shift().fail()
  await failed
  assert.equal(calls.length,0)
  const retry = api.post('/submissions',{})
  await tick()
  assert.equal(reply('/opc/bind',{state:'invitation'}).personal_from,7)
  await tick()
  reply('/submissions',{id:1})
  assert.equal((await retry).id,1)
  assert.equal(share.readSignup(),null)
})

test('公益支持确认期间切换账号，禁止扣新账号的小红花', async () => {
  const { auth, calls } = start()
  switchUser(auth, 12)
  const mall = loadPage('flower-mall/flower-mall')
  const charity = { id: 5, kind: 'charity', name: '公益项目', price: 1, stock: 1 }
  mall.products = [charity]
  mall.setData({ balance: 9 })
  let confirm
  load('utils/ui').confirm = () => new Promise(resolve => { confirm = resolve })
  const done = mall.redeemAt(charity)
  switchUser(auth, 13)
  confirm(true)
  await done
  assert.equal(calls.length, 0)
  assert.equal(store.has('charity_pending_12_5'), false)
  assert.equal(store.has('charity_pending_13_5'), false)
})

test('缓存不可写时，登录补登记仍绑定当前用户，退出后清空', () => {
  const { auth, share } = start()
  store.set('lhl_token', 'current')
  wx.setStorageSync = () => { throw Error('quota') }
  auth.setUser({ id: 12 })
  share.rememberEntry({ query: { src: source } })
  share.rememberSignup('ticket', 12)
  assert.equal(share.readSignup().source, source)
  auth.logout()
  assert.deepEqual(share.readEntry(), {})
  assert.equal(share.readSignup(), null)
  assert.equal(share.getCachedUserId(), null)
})

test('资料修改和上传头像不能用新账号重试', async () => {
  const { auth, calls } = start()
  switchUser(auth, 12)
  wx.uploadFile = req => calls.push(req)
  const api = load('utils/request')
  const results = Promise.all([
    assert.rejects(api.patch('/me', { nickname: '旧用户' }), err => err.cancelled),
    assert.rejects(api.upload('/me/avatar', 'old.jpg'), err => err.cancelled)
  ])
  await tick()
  assert.equal(calls.length, 2)
  switchUser(auth, 13)
  for (const call of calls.splice(0)) call.success({ statusCode: 401, data: '{}' })
  await results
  assert.equal(calls.length, 0)
  assert.equal(auth.getToken(), 'session-13')
})

function loadPage(name) {
  let p
  global.Page = page => { p = page }
  load('pages/' + name)
  p.setData = patch => Object.assign(p.data, patch)
  return p
}

for (const tab of ['channel', 'manager']) {
  test(`${tab} page uses the signed-in account even with an old preview link`, async () => {
    const { auth, reply, calls } = start()
    wx.getWindowInfo = () => ({ statusBarHeight: 20 })
    switchUser(auth, 7)
    const page = loadPage('opc/index')
    page.onLoad({ tab, preview: '1' })
    const loaded = page.onShow()
    await tick()
    const otherRole = tab === 'channel' ? 'manager' : 'channel_center'
    reply('/me/opc', { [otherRole]: { id: 8 }, statement_roles: [] })
    await loaded
    assert.equal(page.data.activeRole, null)
    assert.equal(page.data.tab, tab)
    assert.equal(calls.length, 0)
    assert.equal(page.onShareAppMessage().path, '/pages/home/home')
  })
}

function switchUser(auth, id) {
  auth.logout()
  store.set('lhl_token', 'session-' + id)
  auth.setUser({ id, flower_balance: 9 })
}

for (const statusCode of [401, 200]) {
  test('注销请求返回 ' + statusCode + ' 时不重发也不清除新账号', async () => {
    const { auth, calls, app } = start()
    switchUser(auth, 12)
    const settings = loadPage('accessibility/index')
    load('utils/ui').confirm = async () => true
    const done = settings.remove()
    await tick()
    const req = calls.shift()
    assert.equal(req.method, 'DELETE')
    assert.ok(req.url.endsWith('/me'))
    switchUser(auth, 13)
    req.success({ statusCode, data: { ok: true } })
    await done
    assert.equal(calls.length, 0)
    assert.equal(auth.getToken(), 'session-13')
    assert.equal(app.globalData.user.id, 13)
  })
}

test('切换账号后，旧的注销确认框失效', async () => {
  const { auth, calls } = start()
  switchUser(auth, 12)
  const settings = loadPage('accessibility/index')
  let confirm
  load('utils/ui').confirm = () => new Promise(resolve => { confirm = resolve })
  const done = settings.remove()
  switchUser(auth, 13)
  confirm(true)
  await done
  assert.equal(calls.length, 0)
  assert.equal(settings.data.busy, false)
})

test('当前账号注销遇到 401 不触发重新登录或自动重试', async () => {
  const { auth, calls } = start()
  switchUser(auth, 12)
  const settings = loadPage('accessibility/index')
  load('utils/ui').confirm = async () => true
  let prompts = 0
  wx.navigateTo = () => { prompts++ }
  const done = settings.remove()
  await tick()
  calls.shift().success({ statusCode: 401, data: {} })
  await done
  assert.equal(prompts, 0)
  assert.equal(calls.length, 0)
  assert.equal(auth.isLoggedIn(), false)
})

test('重叠打卡时，新账号独立领取，旧响应不会改余额或清除新任务', async () => {
  const { auth, app, calls, reply } = start()
  switchUser(auth, 12)
  const old = app.dailyCheckin()
  await tick()
  const previous = calls.shift()
  switchUser(auth, 13)
  const current = app.dailyCheckin()
  await tick()
  assert.equal(calls.length, 1)
  previous.success({ statusCode: 200, data: { flower_balance: 122, bonus: 2 } })
  await old
  assert.equal(app.checkinPromise, current)
  assert.equal(app.globalData.user.flower_balance, 9)
  assert.equal(store.has(auth.CHECKIN_DAY_KEY), false)
  reply('/me/checkin', { flower_balance: 11, bonus: 2 })
  await current
  assert.equal(app.globalData.user.flower_balance, 11)
  assert.equal(store.get(auth.CHECKIN_DAY_KEY).id, 13)
  app.dailyCheckin()
  await tick()
  assert.equal(calls.length, 0)
})

test('解冻后当天仍能打卡', async () => {
  const { auth, app, reply } = start()
  switchUser(auth, 12)
  app.globalData.user.frozen = true
  const frozen = app.dailyCheckin()
  await tick()
  reply('/me/checkin', { bonus: 0, flower_balance: 9 })
  await frozen
  app.globalData.user.frozen = false
  const active = app.dailyCheckin()
  await tick()
  reply('/me/checkin', { bonus: 2, flower_balance: 11 })
  await active
  assert.equal(store.get(auth.CHECKIN_DAY_KEY).id, 12)
})

test('缓存已满时扫码仍会登记，网络错误不能放行下单', async () => {
  const { auth, app, share, calls, reply } = start()
  switchUser(auth, 12)
  const write = wx.setStorageSync
  wx.setStorageSync = (key, value) => {
    if (key === 'lhl_pending_entry_v2') throw Error('quota')
    write(key, value)
  }
  app.captureInviteCode({ query: { src: source } })
  const attempt = assert.rejects(app.ensureSource(), /尚未登记/)
  await tick()
  assert.equal(calls[0].data.source, source)
  calls.shift().fail()
  await attempt
  assert.equal(share.readEntry().source, source)
  const retry = app.ensureSource()
  await tick()
  assert.equal(reply('/opc/bind', { state: 'active', share_source: source }).source, source)
  await retry
  assert.deepEqual(share.readEntry(), {})
})

for (const scan of [false, true]) {
  test('无用户缓存的冷启动分享等待资料恢复，扫码=' + scan, async () => {
    const { app, page, reply } = start()
    store.set('lhl_token', 'current')
    app.onShow({ query: scan ? { src: source } : {} })
    const card = page.onShareAppMessage()
    await tick()
    if (scan) {
      reply('/opc/bind', { state: 'active', share_source: source })
      await tick()
    }
    reply('/me', { id: 23, share_source: source })
    assert.equal((await card.promise).path, '/pages/home/home?src=' + source + '&from=23')
  })
}

test('冷启动分享不使用后来登录的账号', async () => {
  const { app, auth, page, reply } = start()
  store.set('lhl_token', 'current')
  app.onShow({ query: {} })
  const card = page.onShareAppMessage()
  await tick()
  switchUser(auth, 13)
  reply('/me', { id: 23, share_source: source })
  assert.equal((await card.promise).path, '/pages/home/home')
})

for (const failed of [false, true]) {
  test('旧订单请求不能覆盖最新取消结果，旧请求失败=' + failed, async () => {
    const { auth, calls, reply } = start()
    switchUser(auth, 12)
    const orders = loadPage('orders/orders')
    const old = orders.load()
    await tick()
    const slow = calls.shift()
    const latest = orders.load()
    await tick()
    const row = { id: 62, product: { kind: 'goods' }, created_at: '2026-12-18T04:38:42Z', total_price: 300 }
    reply('/me/orders', [{ ...row, status: 'cancelled' }])
    await latest
    if (failed) slow.fail()
    else slow.success({ statusCode: 200, data: [{ ...row, status: 'pending_shipment' }] })
    await old
    assert.equal(orders.data.filteredOrders[0].status, 'cancelled')
    assert.equal(orders.data.filteredOrders[0].canApply, false)
    assert.equal(orders.data.error, '')
  })
}

test('资料加载期间切换账号，旧资料不会进入新表单', async () => {
  const { auth, calls, reply } = start()
  switchUser(auth, 12)
  const profile = loadPage('profile/profile')
  const old = profile.onLoad()
  await tick()
  switchUser(auth, 13)
  reply('/me', { id: 12, nickname: '甲', community: '甲社区' })
  await old
  assert.equal(profile.data.ready, false)
  assert.equal(profile.data.nickname, '')
  await profile.save()
  assert.equal(calls.length, 0)
  const fresh = profile.loadProfile()
  await tick()
  reply('/me', { id: 13, nickname: '乙' })
  await fresh
  assert.equal(profile.data.nickname, '乙')
  assert.equal(profile.data.community, '')
  const saving = profile.save()
  await tick()
  assert.equal(calls[0].header.Authorization, 'Bearer session-13')
  assert.equal(calls[0].data.nickname, '乙')
  calls.shift().fail()
  await saving
})

test('保存资料遇到 401 后清空原表单，重新登录不重用旧资料和头像', async () => {
  const { auth, calls, reply } = start()
  switchUser(auth, 12)
  const profile = loadPage('profile/profile')
  const loading = profile.onLoad()
  await tick()
  reply('/me', { id: 12, nickname: '甲', avatar_url: 'a.jpg', city: '甲市', community: '甲社区' })
  await loading
  const saving = profile.save()
  await tick()
  calls.shift().success({ statusCode: 401, data: {} })
  await saving
  assert.equal(auth.isLoggedIn(), false)
  assert.equal(profile.data.avatarUrl, '')
  assert.equal(profile.data.nickname, '')
  assert.equal(profile.data.community, '')
  assert.deepEqual(profile.data.region, [])
  switchUser(auth, 13)
  wx.uploadFile = req => calls.push(req)
  await profile.save()
  await profile.onChooseAvatar({ detail: { avatarUrl: 'a.jpg' } })
  assert.equal(calls.length, 0)
})

test('冷启动登记重试早于资料恢复完成，分享同时保留新来源与用户编号', async () => {
  const { app, page, calls, reply } = start()
  store.set('lhl_token', 'current')
  app.onShow({ query: { src: source } })
  await tick()
  calls.splice(calls.findIndex(c => c.url.endsWith('/opc/bind')), 1)[0].fail()
  await tick()
  assert.ok(calls.some(c => c.url.endsWith('/me')))
  const retry = app.ensureSource()
  await tick()
  const card = page.onShareAppMessage()
  reply('/opc/bind', { state: 'pending', share_source: source })
  await retry
  reply('/me', { id: 23, share_source: null })
  const expected = '/pages/home/home?src=' + source + '&from=23'
  assert.equal((await card.promise).path, expected)
  assert.equal(page.onShareAppMessage().path, expected)
  assert.equal(start(false).page.onShareAppMessage().path, expected)
})

test('支付提示按订单状态区分，未确认或已关闭不能提示成功', () => {
  start()
  const { paidText } = load('utils/pay')
  for (const status of ['pending_shipment', 'shipped', 'completed']) {
    assert.equal(paidText({ status }), '支付成功')
  }
  for (const [status, message] of Object.entries({
    closed: '关闭', cancelled: '取消', refunding: '退款处理中', refunded: '已退回',
    pending_payment: '确认中', unknown: '确认中'
  })) assert.ok(paidText({ status }).includes(message))
  assert.match(paidText(null), /确认中/)
})

test('订单服务中心不会被确认收货前发出的慢请求覆盖', async () => {
  const { auth, calls, reply } = start()
  switchUser(auth, 12)
  const page = loadPage('order-services/order-services')
  const old = page.loadOrderSummary()
  await tick()
  const slow = calls.shift()
  const current = page.loadOrderSummary()
  await tick()
  const row = { id: 4, cash_total: 800, pay_amount: 700, actual_paid_cents: 650 }
  reply('/me/orders', [{ ...row, status: 'completed' }])
  await current
  slow.success({ statusCode: 200, data: [{ ...row, status: 'shipped' }] })
  await old
  assert.equal(page.data.counts.shipped, 0)
  assert.equal(page.data.recentOrder.status, 'completed')
  assert.equal(page.data.recentOrder.payText, '6.50')
})

test('退出后不显示迟到的旧订单摘要', async () => {
  const { auth, reply } = start()
  switchUser(auth, 12)
  const page = loadPage('order-services/order-services')
  const old = page.loadOrderSummary()
  await tick()
  auth.logout()
  reply('/me/orders', [{ id: 4, status: 'shipped' }])
  await old
  assert.equal(page.data.recentOrder, null)
  assert.equal(page.data.counts.shipped, 0)
})

const pickedAddress = { userName: '甲', telNumber: '13800000001', detailInfo: '甲社区一号楼',
  provinceName: '甲省', cityName: '甲市', countyName: '甲区' }

test('管理页选择的地址用于结算及兑换，换号后清空', async () => {
  const { auth, reply } = start()
  switchUser(auth, 12)
  const page = loadPage('order-services/order-services')
  wx.chooseAddress = opts => opts.success(pickedAddress)
  await page.manageAddress()
  const saved = auth.getDeliveryAddress()
  assert.equal(saved.phone, pickedAddress.telNumber)
  assert.ok(!JSON.stringify([...store.values()]).includes(saved.phone))
  const checkout = loadPage('checkout/checkout')
  checkout.productId = 7
  const loading = checkout.refreshQuote()
  await tick()
  reply('/orders/quote', quote)
  await loading
  assert.deepEqual(checkout.data.address, saved)
  const orders = loadPage('orders/orders')
  orders.ordersToken = auth.getToken()
  orders.data.selections = [{ id: 21, name: '礼品', price: 300 }]
  load('utils/ui').confirm = async () => true
  wx.showActionSheet = opts => opts.success({ tapIndex: 0 })
  const redeem = orders.updateSelection({ currentTarget: { dataset: { id: 21 } } })
  await tick()
  assert.deepEqual(reply('/orders', { id: 10 }).address, saved)
  await tick()
  reply('/me/orders', [])
  await redeem
  switchUser(auth, 13)
  assert.equal(auth.getDeliveryAddress(), null)
  checkout.onShow()
  assert.equal(checkout.data.address, null)
})

test('选地址时换号或取消都不会覆盖当前选择', async () => {
  const { auth } = start()
  switchUser(auth, 12)
  const page = loadPage('order-services/order-services')
  let picker
  wx.chooseAddress = options => { picker = options }
  const old = page.manageAddress()
  await tick()
  switchUser(auth, 13)
  picker.success(pickedAddress)
  await old
  assert.equal(auth.getDeliveryAddress(), null)
  wx.chooseAddress = options => options.success(pickedAddress)
  await page.manageAddress()
  wx.chooseAddress = options => options.fail({ errMsg: 'cancel' })
  await page.manageAddress()
  assert.equal(auth.getDeliveryAddress().phone, pickedAddress.telNumber)
})

for (const enabled of [true, false]) {
  test((enabled ? '预约' : '取消预约') + '成功后忽略过期的赛程刷新', async () => {
    const { auth, reply } = start()
    switchUser(auth, 12)
    wx.showModal = () => {}
    const page = loadPage('events/events')
    const season = { id: 3, entries: [], start: '2030-08-12', end: '2030-08-21', saved: !enabled }
    page.setData({ seasons: [season], current: season })
    const old = page.load()
    const save = page.saveReservation(season, enabled)
    await tick()
    reply('/seasons/3/reservation', { saved: enabled })
    await save
    reply('/seasons', { seasons: [season], current: null })
    await old
    assert.equal(page.data.seasons[0].saved, enabled)
    assert.equal(page.data.current.saved, enabled)
    assert.equal(page.data.saving, false)
  })
}

test('赛程刷新只接受当前账号的最新结果', async () => {
  const { auth, calls, reply } = start()
  switchUser(auth, 12)
  const page = loadPage('events/events')
  const season = { id: 3, entries: [], start: '2030-08-12', end: '2030-08-21', saved: true }
  const old = page.load()
  await tick()
  const stale = calls.shift()
  const fresh = page.load()
  await tick()
  reply('/seasons', { seasons: [season], current: null })
  await fresh
  stale.success({ statusCode: 200, data: { seasons: [], current: null } })
  await old
  assert.equal(page.data.seasons.length, 1)
  const previous = page.load()
  await tick()
  switchUser(auth, 13)
  reply('/seasons', { seasons: [], current: null })
  await previous
  assert.equal(page.data.seasons.length, 1)
})

const rankedRows = n => Array.from({ length: n }, (_, i) => ({ id: i + 1, like_count: 0, share_count: 0 }))

for (const empty of [false, true]) {
  test('赛事作品翻页遇到' + (empty ? '空页' : '排名变化') + '时重取榜单并停止翻页', async () => {
    const { reply, calls } = start()
    const page = loadPage('event-detail/event-detail')
    page.setData({ id: 1, expanded: true })
    const loading = page.load()
    await tick()
    reply('/events/1', {})
    reply('/season-events/1', {})
    reply('/events/1/winners', [])
    reply('/events/1/submissions', { items: rankedRows(20), total: 21 })
    await loading
    const next = page.loadMoreWorks()
    await tick()
    const moved = [{ id: 21, like_count: 1 }, ...rankedRows(20)]
    assert.equal(reply('/events/1/submissions', { items: empty ? [] : moved.slice(20), total: 21 }).page, 2)
    await tick()
    const latest = empty ? rankedRows(19) : moved
    const params = reply('/events/1/submissions', { items: latest, total: latest.length })
    assert.deepEqual(params, { page: 1, page_size: 40 })
    await next
    assert.deepEqual(page.data.works.map(w => w.id), latest.map(w => w.id))
    assert.equal(page.data.worksMore, false)
    page.onReachBottom()
    await tick()
    assert.equal(calls.length, 0)
  })
}

test('大秧歌榜单翻页时有作品升至第一名，更新前三名且不重复', async () => {
  const { reply, calls } = start()
  wx.getWindowInfo = () => ({ statusBarHeight: 20 })
  wx.getMenuButtonBoundingClientRect = () => ({ top: 24, height: 36 })
  const page = loadPage('yangge/rank')
  page.query = { period: 2 }
  page.setData({ rows: rankedRows(30), active: 2, more: true })
  const next = page.filter(2, true)
  await tick()
  const moved = [{ id: 31, score: 5 }, ...rankedRows(30)]
  reply('/yangge/works', { items: moved.slice(30), more: false })
  await tick()
  const params = reply('/yangge/works', { items: moved, more: false })
  assert.deepEqual(params, { period: 2, offset: 0, limit: 60 })
  await next
  assert.deepEqual(page.data.rows, moved)
  assert.equal(page.data.podium[0].id, 31)
  page.onReachBottom()
  await tick()
  assert.equal(calls.length, 0)
})

test('超过百条的榜单恢复分页时保持唯一，过期请求停止刷新', async () => {
  const nextRanking = load('utils/ranking')
  const latest = [{ id: 121 }, ...rankedRows(120)]
  const read = async (offset, size) => ({
    items: latest.slice(offset, offset + size), more: offset + size < latest.length
  })
  const result = await nextRanking(rankedRows(100), 20, read, () => true)
  assert.deepEqual(result.rows, latest.slice(0, 120))
  assert.ok(result.more)
  const final = await nextRanking(result.rows, 20, read, () => true)
  assert.deepEqual(final.rows, latest)
  assert.equal(final.more, false)
  assert.equal(await nextRanking(rankedRows(100), 20, read, () => false), undefined)
})

test('保存资料与来源登记同时完成时，采用新资料并保留新来源', async () => {
  const {app, auth, reply, calls} = start()
  store.set('lhl_token', 'mock')
  auth.setUser({id: 12, nickname: '旧昵称', share_source: null})
  const api = load('utils/request')
  const saving = api.patch('/me', {nickname: '新昵称'})
  for (let i = 0; i < 5 && !calls.some(c => c.url.endsWith('/me')); i++) await new Promise(r => setImmediate(r))
  app.captureInviteCode({query: {src: source}})
  for (let i = 0; i < 5 && !calls.some(c => c.url.endsWith('/opc/bind')); i++) await new Promise(r => setImmediate(r))
  reply('/opc/bind', {state: 'pending', share_source: source})
  await app.recordingSource
  reply('/me', {id: 12, nickname: '新昵称', share_source: null})
  await saving
  assert.equal(app.globalData.user.nickname, '新昵称')
  assert.equal(app.globalData.user.share_source, source)
})
