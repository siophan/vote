const api = require('../../utils/request')
const icons = require('../../utils/icons')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const share = require('../../utils/share')
const auth = require('../../utils/auth')
const { errorCode, reportPlaybackError } = require('../../utils/playback-error')

// <channel-video> 只认带 "token/" 前缀的 feed-token（不带会报 fail 1416106）；后端已统一加前缀，这里再兜底
function withTokenPrefix(token) {
  if (!token) return null
  return token.indexOf('token/') === 0 ? token : 'token/' + token
}

Page({
  data: {
    id: null,
    work: null,
    isMine: false,
    status: null,
    created: '',
    likes: '0',
    liked: false,
    votingClosed: false,
    liking: false,
    error: '',
    videoError: '',
    showDebug: false,
    icons: {
      play: icons.play.cream,
      user: icons.user.olive,
      flower: icons.flower.orange,
      link: icons.link.olive
    }
  },

  onLoad(query) {
    require('../../utils/content').content('guide').then(cfg => { this.shareDefault = cfg.share_default }).catch(() => {})
    let env = 'develop'
    try {
      env = wx.getAccountInfoSync().miniProgram.envVersion || 'develop'
    } catch (e) {}
    // 分享链接里的 from 优先，其次用启动时暂存的
    this.directFrom = share.fromQuery(query)
    this.from = this.directFrom || share.getLaunchFrom()
    this.setData({ id: Number(query.id), showDebug: env !== 'release' })
    this.load()
  },

  load() {
    // 游客也能看作品；已登录时再取自己的信息，判断是不是自己的作品
    const me = auth.isLoggedIn() ? api.get('/me').catch(() => null) : Promise.resolve(null)
    return Promise.all([api.get(`/submissions/${this.data.id}`), me])
      .then(([work, me]) => {
        work = Object.assign({}, work, { feed_token: withTokenPrefix(work.feed_token) })
        if (!work.feed_token) reportPlaybackError(work, 'missing_token')
        this.setData({
          work,
          isMine: !!(me && work.author && work.author.id === me.id),
          status: format.SUBMISSION_STATUS[work.status] || null,
          created: format.date(work.created_at),
          likes: format.number(work.like_count),
          liked: !!work.liked,
          archivedEvent: !work.event_available,
          votingClosed: !work.voting_enabled || (!!work.voting_ends_at && Date.parse(work.voting_ends_at) <= Date.now()),
          error: ''
        })
        if (me) this.postReferral(work, me.id)
        this.syncShareMenu(work)
      })
      .catch((err) => this.setData({ error: err.message }))
  },

  // 记一次分享来源（从分享卡片直接打开、看的人已登录才记）。游客打开后在本页登录（比如点赞时），
  // 登录后再补记；每次打开页面只记一次
  postReferral(work, meId) {
    if (this.referralPosted || !work || work.status !== 'approved') return
    if (!meId || !this.directFrom || this.directFrom === meId) return
    this.referralPosted = true
    api.post('/submissions/' + work.id + '/referral?sender_id=' + this.directFrom, null, { auth: false }).catch(() => {})
  },

  // 小程序里打不开视频号网页链接，只能复制后到微信聊天里点开；分步说清楚
  copyLink() {
    if (!this.data.work.video_url) return ui.toast("暂未提供视频链接")
    wx.setClipboardData({
      data: this.data.work.video_url,
      success: () => {
        wx.hideToast()
        wx.showModal({
          title: '链接已复制',
          content: '1. 回到微信，打开「文件传输助手」或任意聊天\n2. 长按输入框，粘贴并发送\n3. 点一下发出的链接，就能看视频',
          showCancel: false,
          confirmText: '知道了',
          confirmColor: '#d97945'
        })
      }
    })
  },

  // 一次播放失败只上报一次，体验版和开发版额外显示错误码。
  onVideoError(e) {
    const work = this.data.work
    if (!work || !work.feed_token) return
    const code = errorCode(e && e.detail)
    this.setData({
      'work.feed_token': null,
      videoError: code === 'unknown' ? '微信未返回错误码' : '微信错误码 ' + code
    })
    reportPlaybackError(work, code)
  },

  like() {
    const { work, liked, liking, isMine, votingClosed } = this.data
    if (liking || liked) return
    if (isMine) return ui.toast('不能给自己的作品点赞')
    if (votingClosed) return ui.toast(work.voting_disabled_reason || '本赛事已结束点赞')
    if (work.status !== 'approved') return ui.toast('作品审核通过后才能点赞')
    this.setData({ liking: true })
    // 只在有合法来源时才带 from_user_id（不能传空串或 null）
    const body = this.from ? { from_user_id: this.from } : {}
    const wasGuest = !auth.isLoggedIn()
    auth
      .ensureLogin()
      .then(() => {
        if (wasGuest) {
          const user = getApp().globalData.user
          this.postReferral(work, user && user.id)
        }
        return api.post(`/submissions/${work.id}/like`, body)
      })
      .then((res) => {
        this.setData({
          liking: false,
          liked: true,
          'work.like_count': res.like_count,
          likes: format.number(res.like_count)
        })
        const user = getApp().globalData.user
        if (user) user.flower_balance = res.flower_balance
        if (!res.already_liked) ui.toast(res.liker_bonus > 0 ? `点赞成功，+${res.liker_bonus} 朵小红花` : '点赞成功')
      })
      .catch((err) => {
        this.setData({ liking: false })
        ui.errorToast(err)
      })
  },

  goEvent() {
    if(this.data.archivedEvent) return wx.switchTab({url:'/pages/events/events'})
    wx.navigateTo({ url: `/pages/event-detail/event-detail?id=${this.data.work.event_id}` })
  },

  syncShareMenu(work) {
    // 未通过审核的作品别人打不开，不让分享出去
    if (work.status === 'approved') wx.showShareMenu({ menus: ['shareAppMessage'] })
    else wx.hideShareMenu()
  },

  onShareAppMessage() {
    const work = this.data.work || {}
    if (work.status !== 'approved') {
      return share.card({ title: '龄花里｜用一条视频参加身边的比赛', path: '/pages/home/home' })
    }
    const template = work.share_template || this.shareDefault || '{作品}｜来看看我的参赛作品'
    const title = share.shareTitle(template, { work: work.title || '龄花里作品', event: work.event_title })
    return share.card({ title, path: `/pages/work/work?id=${this.data.id}`, imageUrl: work.cover_url || undefined })
  }
})
