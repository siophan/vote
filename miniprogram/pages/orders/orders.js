const api = require('../../utils/request')
const auth = require('../../utils/auth')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const { chooseRedemptionAddress } = require('../../utils/address')
const { payOrder, paidText } = require('../../utils/pay')

const STATUS_TABS = [
  { key: 'all', label: '全部' },
  { key: 'pending_payment', label: '待付款' },
  { key: 'pending_shipment', label: '待发货' },
  { key: 'shipped', label: '待收货' },
  { key: 'refund', label: '售后/退款' }
]

const TONES = {
  pending_payment: 'wait',
  pending_shipment: 'wait',
  shipped: 'ok',
  completed: 'ok',
  cancelled: '',
  refunding: 'wait',
  refunded: '',
  closed: ''
}

function parseTime(iso) {
  return new Date(String(iso).replace(/(\.\d{3})\d+/, '$1')).getTime()
}

function minutesLeft(order, now) {
  if (order.status !== 'pending_payment' || !order.expire_at) return 0
  const ms = parseTime(order.expire_at) - now
  return ms > 0 ? Math.max(1, Math.ceil(ms / 60000)) : 0
}

function cancelToast(o) {
  const status = o && o.status
  if (status === 'closed' || status === 'cancelled') {
    return o.deduct_flowers > 0 || !(o.cash_total > 0) ? '订单已取消，小红花已退回' : '订单已取消'
  }
  if (status === 'refunding') return '订单已取消，退款处理中'
  if (status === 'refunded') return '订单已取消，款项已退回'
  return '订单状态已更新'
}

// Completed orders take after-sale requests for AFTER_SALE_DAYS after completion (server rule).
const AFTER_SALE_DAYS = 7
// Same as the server's window_closed: older orders without completed_at count from shipped_at.
function afterSaleExpired(o, now) {
  const since = o.completed_at || o.shipped_at
  if (o.status !== 'completed' || !since) return false
  return now - parseTime(since) > AFTER_SALE_DAYS * 86400000
}

