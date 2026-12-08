const api = require('../../utils/request')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const { chooseAddress } = require('../../utils/address')
const { payOrder, paidText } = require('../../utils/pay')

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

// 待付款订单剩余分钟数（向上取整，至少 1），已超时返回 0
function minutesLeft(order, now) {
  if (order.status !== 'pending_payment' || !order.expire_at) return 0
  const ms = parseTime(order.expire_at) - now
  return ms > 0 ? Math.max(1, Math.ceil(ms / 60000)) : 0
}

// 取消后的提示按服务端返回的真实状态给
function cancelToast(o) {
  const status = o && o.status
  if (status === 'closed' || status === 'cancelled') {
    return o.deduct_flowers > 0 || !(o.cash_total > 0) ? '订单已取消，小红花已退回' : '订单已取消'
  }
  if (status === 'refunding') return '订单已取消，退款处理中'
  if (status === 'refunded') return '订单已取消，款项已退回'
  return '订单状态已更新'
}

Page({
  data: { orders: [], selections: [], selectionBusy: false, loading: true, error: '', cancellingId: null, payingId: null },

  onLoad(options) {
    this.flowersOnly = options.type === 'flower'
    if (this.flowersOnly) wx.setNavigationBarTitle({ title: '兑换记录' })
  },

  onShow() {
    this.stopTimer()
    this.load()
    this.timer = setInterval(() => this.tick(), 30000)
  },

  onHide() {
    this.stopTimer()
  },

  onUnload() {
    this.stopTimer()
  },

  stopTimer() {
    if (this.timer) clearInterval(this.timer)
    this.timer = null
  },

  tick() {
    const now = Date.now()
    this.data.orders.forEach((o, i) => {
      if (o.status !== 'pending_payment') return
      const left = minutesLeft(o, now)
      if (left !== o.minutesLeft) this.setData({ [`orders[${i}].minutesLeft`]: left })
    })
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    return Promise.all([api.get('/me/orders', null, { auth: true }),
      this.flowersOnly ? api.get('/shop/redemptions', null, { auth: true }) : Promise.resolve([])])
      .then(([orders, selections]) =>
        this.setData({
          selections,
          loading: false,
          error: '',
          orders: orders.filter(o => !this.flowersOnly || !o.cash_total).map((o) =>
            Object.assign({}, o, {
              tone: TONES[o.status] || '',
              created: format.datetime(o.created_at),
              totalText: format.number(o.total_price),
              isCash: o.cash_total > 0,
              payText: format.yuan(o.pay_amount),
              deductFlowersText: format.number(o.deduct_flowers),
              minutesLeft: minutesLeft(o, Date.now())
            })
          )
        })
      )
      .catch((err) => this.setData({ loading: false, error: err.message }))
  },

  async updateSelection(e) {
    if (this.data.selectionBusy) return
    const { id, remove } = e.currentTarget.dataset
    const item = this.data.selections.find(p => p.id === id)
    if (!item) return
    this.setData({ selectionBusy: true })
    try {
      if (remove) {
        await api.request('/shop/redemptions/' + id, { method: 'DELETE', auth: true })
      } else {
        if (!await ui.confirm('确认兑换「' + item.name + '」', '将使用 ' + item.price + ' 朵小红花。', '选择地址')) return
        const address = await chooseAddress()
        await api.post('/orders', { product_id: id, from_selection: true, expected_price: item.price, address })
        ui.toast('兑换成功')
      }
      await this.load()
    } catch (err) {
      if (err.message && !err.cancelled) ui.errorToast(err)
      if (err.statusCode === 400 || err.statusCode === 404) await this.load()
    } finally { this.setData({ selectionBusy: false }) }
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
    wx.setClipboardData({ data: e.currentTarget.dataset.no })
  },

  goMall() {
    wx.switchTab({ url: '/pages/mall/mall' })
  }
})
