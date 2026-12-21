const api = require('../../utils/request')
const { showBrand } = require('../../utils/content')
const banners = require('./banners')
const workCover = require('../../utils/work-cover')
const icons = require('../../utils/icons')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const share = require('../../utils/share')
const auth = require('../../utils/auth')
const config = require('../../config')

function uploadTime(iso) {
  if (!iso) return ''
  const norm = String(iso).replace(/(\.\d{3})\d+/, '$1')
  const ts = Date.parse(norm)
  if (Number.isNaN(ts)) return format.beijingDatetime(iso).slice(5, 10)
  const ms = Math.max(0, Date.now() - ts)
  if (ms < 60000) return '刚刚'
  if (ms < 3600000) return Math.floor(ms / 60000) + '分钟前'
  if (ms < 86400000) return Math.floor(ms / 3600000) + '小时前'
  if (ms < 86400000 * 30) return Math.floor(ms / 86400000) + '天前'
  return format.beijingDatetime(iso).slice(5, 10)
}

Page({
  data: {
    banners,
    featuredSeason: null,
    bannerIndex: 0,
    picks: [],
    fresh: [],
    freshIndex: 0,
    feedLoading: true,
    feedError: false,
    rewards: [],
    loading: true,
    error: '',
    icons: {
      gift: icons.gift.orange
    }
  },

  onLoad() {
    this.headerOffset = -wx.getMenuButtonBoundingClientRect().bottom - 10
    this.load()
  },

  onShow() {
    this.startRotation()
    this.scrollToRequestedEvents()
    ui.syncTab(this)
    if (auth.isLoggedIn()) {
      api
        .get('/me')
        .catch(() => {})
    }
    if (this._loadedOnce) this.load()
    this._loadedOnce = true
  },

  onHide() {
    clearInterval(this.rotation)
  },

  onUnload() {
    clearInterval(this.rotation)
  },

  startRotation() {
    clearInterval(this.rotation)
    this.rotation = setInterval(() => this.advanceBanner(1), 4500)
  },

  advanceBanner(step) {
    const count = this.data.banners.length || 1
    this.setData({ bannerIndex: (this.data.bannerIndex + step + count) % count })
  },

  startSwipe(e) {
    this.touchStart = e.touches[0]
  },

  endSwipe(e) {
    if (!this.touchStart || !e.changedTouches.length) return
    const dx = e.changedTouches[0].clientX - this.touchStart.clientX
    const dy = e.changedTouches[0].clientY - this.touchStart.clientY
    this.touchStart = null
    if (Math.abs(dx) > 35 && Math.abs(dx) > Math.abs(dy)) {
      this.advanceBanner(dx < 0 ? 1 : -1)
      this.startRotation()
    }
  },

  selectBanner(e) {
    this.setData({ bannerIndex: Number(e.currentTarget.dataset.index) })
    this.startRotation()
  },

  openSpecial(e) {
    // Bind the campaign to the configured slide, regardless of its display order.
    if (e.currentTarget.dataset.slide !== 'custom-yangge') return
    const page = e.currentTarget.dataset.action === 'signup' ? 'signup' : 'index'
    wx.navigateTo({ url: '/pages/yangge/' + page })
    return true
  },

  onBannerPrimary(e) {
    if (this.openSpecial(e)) return
    const slide = this.data.banners.find((b) => b.id === e.currentTarget.dataset.slide)
    if (!slide) return
    this.bannerLink(slide.primary_target || (slide.id === 'shop' ? 'mall' : 'events'))
  },

  onBannerSecondary(e) {
    if (this.openSpecial(e)) return
    const slide = this.data.banners.find((b) => b.id === e.currentTarget.dataset.slide)
    if (!slide) return
    this.bannerLink(slide.secondary_target || ({ community: 'submit', sponsor: 'home_events', shop: 'home_rewards' })[slide.id])
  },

  bannerLink(target) {
    const event = /^event_(submit|detail):([1-9][0-9]{0,8})$/.exec(target)
    if (event) {
      const path = event[1] === 'submit' ? '/pages/submit/submit?event_id=' : '/pages/event-detail/event-detail?id='
      return wx.navigateTo({ url: path + event[2] })
    }
    if (target === 'events') return this.goEvents()
    if (target === 'mall') return this.goMall()
    if (target === 'submit') return this.goSubmit()
    if (target === 'support') return wx.navigateTo({ url: '/pages/support/support' })
    if (target === 'services' && config.SERVICES_ENABLED) return wx.switchTab({ url: '/pages/services/services' })
    wx.pageScrollTo({
      selector: target === 'home_rewards' ? '#featured-rewards' : '#featured-events',
      offsetTop: this.headerOffset,
      duration: 300
    })
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  async load() {
    const brand = await showBrand(this)
    if (brand?.banners?.length) {
      const currentId = this.data.banners[this.data.bannerIndex]?.id
      const index = brand.banners.findIndex(item => item.id === currentId)
      const slides = brand.banners.map(b => {
        if (!b.id.startsWith('custom-')) return b
        const goldComma = b.line.endsWith('，')
        return { ...b, custom: true, line: goldComma ? b.line.slice(0, -1) : b.line, goldComma }
      })
      this.setData({ banners: slides, bannerIndex: this.hasBannerConfig && index >= 0 ? index : 0 })
      this.hasBannerConfig = true
    }
    this.setData({ error: '' })
    const freshReq = api
      .get('/works/feed', { order: 'latest', prioritize_recommended: false, limit: brand?.feed_limit || 12 })
      .then((works) => {
        const fresh = works.map(w => ({
          ...w, cover: workCover(w, w.cover), when: uploadTime(w.created_at)
        }))
        this.setData({ fresh, freshIndex: 0, feedLoading: false, feedError: false })
      })
      .catch(() => this.setData({ feedLoading: false, feedError: true }))

    return Promise.all([api.get('/seasons'), freshReq])
      .then(([calendar]) => {
        const featuredSeason = calendar.current
        const picks = (calendar.events || []).map((e) => ({
          ...e,
          likeCountText: format.number(e.like_count),
          deadline: e.registration_ends_at
            ? format.beijingDatetime(e.registration_ends_at).slice(5, 10).replace('-', '/')
            : e.deadline
        }))
        const rewards = (calendar.home_gifts || calendar.rewards || []).slice(0, 4).map((p) => ({
          id: p.id,
          name: p.name,
          cover: p.image_url,
          flowers: p.price,
          description: p.reward_desc || p.subtitle
        }))
        this.setData(
          { featuredSeason, picks, rewards, loading: false },
          () => this.scrollToRequestedEvents()
        )
      })
      .catch((err) => this.setData({ loading: false, error: err.message }))
  },

  scrollToRequestedEvents() {
    if (!getApp().globalData.showHomeEvents || !this.data.picks.length) return
    getApp().globalData.showHomeEvents = false
    wx.nextTick(() => wx.pageScrollTo({ selector: '#featured-events', offsetTop: this.headerOffset, duration: 260 }))
  },

  // Bad or expired tokens make the player fail: show that card's picture instead.
  onFreshVideoError(e) {
    const index = Number(e.currentTarget.dataset.index)
    const item = this.data.fresh[index]
    if (!item || !item.feed_token) return
    console.warn('[fresh channel-video] error', item.id, e.detail)
    this.setData({ ['fresh[' + index + '].feed_token']: null })
  },

  onFreshChange(e) {
    this.setData({ freshIndex: e.detail.current })
  },

  openEvent(e) {
    wx.navigateTo({ url: '/pages/event-detail/event-detail?id=' + e.currentTarget.dataset.id })
  },

  goCatalog() {
    wx.navigateTo({ url: '/pages/catalog/catalog' })
  },

  goEvents() {
    wx.switchTab({ url: '/pages/events/events' })
  },

  goSubmit() {
    wx.navigateTo({ url: '/pages/submit/submit' })
  },

  goMall() {
    wx.switchTab({ url: '/pages/mall/mall' })
  },

  goRewards(e) {
    const id = e.currentTarget.dataset.id
    wx.navigateTo({ url: '/pages/flower-mall/flower-mall' + (id ? '?id=' + id : '') })
  },

  onShareAppMessage() {
    return share.card({ title: '龄花里｜用一条视频参加身边的比赛', path: '/pages/home/home' })
  },

  onShareTimeline() {
    return { title: '龄花里｜银龄花开，相聚龄花里' }
  }
})
