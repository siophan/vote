const api = require('../../utils/request')
const { content } = require('../../utils/content')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const auth = require('../../utils/auth')
const largeText = require('../../utils/large-text')

const CATEGORIES = ['新品上架', '日用百货', '居家好物', '节日礼盒', '健康养生', '药膳食养', '有机食品', '非遗好物']
function priceText(cents) {
  return format.yuan(cents).replace(/\.00$/, '')
}

function offer(p) {
  return {
    ...p,
    cashText: priceText(p.cash_price),
    oldText: p.list_price > p.cash_price ? priceText(p.list_price) : '',
    discountText: p.max_deduct_cash === Math.floor(p.cash_price / 5)
      ? '可用小红花抵现 20%'
      : '小红花最多抵 ¥' + priceText(p.max_deduct_cash)
  }
}

Page({
  data: {
    store: {},
    categories: CATEGORIES,
    category: '',
    offers: [],
    loading: true,
    error: ''
  },

  onShow() {
    largeText.mixin.onShow.call(this)
    ui.syncTab(this, 2)
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    const request = this.request = (this.request || 0) + 1
    try {
      const [store, products, config] = await Promise.all([
        content('storefront'),
        api.get('/products', { storefront: true }),
        api.get('/shop/config').catch(() => null)
      ])
      if (request !== this.request) return
      this.cashPayEnabled = config && !!config.cash_pay_enabled
      wx.setNavigationBarTitle({ title: store.cash_title || '龄花优选' })
      const categories = store.cash_categories?.length ? store.cash_categories : CATEGORIES
      const category = this.data.category
      this.products = store.cash_enabled
        ? products.filter(p => p.cash_price > 0 && p.kind !== 'charity').map(offer) : []
      this.setData({
        store,
        categories,
        category: category === '全部' || categories.includes(category) ? category : categories[0],
        loading: false,
        error: ''
      })
      this.filterOffers()
    } catch (err) {
      if (request === this.request) this.setData({ loading: false, error: err.message || '商品加载失败' })
    }
  },

  filterOffers() {
    const { category, categories } = this.data
    const offers = this.products.filter(p => {
      if (category === '全部') return true
      if (category === '新品上架') return p.is_new !== false
      if (category === '精选好物' && p.featured) return true
      return category === (p.store_category || p.category)
    })
    this.setData({ offers })
  },

  setCategory(e) {
    this.setData({ category: e.currentTarget.dataset.name })
    this.filterOffers()
  },

  showAll() {
    this.setData({ category: '全部' })
    this.filterOffers()
  },

  buy(e) {
    const product = this.data.offers.find(p => p.id === Number(e.currentTarget.dataset.id))
    if (!product || product.stock <= 0) return ui.toast('这件商品暂时售罄了')
    if (this.cashPayEnabled == null) return ui.toast('无法读取支付状态，请下拉刷新')
    if (!this.cashPayEnabled) return ui.notice('暂时还不能购买', '现金支付暂未开通，这件商品暂时还不能购买，敬请期待。')
    return auth.ensureLogin()
      .then(() => wx.navigateTo({ url: '/pages/checkout/checkout?id=' + product.id }))
      .catch(ui.errorToast)
  }
})
