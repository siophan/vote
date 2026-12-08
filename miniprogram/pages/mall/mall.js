const api = require('../../utils/request')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const auth = require('../../utils/auth')

const CATEGORIES = ['精选好物', '日用百货', '药膳养生', '适老用品', '节气礼盒']
const PAY_OFF_TIP = '现金支付暂未开通，这件商品暂时还不能购买，敬请期待。'

function priceText(cents) {
  return format.yuan(cents).replace(/\.00$/, '')
}

Page({
  data: {
    categories: CATEGORIES, category: CATEGORIES[0], rewards: [], offers: [],
    balance: 0, balanceText: '0', loggedIn: false, loading: true,
    error: '', redeemingId: null, cashPayEnabled: null, charityOnly: false
  },

  onShow() { require('../../utils/content').showBrand(this);
    ui.syncTab(this, 2)
    this.requestedReward = getApp().globalData.mallRewardId || null
    getApp().globalData.mallRewardId = null
    this.setData({ charityOnly: getApp().globalData.mallCategory === '公益专区' })
    getApp().globalData.mallCategory = null
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    return Promise.all([this.loadProducts(), this.loadBalance(), this.loadConfig()])
  },

  loadConfig() {
    return api.get('/shop/config')
      .then((config) => this.setData({ cashPayEnabled: !!config.cash_pay_enabled }))
      .catch(() => {})
  },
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
    const charityOnly = this.data.charityOnly
    const request = this.productRequest = (this.productRequest || 0) + 1
    return Promise.all([api.get('/products', { storefront: true }),
      charityOnly ? api.get('/products', { category: '公益专区' }) : Promise.resolve([])])
      .then(([products, charity]) => {
        if (request !== this.productRequest) return
        this.products = products.concat(charity)
        this.cashProducts = products.filter(p => p.cash_price > 0).map(p => ({
          ...p, cashText: priceText(p.cash_price), oldText: p.list_price > p.cash_price ? priceText(p.list_price) : '',
          discountText: p.max_deduct_cash === Math.floor(p.cash_price / 5) ? '可用小红花抵现 20%' : '小红花最多抵 ¥' + priceText(p.max_deduct_cash)
        }))
        const rewards=products.filter(p=>!p.cash_price)
        const priority=p=>p.id===this.requestedReward ? 0 : p.featured && p.category==='好物兑换' ? 1 : 2
        this.allRewards=rewards.sort((a,b)=>priority(a)-priority(b))
        const items=charityOnly ? charity.filter(p=>p.kind==='charity') : this.allRewards.slice(0,4)
        this.setData({ rewards: items.map(p => ({ ...p, priceText: format.number(p.price) })), loading: false, error: '' })
        this.filterOffers()
      })
      .catch((err) => {
        if (request === this.productRequest) this.setData({ loading: false, error: err.message })
      })
  },

  returnToRewards() {
    this.requestedReward = getApp().globalData.mallRewardId || null
    getApp().globalData.mallRewardId = null
    this.setData({ charityOnly: false })
    this.loadProducts()
  },

  filterOffers() {
    const category = this.data.category
    const products = this.cashProducts || []
    const offers = products.filter(p => category === '全部' ||
      (category === CATEGORIES[0] ? p.featured || p.category === category : p.category === category))
    this.setData({ offers })
  },

  setCategory(e) {
    this.setData({ category: e.currentTarget.dataset.name })
    this.filterOffers()
  },

  showAll() {
    if(!this.data.charityOnly && this.allRewards) this.setData({rewards:this.allRewards.map(p=>({...p,priceText:format.number(p.price)}))})
    this.setData({ category: '全部' })
    this.filterOffers()
  },

  showRules() {
    this.selectComponent('#rules').open()
  },

  openBalance() {
    if (!this.data.loggedIn) return this.login()
    wx.navigateTo({ url: '/pages/ledger/ledger' })
  },
  login() {
    auth.ensureLogin().catch(() => {})
  },

  // 兑换 / 购买要先登录：游客点了先去登录页，登录回来接着走
  redeem(e) {
    const id = e.currentTarget.dataset.id
    const product = (this.products || []).find(p => p.id === id)
    // 兑完了 / 现金支付未开通：不用登录，直接提示
    const blocked = product && (product.stock <= 0 || (product.cash_price > 0 && this.data.cashPayEnabled === false))
    if (blocked || auth.isLoggedIn()) return this.redeemAt(product)
    auth
      .ensureLogin()
      .then(() => this.loadBalance())
      .then(() => this.redeemAt(product))
      .catch(() => {})
  },

  redeemAt(product) {
    if (!product || this.data.redeemingId) return
    if (product.stock <= 0) return ui.toast('这件商品暂时兑完了')
    if (product.cash_price > 0) {
      if (this.data.cashPayEnabled === false) return ui.notice('暂时还不能购买', PAY_OFF_TIP)
      return wx.navigateTo({ url: `/pages/checkout/checkout?id=${product.id}` })
    }
    if (this.data.balance < product.price) return ui.toast('小红花余额不足，先去参加赛事吧')

    this.setData({ redeemingId: product.id })
    if (product.kind !== 'charity') {
      return api.request('/shop/redemptions/' + product.id, { method: 'PUT', auth: true })
        .then(() => ui.toast('已加入兑换清单'))
        .catch(err => { if (!err.cancelled) ui.errorToast(err) })
        .finally(() => this.setData({ redeemingId: null }))
    }
    ui.confirm(`支持「${product.name}」`, `将使用 ${product.price} 朵小红花，支持后不可撤销。`, '确认支持')
      .then(async ok => {
        if (!ok) return
        await api.post('/orders', { product_id: product.id, quantity: 1 })
        this.load()
        wx.showModal({ title: '感谢你的支持', content: `「${product.name}」已记录到你的公益订单。`,
          confirmText: '查看订单', cancelText: '继续逛逛',
          success: r => r.confirm && wx.navigateTo({ url: '/pages/orders/orders' }) })
      })
      .catch(err => { if (!err.cancelled) ui.errorToast(err) })
      .finally(() => this.setData({ redeemingId: null }))
  },

  goOrders() {
    auth
      .ensureLogin()
      .then(() => wx.navigateTo({ url: '/pages/orders/orders?type=flower' }))
      .catch(() => {})
  }
})