Page({
  data: {
    statusTabs: STATUS_TABS,
    activeTab: 'all',
    flowersOnly: false,
    orders: [],
    filteredOrders: [],
    selections: [],
    selectionBusy: false,
    loading: true,
    error: '',
    needLogin: false,
    cancellingId: null,
    payingId: null,
    confirmingId: null
  },

  onLoad(options) {
    this.flowersOnly = options.type === 'flower'
    const activeTab = options.status && STATUS_TABS.some((t) => t.key === options.status) ? options.status : 'all'
    this.setData({ flowersOnly: this.flowersOnly, activeTab })
    if (this.flowersOnly) wx.setNavigationBarTitle({ title: '兑换记录' })
  },

  onShow() {
    this.stopTimer()
    this.load()
    this.timer = setInterval(() => this.tick(), 30000)
  },

  onHide() { this.stopTimer() },
  onUnload() { this.loadTicket = null; this.stopTimer() },

  stopTimer() {
    if (this.timer) clearInterval(this.timer)
    this.timer = null
  },

  tick() {
    const now = Date.now()
    let changed = false
    const orders = this.data.orders.map((o) => {
      if (o.status !== 'pending_payment') return o
      const left = minutesLeft(o, now)
      if (left !== o.minutesLeft) {
        changed = true
        return { ...o, minutesLeft: left }
      }
      return o
    })
    if (changed) {
      this.setData({ orders })
      this.applyFilter()
    }
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  setTab(e) {
    this.setData({ activeTab: e.currentTarget.dataset.tab })
    this.applyFilter()
  },

  applyFilter() {
    const { orders, activeTab } = this.data
    const filteredOrders = orders.filter((o) => {
      if (activeTab === 'all') return true
      if (activeTab === 'refund') return !!o.after_sale || o.status === 'refunding' || o.status === 'refunded'
      return o.status === activeTab
    })
    this.setData({ filteredOrders })
  },

  // 没登录（或登录已失效、在登录页选了暂不登录）时不自动打开登录页，否则回到本页 onShow 又会打开，
  // 用户出不去；显示登录提示，点按钮再登录
  showLoginPrompt() {
    this.setData({ loading: false, error: '', needLogin: true, orders: [], filteredOrders: [], selections: [] })
  },

  load() {
    const ticket = this.loadTicket = (this.loadTicket || 0) + 1
    const token = auth.getToken()
    if (token !== this.ordersToken) {
      this.ordersToken = token
      this.setData({ orders: [], filteredOrders: [], selections: [], loading: true, error: '', needLogin: false })
    }
    if (!token) {
      this.showLoginPrompt()
      return Promise.resolve()
    }
    return Promise.all([
      api.get('/me/orders', null, { auth: true }),
      this.flowersOnly ? api.get('/shop/redemptions', null, { auth: true }) : Promise.resolve([])
    ])
      .then(([orders, selections]) => {
        if (ticket !== this.loadTicket) return
        if (token !== auth.getToken()) return this.load()
        const list = orders
          .filter((o) => !this.flowersOnly || !o.cash_total)
          .map((o) =>
            Object.assign({}, o, {
              canApply: o.product.kind === 'goods' && ['pending_shipment','shipped','completed'].includes(o.status) && (!o.after_sale || o.after_sale.status === 'rejected') && !afterSaleExpired(o, Date.now()),
              history: o.after_sale ? o.after_sale.history.map(h => ({ ...h, time: format.datetime(h.at) })) : [],
              tone: TONES[o.status] || '',
              created: format.datetime(o.created_at),
              totalText: format.number(o.total_price),
              isCash: o.cash_total > 0,
              payText: format.yuan(o.actual_paid_cents == null ? o.pay_amount : o.actual_paid_cents),
              paymentLabel: o.paid_at || o.actual_paid_cents != null ? '实付' : '应付',
              freightText: format.yuan(o.buyer_shipping_cents || 0),
              refundText: format.yuan(o.refund_cents || 0),
              deductFlowersText: format.number(o.deduct_flowers),
              minutesLeft: minutesLeft(o, Date.now())
            })
          )
        this.setData({ selections, orders: list, loading: false, error: '', needLogin: false })
        this.applyFilter()
      })
      .catch((err) => {
        if (ticket !== this.loadTicket) return
        if (token !== auth.getToken()) return this.load()
        if (err.cancelled) return this.showLoginPrompt()
        this.setData({ loading: false, error: err.message })
      })
  },

  login() {
    auth
      .ensureLogin()
      .then(() => this.load())
      .catch(ui.errorToast)
  },

  async applySale(e) {
    if (this.applying) return
    this.applying = true
    try {
      const id = e.currentTarget.dataset.id
      const result = await wx.showModal({ title: '申请全额售后', editable: true, placeholderText: '请说明原因，最多300字', confirmText: '提交申请' })
      if (!result.confirm) return
      const reason = (result.content || '').trim()
      if (!reason || reason.length > 300) return wx.showToast({ title: '请填写1至300字原因', icon: 'none' })
      await api.post(`/orders/${id}/after-sale`, { reason })
      wx.showToast({ title: '申请已提交' })
      await this.load()
    } catch (err) { wx.showToast({ title: err.message || '提交失败', icon: 'none' }) }
    finally { this.applying = false }
  },

  async updateSelection(e) {
    if (this.data.selectionBusy) return
    const token = auth.getToken()
    if (!token || token !== this.ordersToken) return this.load()
    const { id, remove } = e.currentTarget.dataset
    const item = this.data.selections.find((p) => p.id === id)
    if (!item) return
    this.setData({ selectionBusy: true })
    try {
      if (remove) {
        await api.request('/shop/redemptions/' + id, { method: 'DELETE', auth: true })
      } else {
        if (!(await ui.confirm('确认兑换「' + item.name + '」', '将使用 ' + item.price + ' 朵小红花。', '选择地址'))) return
        if (token !== auth.getToken()) return this.load()
        const address = await chooseRedemptionAddress(auth.getDeliveryAddress())
        if (token !== auth.getToken()) return this.load()
        await api.post('/orders', { product_id: id, from_selection: true, expected_price: item.price, address })
        ui.toast('兑换成功')
      }
      await this.load()
    } catch (err) {
      if (err.message && !err.cancelled) ui.errorToast(err)
      if (err.statusCode === 400 || err.statusCode === 404) await this.load()
    } finally {
      this.setData({ selectionBusy: false })
    }
  },

  cancel(e) {
    const id = e.currentTarget.dataset.id
    const order = this.data.orders.find((o) => o.id === id)
    let content = '取消后小红花会退回你的账户。'
    if (order && order.isCash) {
      content = order.status === 'pending_payment' ? '取消后小红花退回' : '取消后款项原路退回微信，小红花退回'
    }
    ui.confirm('取消订单', content, '确认取消').then((ok) => {
      if (!ok) return
      this.setData({ cancellingId: id })
      api
        .post(`/orders/${id}/cancel`)
        .then((o) => {
          this.setData({ cancellingId: null })
          ui.toast(cancelToast(o))
          this.load()
        })
        .catch((err) => {
          this.setData({ cancellingId: null })
          ui.errorToast(err)
        })
    })
  },

  async confirmReceipt(e) {
    const id = e.currentTarget.dataset.id
    if (this.data.confirmingId) return
    if (!(await ui.confirm('确认收货', '确认已经收到商品了吗？', '确认收货'))) return
    this.setData({ confirmingId: id })
    try {
      await api.post(`/orders/${id}/confirm`)
      ui.toast('已确认收货')
      this.load()
    } catch (err) {
      if (!err.cancelled) ui.errorToast(err)
    } finally {
      this.setData({ confirmingId: null })
    }
  },

  pay(e) {
    if (this.data.payingId) return
    const id = e.currentTarget.dataset.id
    const order = this.data.orders.find((o) => o.id === id)
    if (!order) return
    this.setData({ payingId: id })
    payOrder(id, format.yuan(order.pay_amount))
      .then((paid) => ui.toast(paidText(paid)))
      .catch((err) => {
        if (err && err.cancelled) ui.toast('订单已保留，可稍后继续支付')
        else ui.errorToast(err)
      })
      .then(() => {
        this.setData({ payingId: null })
        this.load()
      })
  },

  copyTracking(e) {
    wx.setClipboardData({ data: e.currentTarget.dataset.no, success: () => ui.toast('运单号已复制') })
  },

  goMall() {
    if (this.flowersOnly) {
      const stack = getCurrentPages()
      if (stack[stack.length - 2]?.route === 'pages/flower-mall/flower-mall') return wx.navigateBack()
      return wx.redirectTo({ url: '/pages/flower-mall/flower-mall' })
    }
    wx.switchTab({ url: '/pages/mall/mall' })
  }
})
