const api = require('../../utils/request')
const auth = require('../../utils/auth')
const ui = require('../../utils/ui')
const format = require('../../utils/format')
const share = require('../../utils/share')
const access = require('../../utils/accessibility')
const { logo } = require('../../utils/assets')

Page({
  data: {
    logo,
    user: null,
    center: null,
    today: null,
    rules: null,
    inviteStats: { rewarded: 0, pending: 0 },
    scope: 'all',
    ranks: [],
    expanded: false,
    myRank: null,
    more: false,
    loadingRank: false,
    rankError: '',
    error: '',
    support: {},
    prefs: {}
  },

  onShow() {
    require('../../utils/content').showBrand(this)
    ui.syncTab(this, 4)
    this.setData({ prefs: access.read() })
    this.refresh()
    const intent = getApp().globalData.memberIntent
    if (intent) {
      delete getApp().globalData.memberIntent
      if (intent === 'rules') wx.nextTick(() => this.showRules())
      else if (intent === 'ranking' && !this.data.expanded) this.toggleRanks()
    }
    access.speak('mine')
    this.scheduleMidnight()
  },

  scheduleMidnight() {
    clearTimeout(this.timer)
    this.timer = setTimeout(() => {
      getApp().dailyCheckin()
      this.refresh()
      this.scheduleMidnight()
    }, 86400000 - ((Date.now() + 8 * 3600000) % 86400000) + 200)
  },

  onHide() { clearTimeout(this.timer); access.stop() },
  onUnload() { clearTimeout(this.timer); access.stop() },
  onPullDownRefresh() { this.refresh().finally(() => wx.stopPullDownRefresh()) },

  refresh() {
    const token = auth.getToken()
    if (token !== this.token) {
      this.token = token
      this.setData({
        user: null, center: null, today: null,
        inviteStats: { rewarded: 0, pending: 0 },
        scope: 'all', expanded: false, balance: '—', likes: '—'
      })
    }
    return Promise.all([
      this.loadCenter(token),
      this.loadRanks(false),
      api.get('/flower-rules').then((r) => this.setData({ rules: r.rules })).catch(() => {}),
      api.get('/support').then((support) => this.setData({ support })).catch(() => {})
    ])
  },

  async loadCenter(token) {
    if (!token) return this.setData({ error: '' })
    try {
      await getApp().checkinPromise
      const [center, summary] = await Promise.all([
        api.get('/me/center'),
        api.get('/me/flowers/summary').catch(() => null)
      ])
      if (auth.getToken() !== token) return
      const user = center.profile
      const next = user.next_level_value
      auth.setUser(user)
      access.store(center.accessibility)
      const likes = user.received_like_count
      this.setData({
        user,
        center,
        today: center.today,
        inviteStats: summary && summary.invites ? summary.invites : { rewarded: 0, pending: 0 },
        prefs: center.accessibility,
        error: '',
        balance: format.number(user.flower_balance),
        likes: likes >= 10000 ? +(likes / 10000).toFixed(1) + '万' : format.number(likes),
        percent: next ? Math.min(100, Math.round((100 * user.growth_value) / next)) : 100
      })
      // 服务端的无障碍设置已写回本地，tabBar 的大字模式跟着同步
      ui.syncTab(this, 4)
    } catch (err) {
      if (err.statusCode === 401) this.refresh()
      else this.setData({ error: err.message })
    }
  },

  async loadRanks(append) {
    const seq = (this.rankSeq = (this.rankSeq || 0) + 1)
    const { scope, expanded, ranks } = this.data
    const existing = append ? ranks : []
    this.setData({ loadingRank: true, rankError: '' })
    try {
      const { current } = await api.get('/seasons')
      const res = current
        ? await api.get('/center/rankings', { scope, season_id: current.id, offset: existing.length, limit: expanded ? 30 : 3 })
        : { items: [], has_more: false, my_rank: null }
      if (seq !== this.rankSeq) return
      const ids = new Set(existing.map((x) => x.id))
      this.setData({
        ranks: existing.concat(
          res.items
            .filter((x) => !ids.has(x.id))
            .map((x) => ({ ...x, category: x.event_title, likes: format.number(x.like_count) }))
        ),
        more: res.has_more,
        myRank: res.my_rank,
        loadingRank: false
      })
    } catch (err) {
      if (seq === this.rankSeq) {
        this.setData({ ranks: existing, more: false, myRank: null, rankError: err.message, loadingRank: false })
      }
    }
  },

  async selectRank(e) {
    const scope = e.currentTarget.dataset.scope
    if (scope === 'city' && !this.data.user?.city) {
      try {
        await auth.ensureLogin()
        const user = await api.get('/me')
        if (!user.city) return wx.navigateTo({ url: '/pages/profile/profile' })
      } catch (err) {
        return ui.errorToast(err)
      }
    }
    this.setData({ scope, expanded: false, ranks: [], myRank: null })
    return this.loadRanks(false)
  },

  toggleRanks() {
    this.setData({ expanded: !this.data.expanded })
    return this.loadRanks(false)
  },

  moreRanks() {
    if (this.data.more && !this.data.loadingRank) this.loadRanks(true)
  },

  showRules() {
    wx.navigateTo({ url: '/pages/flower-rules/index' })
  },

  go(e) {
    const url = e.currentTarget.dataset.url
    auth.ensureLogin().then(() => wx.navigateTo({ url })).catch(ui.errorToast)
  },

  goMall() {
    wx.navigateTo({ url: '/pages/flower-mall/flower-mall' })
  },

  goCharity() {
    wx.navigateTo({ url: '/pages/flower-mall/flower-mall?tab=charity' })
  },

  goEvents() {
    wx.switchTab({ url: '/pages/events/events' })
  },

  goSubmit() {
    auth.ensureLogin().then(() => wx.navigateTo({ url: '/pages/submit/submit' })).catch(ui.errorToast)
  },

  goInvitePoster() {
    auth.ensureLogin().then(() => wx.navigateTo({ url: '/pages/invite-poster/index' })).catch(ui.errorToast)
  },

  onShareAppMessage() {
    return { title: '来龄花里，和我一起参赛', path: share.withFrom('/pages/home/home') }
  }
})
