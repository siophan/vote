const api = require('../../utils/request')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const { chooseAddress } = require('../../utils/address')
const auth = require('../../utils/auth')

const CATEGORIES = ['全部', '暖心日用', '食养好物', '公益专区']
const PAY_OFF_TIP = '现金支付暂未开通，这件商品暂时还不能购买，敬请期待。'

Page({
  data: {
    categories: CATEGORIES,
    category: '全部',
    products: [],
    balance: 0,
    balanceText: '0',
    loggedIn: false,
    loading: true,
    error: '',
    redeemingId: null,
    cashPayEnabled: null
  },

  onShow() {
    ui.syncTab(this, 3)
    const app = getApp()
    if (app.globalData.mallCategory) {
      this.setData({ category: app.globalData.mallCategory })
      app.globalData.mallCategory = null
    }
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    return Promise.all([this.loadProducts(), this.loadBalance(), this.loadConfig()])
  },

  // 现金支付是否开通；取不到时保持 null，交给结算页兜底
  loadConfig() {
    return api
      .get('/shop/config')
      .then((config) => this.setData({ cashPayEnabled: !!config.cash_pay_enabled }))
      .catch(() => {})
  },

  // 游客不显示余额，卡片上给登录入口
  loadBalance() {
    const loggedIn = auth.isLoggedIn()
    this.setData({ loggedIn })
    if (!loggedIn) {
      this.setBalance(0)
      return Promise.resolve()
    }
    return api
      .get('/me')
      .then((user) => {
        getApp().globalData.user = user
        this.setBalance(user.flower_balance)
      })
      .catch(() => {})
  },

  setBalance(value) {
    this.setData({ balance: value, balanceText: format.number(value) })
  },

  loadProducts() {
    const category = this.data.category
    return api
      .get('/products', { category: category === '全部' ? '' : category })
      .then((products) => {
        if (category !== this.data.category) return
        this.setData({
          loading: false,
          error: '',
          products: products.map((p) =>
            Object.assign({}, p, {
              priceText: format.number(p.price),
              cashText: format.yuan(p.cash_price),
              deductText: format.yuan(p.max_deduct_cash)
            })
          )
        })
      })
      .catch((err) => this.setData({ loading: false, error: err.message }))
  },

  setCategory(e) {
    const category = e.currentTarget.dataset.name
    if (category === this.data.category) return
    this.setData({ category, loading: true })
    this.loadProducts()
  },

  login() {
    auth.ensureLogin().catch(() => {})
  },

  // 兑换 / 购买要先登录：游客点了先去登录页，登录回来接着走
  redeem(e) {
    const index = e.currentTarget.dataset.index
    const product = this.data.products[index]
    // 兑完了 / 现金支付未开通：不用登录，直接提示
    const blocked = product && (product.stock <= 0 || (product.cash_price > 0 && this.data.cashPayEnabled === false))
    if (blocked || auth.isLoggedIn()) return this.redeemAt(index)
    auth
      .ensureLogin()
      .then(() => this.loadBalance())
      .then(() => this.redeemAt(index))
      .catch(() => {})
  },

  redeemAt(index) {
    const product = this.data.products[index]
    if (!product || this.data.redeemingId) return
    if (product.stock <= 0) return ui.toast('这件商品暂时兑完了')
    if (product.cash_price > 0) {
      if (this.data.cashPayEnabled === false) return ui.notice('暂时还不能购买', PAY_OFF_TIP)
      return wx.navigateTo({ url: `/pages/checkout/checkout?id=${product.id}` })
    }
    if (this.data.balance < product.price) return ui.toast('小红花余额不足，先去参加赛事吧')

    const isCharity = product.kind === 'charity'
    const action = isCharity ? '支持' : '兑换'
    ui.confirm(`${action}「${product.name}」`, `将使用 ${product.price} 朵小红花。${isCharity ? '支持后不可撤销。' : '下一步请选择收货地址，发货前可在订单里取消。'}`, `确认${action}`)
      .then((ok) => {
        if (!ok) throw new Error('')
        return isCharity ? null : chooseAddress()
      })
      .then((address) => {
        this.setData({ redeemingId: product.id })
        const body = { product_id: product.id, quantity: 1 }
        if (address) body.address = address
        return api.post('/orders', body)
      })
      .then((order) => {
        this.setData({ redeemingId: null })
        this.load()
        wx.showModal({
          title: isCharity ? '感谢你的支持' : '兑换成功',
          content: isCharity ? `「${product.name}」已记录到你的公益订单。` : `「${product.name}」${order.status_text}，可在「我的订单」查看进度。`,
          confirmText: '查看订单',
          cancelText: '继续逛逛',
          confirmColor: '#d97945',
          success: (r) => r.confirm && wx.navigateTo({ url: '/pages/orders/orders' })
        })
      })
      .catch((err) => {
        this.setData({ redeemingId: null })
        if (err && err.message) ui.errorToast(err)
      })
  },

  goOrders() {
    auth
      .ensureLogin()
      .then(() => wx.navigateTo({ url: '/pages/orders/orders' }))
      .catch(() => {})
  }
})
