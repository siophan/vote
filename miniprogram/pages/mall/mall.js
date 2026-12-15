const api = require('../../utils/request')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const auth = require('../../utils/auth')

const REWARD_TABS = ['全部', '暖心日用', '食养好物', '公益专区']
const CATEGORIES = ['精选好物', '日用百货', '药膳养生', '适老用品', '节气礼盒']
const PAY_OFF_TIP = '现金支付暂未开通，这件商品暂时还不能购买，敬请期待。'

function priceText(cents) {
  return format.yuan(cents).replace(/\.00$/, '')
}

Page({
  data: {
    store: {},
    rewardTabs: REWARD_TABS,
    rewardTab: '全部',
    categories: CATEGORIES,
    category: CATEGORIES[0],
    rewards: [],
    offers: [],
    balance: 0,
    balanceText: '0',
    loggedIn: false,
    loading: true,
    error: '',
    redeemingId: null,
    cashPayEnabled: null,
    flowerRate: null
  },

  onShow() {
    require('../../utils/content').showBrand(this)
    ui.syncTab(this, 2)
    this.requestedReward = getApp().globalData.mallRewardId || null
    getApp().globalData.mallRewardId = null
    if (getApp().globalData.mallCategory === '公益专区') {
      this.setData({ rewardTab: '公益专区' })
    }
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
      .then((config) => this.setData({ cashPayEnabled: !!config.cash_pay_enabled, flowerRate: config.flower_rate }))
      .catch(() => this.setData({ flowerRate: null, cashPayEnabled: false }))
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
    const request = (this.productRequest = (this.productRequest || 0) + 1)
    return Promise.all([
      api.get('/products', { storefront: true }),
      api.get('/products', { charity: true }),
      require('../../utils/content').content('storefront')
    ])
      .then(([products, charity, store]) => {
        if (request !== this.productRequest) return
        const visible = p => p.kind === 'charity' ? store.charity_enabled : p.cash_price ? store.cash_enabled : store.flower_enabled
        products = products.filter(visible)
        charity = charity.filter(visible)
        const byId = new Map()
        products.concat(charity).forEach((p) => byId.set(p.id, p))
        const all = Array.from(byId.values())
        const categories = [...new Set([...store.cash_categories, ...products.filter(p => p.cash_price && p.category).map(p => p.category)])]
        const rewardTabs = ['全部']
        if (store.flower_enabled) {
          const aliases = { '好物兑换':'暖心日用', '日用百货':'暖心日用', '药膳养生':'食养好物', '节气礼盒':'食养好物' }
          const other = all.filter(p => !p.cash_price && p.kind !== 'charity' && p.category && p.category !== '公益专区')
            .map(p => p.category).filter(c => !store.flower_categories.includes(aliases[c]))
          rewardTabs.push(...new Set([...store.flower_categories, ...other]))
        }
        if (store.charity_enabled) rewardTabs.push('公益专区')
        const category = this.data.category
        this.setData({ store, rewardTabs, categories,
          rewardTab: rewardTabs.includes(this.data.rewardTab) ? this.data.rewardTab : '全部',
          category: category === '全部' || categories.includes(category) ? category : categories[0] })
        this.products = all
        this.cashProducts = products
          .filter((p) => p.cash_price > 0)
          .map((p) => ({
            ...p,
            cashText: priceText(p.cash_price),
            oldText: p.list_price > p.cash_price ? priceText(p.list_price) : '',
            discountText:
              p.max_deduct_cash === Math.floor(p.cash_price / 5)
                ? '可用小红花抵现 20%'
                : '小红花最多抵 ¥' + priceText(p.max_deduct_cash)
          }))
        const priority = (p) =>
          p.id === this.requestedReward ? 0 : p.kind === 'charity' ? 3 : p.featured ? 1 : 2
        this.allRewards = all
          .filter((p) => !p.cash_price)
          .map(p => ({...p, news: store.projects.find(project => project.product_id === p.id)}))
          .sort((a, b) => priority(a) - priority(b) || a.id - b.id)
        this.setData({ loading: false, error: '' })
        this.filterRewards()
        this.filterOffers()
      })
      .catch((err) => {
        if (request === this.productRequest) this.setData({ loading: false, error: err.message })
      })
  },

  setRewardTab(e) {
    this.setData({ rewardTab: e.currentTarget.dataset.tab })
    this.filterRewards()
  },

  filterRewards() {
    const tab = this.data.rewardTab
    const list = (this.allRewards || []).filter((p) => {
      if (tab === '全部') return true
      if (tab === '公益专区') return p.kind === 'charity' || p.category === '公益专区'
      if (tab === '暖心日用') return p.kind !== 'charity' && (p.category === '暖心日用' || p.category === '日用百货' || p.category === '好物兑换')
      if (tab === '食养好物') return p.kind !== 'charity' && (p.category === '食养好物' || p.category === '药膳养生' || p.category === '节气礼盒')
      return p.category === tab
    })
    this.setData({ rewards: list.map((p) => ({ ...p, priceText: format.number(p.price) })) })
  },

  filterOffers() {
    const category = this.data.category
    const products = this.cashProducts || []
    const offers = products.filter(
      (p) =>
        category === '全部' ||
        (category === '精选好物' ? p.featured || p.category === category : p.category === category)
    )
    this.setData({ offers })
  },

  setCategory(e) {
    this.setData({ category: e.currentTarget.dataset.name })
    this.filterOffers()
  },

  showAll() {
    this.setData({ category: '全部', rewardTab: '全部' })
    this.filterRewards()
    this.filterOffers()
  },

  showRules() {
    wx.navigateTo({ url: '/pages/flower-rules/index' })
  },

  openBalance() {
    if (!this.data.loggedIn) return this.login()
    wx.navigateTo({ url: '/pages/ledger/ledger' })
  },

  login() {
    auth.ensureLogin().catch(() => {})
  },

  redeem(e) {
    const id = e.currentTarget.dataset.id
    const product = (this.products || []).find((p) => p.id === id)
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
      return api
        .request('/shop/redemptions/' + product.id, { method: 'PUT', auth: true })
        .then(() => ui.toast('已加入兑换清单'))
        .catch((err) => {
          if (!err.cancelled) ui.errorToast(err)
        })
        .finally(() => this.setData({ redeemingId: null }))
    }
    ui.confirm(`支持「${product.name}」`, `将使用 ${product.price} 朵小红花，支持后不可撤销。`, '确认支持')
      .then(async (ok) => {
        if (!ok) return
        await api.post('/orders', { product_id: product.id, quantity: 1 })
        this.load()
        wx.showModal({
          title: '感谢你的支持',
          content: `「${product.name}」已记录到你的公益订单。`,
          confirmText: '查看订单',
          cancelText: '继续逛逛',
          success: (r) => r.confirm && wx.navigateTo({ url: '/pages/orders/orders' })
        })
      })
      .catch((err) => {
        if (!err.cancelled) ui.errorToast(err)
      })
      .finally(() => this.setData({ redeemingId: null }))
  },

  goOrders() {
    auth
      .ensureLogin()
      .then(() => wx.navigateTo({ url: '/pages/orders/orders?type=flower' }))
      .catch(() => {})
  }
})
