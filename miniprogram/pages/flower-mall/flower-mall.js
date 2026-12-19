const api = require('../../utils/request')
const { content } = require('../../utils/content')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const auth = require('../../utils/auth')
const share = require('../../utils/share')

function pendingKey(userId, productId) {
  return 'charity_pending_' + userId + '_' + productId
}

// 有一笔结果待确认的支持：可能其实已经成功（余额已扣、库存可能已是 0），
// 所以重试时不能再用余额和库存预检挡住，要交给服务端按原编号确认
function hasPendingSupport(product) {
  const user = getApp().globalData.user
  const userId = (user && user.id) || share.getCachedUserId()
  if (!userId || product.kind !== 'charity') return false
  try {
    return !!wx.getStorageSync(pendingKey(userId, product.id))
  } catch (e) {
    return false
  }
}

// Keep the same confirmation across timeouts and page reloads. A new confirmed
// donation gets a new ID only after the old one has a definite result.
async function support(product) {
  const token = auth.getToken()
  if (!token) throw new Error('请先登录后再支持')
  const user = getApp().globalData.user || await api.get('/me')
  if (token !== auth.getToken()) throw new Error('登录账号已变更，请重新确认')
  const key = pendingKey(user.id, product.id)
  const pending = wx.getStorageSync(key)
  const body = pending || {
    request_id: Date.now().toString(36) + '-' + Math.random().toString(36).slice(2),
    product_id: product.id, quantity: 1, expected_price: product.price
  }
  const text = pending
    ? '上次支持结果待确认。重试同一笔 ' + body.expected_price + ' 朵的支持，已成功的不会重复扣花。'
    : '将使用 ' + product.price + ' 朵小红花，支持后不可撤销。'
  if (!await ui.confirm('支持「' + product.name + '」', text, pending ? '重试上笔' : '确认支持')) return false
  if (token !== auth.getToken()) throw new Error('登录账号已变更，请重新确认')
  if (!pending) wx.setStorageSync(key, body)
  try {
    await api.post('/orders', body, { retry: false })
  } catch (err) {
    if ([400, 404, 409, 422].includes(err.statusCode)) wx.removeStorageSync(key)
    throw err
  }
  wx.removeStorageSync(key)
  return true
}

Page({
  data: {
    store: {},
    rewardTabs: [],
    rewardTab: '全部',
    rewards: [],
    balance: 0,
    balanceText: '0',
    loggedIn: false,
    loading: true,
    error: '',
    redeemingId: null
  },

  onLoad(options) {
    this.requestedReward = Number(options.id) || null
    if (options.tab === 'charity') this.setData({ rewardTab: '公益专区' })
  },

  onShow() {
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  load() {
    return Promise.all([this.loadProducts(), this.loadBalance()])
  },

  async loadProducts() {
    const request = this.request = (this.request || 0) + 1
    try {
      const [store, products, charity] = await Promise.all([
        content('storefront'),
        api.get('/products', { storefront: true }),
        api.get('/products', { charity: true })
      ])
      if (request !== this.request) return
      wx.setNavigationBarTitle({ title: store.title || '小红花商城' })
      const categories = store.flower_categories || []
      const rewardTabs = ['全部']
      if (store.flower_enabled) rewardTabs.push(...categories)
      if (store.charity_enabled) rewardTabs.push('公益专区')
      const priority = p => p.id === this.requestedReward ? 0 : p.kind === 'charity' ? 3 : p.featured ? 1 : 2
      const byId = new Map()
      for (const p of products.concat(charity)) {
        const isCharity = p.kind === 'charity'
        if (p.cash_price || !(isCharity ? store.charity_enabled : store.flower_enabled)) continue
        byId.set(p.id, {
          ...p,
          group: isCharity ? '公益专区' : p.store_category || p.category,
          priceText: format.number(p.price),
          news: (store.projects || []).find(project => isCharity && project.product_id === p.id) || {}
        })
      }
      this.products = Array.from(byId.values()).sort((a, b) => priority(a) - priority(b))
      this.setData({
        store, rewardTabs,
        rewardIndex: Math.max(0, rewardTabs.indexOf(this.data.rewardTab)),
        rewardTab: rewardTabs.includes(this.data.rewardTab) ? this.data.rewardTab : '全部',
        loading: false, error: ''
      })
      this.filterRewards()
    } catch (err) {
      if (request === this.request) this.setData({ loading: false, error: err.message || '好礼加载失败' })
    }
  },

  setRewardTab(e) {
    const rewardTab = e.currentTarget.dataset.tab
    this.setData({ rewardTab, rewardIndex: this.data.rewardTabs.indexOf(rewardTab) })
    this.filterRewards()
  },

  filterRewards() {
    const tab = this.data.rewardTab
    const rewards = this.products.filter(p => tab === '全部' || p.group === tab)
      .map(p => (hasPendingSupport(p) ? { ...p, retry: true } : p))
    this.setData({ rewards })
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
        this.setBalance(user.flower_balance)
      })
      .catch(() => {})
  },

  setBalance(value) {
    this.setData({ balance: value, balanceText: format.number(value) })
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
    const id = Number(e.currentTarget.dataset.id)
    const product = (this.products || []).find((p) => p.id === id)
    const blocked = product && product.stock <= 0 && !hasPendingSupport(product)
    if (blocked || auth.isLoggedIn()) return this.redeemAt(product)
    return auth
      .ensureLogin()
      .then(() => this.loadBalance())
      .then(() => this.redeemAt(product))
      .catch(() => {})
  },

  redeemAt(product) {
    if (!product || this.data.redeemingId) return
    if (!hasPendingSupport(product)) {
      if (product.stock <= 0) return ui.toast('这件商品暂时兑完了')
      if (this.data.balance < product.price) return ui.toast('小红花余额不足，先去参加赛事吧')
    }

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
    return support(product)
      .then((ok) => {
        if (!ok) return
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
        if (err.statusCode === 409) {
          this.load()
          return ui.notice('公益项目已更新', '本次未扣花，请核对最新项目和花数后再支持。')
        }
        if (err.statusCode === 0 || err.statusCode >= 500) {
          return ui.notice('支持结果待确认', '请先查看我的订单。点击「确认上笔」可重试同一笔，不会重复扣花。')
        }
        if (!err.cancelled) ui.errorToast(err)
      })
      .finally(() => {
        this.setData({ redeemingId: null })
        this.filterRewards()  // the pending mark may have been set or cleared
      })
  },

  goOrders() {
    return auth
      .ensureLogin()
      .then(() => wx.navigateTo({ url: '/pages/orders/orders?type=flower' }))
      .catch(() => {})
  }
})
