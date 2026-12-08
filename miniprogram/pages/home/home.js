const api = require('../../utils/request')
const {showBrand} = require('../../utils/content')
const banners = require('./banners')
const { decorate } = require('../../utils/services')
const workCover = require('../../utils/work-cover')
const icons = require('../../utils/icons')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const share = require('../../utils/share')
const auth = require('../../utils/auth')

function uploadTime(iso) {
  if (!iso) return ''
  const ms = Math.max(0, Date.now() - new Date(iso).getTime())
  if (ms < 3600000) return ms < 60000 ? '刚刚' : Math.floor(ms / 60000) + '分钟前'
  if (ms < 86400000) return Math.floor(ms / 3600000) + '小时前'
  return format.beijingDatetime(iso).slice(5, 10)
}

Page({
  data: {
    banners,
    streamCount: 0, upcomingCount: 0, liveCards: [],
    featuredSeason: null,
    bannerIndex: 0,
    picks: [],
    fresh: [], canChange: false, freshScroll: 0, eventColumns: [],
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
    ui.syncTab(this, 0)
    // 已登录时预取当前用户，供小红花等页面复用；游客不请求
    if (auth.isLoggedIn()) {
      api
        .get('/me')
        .then((user) => {
          getApp().globalData.user = user
        })
        .catch(() => {})
    }
    // 从详情页报名后回来，刷新卡片上的「已报名」
    if (this._loadedOnce) this.load()
    this._loadedOnce = true
  },

  onHide() {
    clearInterval(this.rotation)
  },

  onUnload() { clearInterval(this.rotation) },
  startRotation() {
    clearInterval(this.rotation)
    this.rotation = setInterval(() => this.advanceBanner(1), 4500)
  },
  advanceBanner(step) {
    const count = this.data.banners.length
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

  onBannerPrimary(e) {
    const slide = this.data.banners.find(b => b.id === e.currentTarget.dataset.slide)
    this.bannerLink(slide.primary_target || (slide.id === 'shop' ? 'mall' : 'events'))
  },

  onBannerSecondary(e) {
    const slide = this.data.banners.find(b => b.id === e.currentTarget.dataset.slide)
    this.bannerLink(slide.secondary_target || ({community:'submit', sponsor:'home_events', shop:'home_rewards'})[slide.id])
  },
  bannerLink(target) {
    if (target === 'events') return this.goEvents()
    if (target === 'mall') return this.goMall()
    if (target === 'submit') return this.goSubmit()
    if (target === 'support') return wx.navigateTo({url:'/pages/support/support'})
    if (target === 'services') return wx.switchTab({url:'/pages/services/services'})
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
    this.batchSize = brand?.batch_size || 4
    if (brand) this.setData({banners: brand.banners})
    this.setData({ error: '' })
    const fresh = api.get('/works/feed', { limit: brand?.feed_limit || 40 }).then(works => {
      this.pool = works.map(w => ({ ...w, cover: workCover(w, w.cover), when: uploadTime(w.created_at) }))
      this.batch = 0
      this.setData({ newestId: works[0] && works[0].id, canChange: works.length > this.batchSize, feedError: false })
      this.showBatch()
    })
      .catch(() => this.setData({ feedError: true }))
    return Promise.all([
      api.get('/seasons'),
      fresh,
      api.get('/services', { kind: 'live' }).then(rows => {
        const current = rows.filter(s => s.state === 'live').map(decorate)
        this.setData({ streamCount: current.length, upcomingCount: rows.filter(s => s.state === 'upcoming').length,
          liveCards: (current.some(s=>s.home_order) ? current.filter(s=>s.home_order).sort((a,b)=>a.home_order-b.home_order || a.id-b.id).slice(0,2) : current.slice(1,3)).map(s => ({ id: s.id, topic: s.topic, title: s.title, photo: s.image_url,
            badge: '直播中', caption: s.audience })) })
      }).catch(() => this.setData({ streamCount: 0, upcomingCount: 0, liveCards: [] }))
    ])
      .then(([calendar]) => {
        const featuredSeason = calendar.current
        const picks = calendar.events.map(e => ({
          ...e, badge:({'冬日全家福专场':'福','跨年才艺秀':'艺','跨年金曲':'歌','冬至家宴':'宴','新年手作':'巧'})[e.title] || e.title.slice(0,1),
          deadline: e.registration_ends_at ? format.beijingDatetime(e.registration_ends_at).slice(5,10).replace('-', '/') : e.voting_ends_at ? format.beijingDatetime(new Date(Date.parse(e.voting_ends_at) - 1).toISOString()).slice(5, 10).replace('-', '/') : e.deadline
        }))
        this.setData({
          featuredSeason, picks, rewards: (calendar.home_gifts || calendar.rewards || []).slice(0, 4).map(p => ({
            id:p.id, name: p.name, cover: p.image_url, flowers: p.price, description: p.reward_desc || p.subtitle,
            value: p.list_price ? (p.list_price / 100).toFixed(2) : ''
          })), eventColumns: [0, 1].map(key => ({ key, items: picks.filter((_, i) => i % 2 === key) })),
          loading: false
        }, () => this.scrollToRequestedEvents())
      })
      .catch((err) => this.setData({ loading: false, error: err.message }))
  },

  scrollToRequestedEvents() {
    if (!getApp().globalData.showHomeEvents || !this.data.picks.length) return
    getApp().globalData.showHomeEvents = false
    wx.nextTick(() => wx.pageScrollTo({ selector: '#featured-events', offsetTop: this.headerOffset, duration: 260 }))
  },

  trackScroll(e) { this.scrollPosition = e.detail.scrollLeft },
  showBatch() {
    const start = this.batch * this.batchSize
    this.setData({ fresh: this.pool.slice(start, start + this.batchSize), freshScroll: this.scrollPosition || 0 }, () => this.setData({ freshScroll: 0 }))
  },
  nextFresh() {
    if (!this.pool || this.pool.length <= this.batchSize) return
    this.batch = (this.batch + 1) % Math.ceil(this.pool.length / this.batchSize)
    this.showBatch()
  },
  openEvent(e) { wx.navigateTo({ url: '/pages/event-detail/event-detail?id=' + e.currentTarget.dataset.id }) },
  submitEnrolled(e) { wx.navigateTo({ url: '/pages/submit/submit?event_id=' + e.currentTarget.dataset.id }) },
  goCatalog() { wx.navigateTo({url:'/pages/catalog/catalog'}) },
  goEvents() {
    wx.switchTab({ url: '/pages/events/events' })
  },
  goSubmit() {
    wx.navigateTo({ url: '/pages/submit/submit' })
  },
  goLive(e) {
    if(e.currentTarget.dataset.id) return wx.navigateTo({url:'/pages/service-info/index?id='+e.currentTarget.dataset.id})
    getApp().globalData.homeLiveTopic = e.currentTarget.dataset.topic || '全部'
    wx.switchTab({ url: '/pages/services/services' })
  },
  goMall(e) {
    getApp().globalData.mallRewardId = e?.currentTarget?.dataset.id || null
    wx.switchTab({ url: '/pages/mall/mall' })
  },

  onShareAppMessage() {
    return { title: '龄花里｜用一条视频参加身边的比赛', path: share.withFrom('/pages/home/home') }
  },
  onShareTimeline() {
    return { title: '龄花里｜银龄花开，相聚龄花里' }
  }
})
