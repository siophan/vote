const api = require('../../utils/request')
const icons = require('../../utils/icons')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const auth = require('../../utils/auth')

function levelProgress(user) {
  if (!user) return { percent: 0, text: '' }
  const next = user.next_level_value
  if (!next) return { percent: 100, text: '已达到最高等级' }
  const percent = Math.max(4, Math.min(100, Math.round((user.growth_value / next) * 100)))
  return { percent, text: `距离「${user.next_level_name}」还差 ${next - user.growth_value} 成长值` }
}

// 规则弹窗：模型文档第八章的 7 段文案，数字由 /flower-rules 填入
function rulesParagraphs(rules) {
  const upload = rules.upload
  const like = rules.like
  const out = [
    `上传审核通过的视频，每条得 ${upload.amount} 朵小红花，一天最多发 ${upload.daily_limit} 条；坚持连续拍视频，还有连续打卡额外小红花。`
  ]
  if (rules.invite.inviter > 0 || rules.invite.invitee_first > 0) {
    out.push('转发邀请老朋友来拍视频，朋友第一次成功投稿，你能拿到邀请奖励；新朋友也有新人小红花礼包。')
  }
  // 服务端：第 liker_every*k 次点赞发 liker_amount 朵，且 k*liker_amount <= liker_daily_cap，
  // 所以每天能拿奖励的点赞止于第 liker_every*floor(cap/amount) 次
  const likeTimes = like.liker_amount > 0 ? Math.floor(like.liker_daily_cap / like.liker_amount) * like.liker_every : 0
  out.push(
    likeTimes > 0
      ? `朋友帮你点赞，你拿小红花；你帮别人点赞，每天前 ${likeTimes} 次点赞也能拿小红花。`
      : '朋友帮你点赞，你拿小红花。'
  )
  if (rules.share.amount > 0) out.push('把视频分享出去，有人通过你的链接点赞，还能额外拿分享小红花（一条视频有上限）。')
  if (rules.checkin.amount > 0) out.push('每天来小程序看一看，打卡也能领小红花。')
  out.push('比赛期间，点赞数决定赛道人气排名，赢证书和实物奖品；比赛结束后，小红花不会消失，可以在商城兑换好物、下单抵扣。')
  out.push('温馨提示：本大赛免费参赛，无强制消费；禁止刷赞、刷邀请、多号作弊，违规将扣除小红花并取消参赛资格。')
  return out
}

Page({
  data: {
    user: null,
    summary: null,
    streakText: '',
    showRules: false,
    rulesLoading: false,
    rulesText: [],
    balance: '0',
    progress: { percent: 0, text: '' },
    scope: 'all', // all | city
    rankings: [],
    rankLoading: true,
    icons: {
      bag: icons.bag.orange,
      handshake: icons.handshake.orange,
      flower: icons.flower.orange,
      medal: icons.medal.orange,
      user: icons.user.olive
    }
  },

  onShow() {
    ui.syncTab(this, 2)
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  load() {
    // 游客只看榜单；账户卡片提示登录
    if (!auth.isLoggedIn()) {
      this.setData({ user: null, summary: null, balance: '0', progress: levelProgress(null), scope: 'all' })
      return this.loadRankings()
    }
    // 当天首次打开时打卡还在路上：等它结束再读汇总，避免显示“今天还没打卡”
    const checkin = getApp().checkinPromise || Promise.resolve()
    return Promise.all([this.loadUser(), checkin.then(() => this.loadSummary()), this.loadRankings()])
  },

  loadSummary() {
    return api
      .get('/me/flowers/summary')
      .then((summary) => {
        const streak = summary.streak
        let streakText = '今天投稿并通过审核，开始新的连续天数'
        if (streak.days > 0) {
          const when = streak.today_counted ? '明天' : '今天'
          streakText = `已连续 ${streak.days} 天，${when}投稿通过可得 ${streak.next_bonus} 朵`
        }
        this.setData({ summary, streakText })
      })
      .catch((err) => ui.errorToast(err))
  },

  openRules() {
    this.setData({ showRules: true })
    if (this.data.rulesText.length || this.data.rulesLoading) return
    this.setData({ rulesLoading: true })
    api
      .get('/flower-rules')
      .then((res) => this.setData({ rulesLoading: false, rulesText: rulesParagraphs(res.rules) }))
      .catch((err) => {
        this.setData({ rulesLoading: false, showRules: false })
        ui.errorToast(err)
      })
  },

  closeRules() {
    this.setData({ showRules: false })
  },

  loadUser() {
    return api
      .get('/me')
      .then((user) => {
        getApp().globalData.user = user
        this.setData({ user, balance: format.number(user.flower_balance), progress: levelProgress(user) })
      })
      .catch((err) => ui.errorToast(err))
  },

  loadRankings() {
    const user = this.data.user || getApp().globalData.user
    const city = this.data.scope === 'city' && user ? user.city : ''
    this.setData({ rankLoading: true })
    return api
      .get('/rankings', { city, limit: 20 })
      .then((rankings) =>
        this.setData({
          rankLoading: false,
          rankings: rankings.map((r) => Object.assign({}, r, { likes: format.number(r.like_count) }))
        })
      )
      .catch(() => this.setData({ rankLoading: false, rankings: [] }))
  },

  setScope(e) {
    const scope = e.currentTarget.dataset.scope
    if (scope === this.data.scope) return
    const user = this.data.user
    // 同城榜要知道你在哪个城市：游客先登录
    if (scope === 'city' && !auth.isLoggedIn()) {
      auth.ensureLogin().catch(() => {})
      return
    }
    if (scope === 'city' && !(user && user.city)) {
      ui.confirm('还没设置所在城市', '设置城市后就能看到同城的作品榜单。', '去设置').then((ok) => {
        if (ok) wx.navigateTo({ url: '/pages/profile/profile' })
      })
      return
    }
    this.setData({ scope })
    this.loadRankings()
  },

  noop() {},

  openWork(e) {
    wx.navigateTo({ url: `/pages/work/work?id=${e.currentTarget.dataset.id}` })
  },

  goLedger() {
    auth
      .ensureLogin()
      .then(() => wx.navigateTo({ url: '/pages/ledger/ledger' }))
      .catch(() => {})
  },
  goMall() {
    wx.switchTab({ url: '/pages/mall/mall' })
  },
  goCharity() {
    getApp().globalData.mallCategory = '公益专区'
    wx.switchTab({ url: '/pages/mall/mall' })
  },
  goRanking() {
    wx.pageScrollTo({ selector: '#ranking', offsetTop: -12, duration: 260 })
  },
  // 账户卡片：已登录去「我的」，游客去登录
  tapAccount() {
    if (auth.isLoggedIn()) wx.switchTab({ url: '/pages/mine/mine' })
    else auth.ensureLogin().catch(() => {})
  }
})
