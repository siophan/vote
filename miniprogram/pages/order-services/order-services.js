const api = require('../../utils/request')
const auth = require('../../utils/auth')
const ui = require('../../utils/ui')
const format = require('../../utils/format')
const access = require('../../utils/accessibility')
const { chooseAddress } = require('../../utils/address')
const { content } = require('../../utils/content')

Page({
  data: {
    prefs: {},
    contact: {},
    faq: [],
    faqError: false,
    openFaq: -1,
    sheetOpen: false,
    qrError: false,
    counts: { pending_payment: 0, pending_shipment: 0, shipped: 0, refund: 0 },
    recentOrder: null
  },

  onShow() {
    this.setData({ prefs: access.read(), addressSelected: !!auth.getDeliveryAddress() })
    this.loadFaq()
    api.get('/support').then(contact => this.setData({ contact, qrError: false })).catch(ui.errorToast)
    this.loadOrderSummary()
  },

  onHide() { access.stop() },
  onUnload() { this.summaryRequest = null; access.stop() },

  async loadOrderSummary() {
    const request = this.summaryRequest = (this.summaryRequest || 0) + 1
    const token = auth.getToken()
    if (this.summaryToken !== token || !token) {
      this.summaryToken = token
      this.setData({ counts: { pending_payment: 0, pending_shipment: 0, shipped: 0, refund: 0 },
        recentOrder: null, addressSelected: !!auth.getDeliveryAddress() })
    }
    if (!token) return
    try {
      const orders = await api.get('/me/orders', null, { auth: true })
      if (request !== this.summaryRequest) return
      if (token !== auth.getToken()) return this.loadOrderSummary()
      const counts = { pending_payment: 0, pending_shipment: 0, shipped: 0, refund: 0 }
      orders.forEach((o) => {
        if (o.status === 'pending_payment') counts.pending_payment++
        else if (o.status === 'pending_shipment') counts.pending_shipment++
        else if (o.status === 'shipped') counts.shipped++
        if (o.after_sale || o.status === 'refunding' || o.status === 'refunded') counts.refund++
      })
      const active = orders.find((o) => ['shipped', 'pending_shipment', 'pending_payment'].includes(o.status)) || orders[0] || null
      const recentOrder = active
        ? {
            ...active,
            isCash: active.cash_total > 0,
            payText: format.yuan(active.actual_paid_cents == null ? active.pay_amount : active.actual_paid_cents),
            totalText: format.number(active.total_price)
          }
        : null
      this.setData({ counts, recentOrder })
    } catch (_) {
      if (request === this.summaryRequest && token !== auth.getToken()) return this.loadOrderSummary()
    }
  },

  openOrders(e) {
    const status = e.currentTarget.dataset.status || 'all'
    auth
      .ensureLogin()
      .then(() => wx.navigateTo({ url: `/pages/orders/orders?status=${status}` }))
      .catch(ui.errorToast)
  },

  openOpc(e) {
    wx.navigateTo({ url: e.currentTarget.dataset.url })
  },

  goAuth(e) {
    const url = e.currentTarget.dataset.url
    auth.ensureLogin().then(() => wx.navigateTo({ url })).catch(ui.errorToast)
  },

  async manageAddress() {
    try {
      await auth.ensureLogin()
      const token = auth.getToken()
      const address = await chooseAddress()
      if (!auth.setDeliveryAddress(token, address)) return ui.toast('账号已变更，请重新选择地址')
      this.setData({ addressSelected: true })
      ui.toast('已设为本次登录的收货地址')
    } catch (err) {
      if (err.message && !err.cancelled) ui.errorToast(err)
    }
  },

  viewTracking(e) {
    const no = e.currentTarget.dataset.no
    if (!no) return
    wx.showModal({
      title: '物流信息',
      content: '运单号：' + no,
      confirmText: '复制单号',
      cancelText: '关闭',
      success: ({ confirm }) => {
        if (confirm) wx.setClipboardData({ data: no })
      }
    })
  },

  async confirmOrder(e) {
    const id = e.currentTarget.dataset.id
    const token = this.summaryToken
    if (!(await ui.confirm('确认收货', '确认已收到商品吗？', '确认收货'))) return
    if (!token || token !== auth.getToken()) return this.loadOrderSummary()
    try {
      await api.post(`/orders/${id}/confirm`)
      ui.toast('已确认收货')
      this.loadOrderSummary()
    } catch (err) {
      if (!err.cancelled) ui.errorToast(err)
    }
  },

  async loadFaq() {
    try {
      const { items } = await content('faq')
      this.setData({ faq: items, faqError: false })
    } catch (_) {
      this.setData({ faqError: true })
    }
  },

  toggleFaq(e) {
    const index = e.currentTarget.dataset.index
    this.setData({ openFaq: this.data.openFaq === index ? -1 : index })
  },

  openSheet() {
    this.setData({ sheetOpen: true, qrError: false })
    wx.setNavigationBarColor({ frontColor: '#000000', backgroundColor: '#948d85' })
  },

  closeSheet() {
    this.setData({ sheetOpen: false })
    wx.setNavigationBarColor({ frontColor: '#000000', backgroundColor: '#F7F3EC' })
  },

  qrFailed() { this.setData({ qrError: true }) },
  noop() {},

  copyWechat() {
    if (!this.data.contact.wechat) return ui.toast('暂未配置客服微信号')
    wx.setClipboardData({ data: this.data.contact.wechat, success: () => ui.toast('客服微信号已复制') })
  },

  async logout() {
    const token = auth.getToken()
    if (!token) return ui.toast('当前未登录')
    if (!(await ui.confirm('退出登录', '确定要退出当前账号吗？', '确认退出'))) return
    if (token !== auth.getToken()) return this.loadOrderSummary()
    auth.logout()
    ui.toast('已退出登录')
    this.loadOrderSummary()
  }
})
