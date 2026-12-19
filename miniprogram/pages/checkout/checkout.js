const api = require('../../utils/request')
const auth = require('../../utils/auth')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const { chooseAddress } = require('../../utils/address')
const { payOrder, paidText } = require('../../utils/pay')

const PAY_OFF = '现金支付暂未开通'

// 取消支付后的提示：按订单的 expire_at 算剩余时间，保留时长由服务端配置
function keptText(order) {
  const ms = order.expire_at ? Date.parse(String(order.expire_at).replace(/(\.\d{3})\d+/, '$1')) - Date.now() : NaN
  const minutes = ms > 0 ? Math.max(1, Math.ceil(ms / 60000)) : 0
  return minutes ? `订单已保留 ${minutes} 分钟，可在我的订单里继续支付` : '订单已保留，可在我的订单里继续支付'
}

Page({
  data: {
    loading: true,
    error: '',
    product: null,
    address: null,
    useFlowers: true,
    quote: null,
    quoteText: {},
    submitting: false
  },

  onLoad(options) {
    this.productId = Number(options.id)
    this.init()
  },

  onShow() {
    if (this.quoteToken && this.quoteToken !== auth.getToken()) this.resetAccount()
  },

  resetAccount() {
    this.quoteTicket = (this.quoteTicket || 0) + 1
    this.quoteToken = null
    this.setData({address: null, quote: null, quoteText: {}, submitting: false,
      loading: false, error: '登录账号已变更，请重新加载并选择收货地址。'})
  },

  init() {
    this.setData({ loading: true, error: '' })
    return api
      .get('/products')
      .then((products) => {
        const product = products.find((p) => p.id === this.productId)
        if (!product || product.cash_price <= 0) throw new Error('商品不存在或已下架')
        this.setData({
          product: Object.assign({}, product, { cashText: format.yuan(product.cash_price) })
        })
        return this.refreshQuote()
      })
      .then(() => this.setData({ loading: false }))
      .catch((err) => this.fail(err, true))
  },

  // 现金支付被关闭时提示并返回；showPage 为 true 时其他错误展示在页面上
  fail(err, showPage) {
    if (err && err.message === PAY_OFF) {
      ui.notice('暂时还不能购买', `${PAY_OFF}，这件商品暂时还不能购买，敬请期待。`)
        .then(() => wx.navigateBack({ fail: () => wx.switchTab({ url: '/pages/mall/mall' }) }))
      return
    }
    if (showPage) this.setData({ loading: false, error: (err && err.message) || '加载失败' })
    else ui.errorToast(err)
  },

  refreshQuote() {
    const useFlowers = this.data.useFlowers
    const ticket = this.quoteTicket = (this.quoteTicket || 0) + 1
    this.setData({ quote: null, quoteText: {} })
    return auth.ensureLogin()
      .then(() => getApp().ensureSource())
      .then(() => api.post('/orders/quote', { product_id: this.productId, use_flowers: useFlowers }, { auth: true }))
      .then((q) => {
        if (ticket !== this.quoteTicket) return
        const token = auth.getToken()
        const user = getApp().globalData.user
        if (!token || (user && user.id !== q.buyer_id) ||
            (this.quoteToken && token !== this.quoteToken)) return this.resetAccount()
        this.quoteToken = token
        this.setData({
          address: this.data.address || auth.getDeliveryAddress(),
          quote: q,
          'product.cashText': format.yuan(q.cash_total),
          quoteText: {
            cashTotal: format.yuan(q.cash_total),
            freight: format.yuan(q.buyer_shipping_cents || 0),
            deductCash: format.yuan(q.deduct_cash),
            deductFlowers: format.number(q.deduct_flowers),
            payAmount: format.yuan(q.pay_amount),
            balance: format.number(q.flower_balance)
          }
        })
      })
      .catch(err => {
        if (ticket === this.quoteTicket) throw err
      })
  },

  toggleFlowers(e) {
    if (this.data.submitting) return
    this.setData({ useFlowers: e.detail.value })
    this.refreshQuote().catch((err) => this.fail(err, true))
  },

  pickAddress() {
    const token = this.quoteToken
    if (!token || token !== auth.getToken()) return this.resetAccount()
    chooseAddress()
      .then((address) => token === auth.getToken() ? this.setData({ address }) : this.resetAccount())
      .catch((err) => err && err.message && ui.errorToast(err))
  },

  submit() {
    if (this.data.submitting || !this.data.quote) return
    const token = this.quoteToken
    if (!token || token !== auth.getToken()) return this.resetAccount()
    const { product, quote, useFlowers } = this.data
    if (product.stock <= 0) return ui.toast('这件商品暂时卖完了')
    this.setData({ submitting: true })
    const ensureAddress = this.data.address ? Promise.resolve(this.data.address) : chooseAddress()
    let order = null
    return ensureAddress
      .then(async (address) => {
        if (token !== auth.getToken()) throw new Error('下单账号已变更')
        await getApp().ensureSource()
        if (token !== auth.getToken()) throw new Error('下单账号已变更')
        this.setData({ address })
        return api.post('/orders', {
          product_id: product.id,
          quantity: 1,
          address,
          use_flowers: useFlowers,
          expected_quote: quote
        })
      })
      .then((created) => {
        if (token !== auth.getToken()) throw new Error('下单账号已变更')
        order = created
        return payOrder(created.id, format.yuan(created.pay_amount))
      })
      .then((paid) => {
        this.setData({ submitting: false })
        ui.toast(paidText(paid))
        wx.redirectTo({ url: '/pages/orders/orders' })
      })
      .catch((err) => {
        if (token !== auth.getToken() || /下单账号/.test(err && err.message)) return this.resetAccount()
        this.setData({ submitting: false })
        if (order) {
          // 订单已创建但没付成：取消支付时给提示，其余错误展示原因；都去订单页继续处理
          if (err && err.message === PAY_OFF) return this.fail(err, false)
          ui.toast(err && err.cancelled ? keptText(order) : (err && err.message) || '支付没有完成')
          setTimeout(() => wx.redirectTo({ url: '/pages/orders/orders' }), 1200)
          return
        }
        if (err && err.statusCode === 409) {
          return this.init().then(() => {
            if (this.data.quote && /来源/.test(err.message || '')) {
              return ui.notice('服务来源已更新', '本次未下单。请核对最新服务来源后再提交。')
            }
            if (this.data.quote) return ui.notice('结算金额已更新', '价格或小红花抵扣有变化，本次未下单。请核对新金额后再提交。')
          })
        }
        if (err && err.message === PAY_OFF) return this.fail(err, false)
        if (err && err.message) ui.errorToast(err)
      })
  }
})
