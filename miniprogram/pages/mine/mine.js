const api = require('../../utils/request')
const auth = require('../../utils/auth')
const icons = require('../../utils/icons')
const format = require('../../utils/format')
const ui = require('../../utils/ui')

Page({
  data: {
    loggedIn: false,
    user: null,
    balance: '0',
    percent: 0,
    enrollments: [],
    deleting: false,
    icons: {
      user: icons.user.olive,
      film: icons.film.orange,
      edit: icons.edit.orange,
      box: icons.box.orange,
      list: icons.list.orange,
      chevron: icons.chevron.muted
    }
  },

  onShow() {
    ui.syncTab(this, 4)
    this.load()
  },

  load() {
    // 游客：显示登录卡片，不请求个人数据
    if (!auth.isLoggedIn()) {
      this.setData({ loggedIn: false, user: null, enrollments: [], balance: '0', percent: 0 })
      return
    }
    this.setData({ loggedIn: true })
    Promise.all([api.get('/me'), api.get('/me/enrollments')])
      .then(([user, enrollments]) => {
        getApp().globalData.user = user
        const next = user.next_level_value
        this.setData({
          user,
          enrollments,
          balance: format.number(user.flower_balance),
          percent: next ? Math.max(4, Math.min(100, Math.round((user.growth_value / next) * 100))) : 100
        })
      })
      .catch((err) => {
        // 凭证失效（过期或已注销）时 request 已清掉登录状态，回到游客卡片
        if (err.statusCode === 401) this.load()
        else ui.errorToast(err)
      })
  },

  login() {
    auth.ensureLogin().catch(() => {})
  },

  // 作品、资料、订单、账本都要登录后才能看
  go(e) {
    const url = e.currentTarget.dataset.url
    auth
      .ensureLogin()
      .then(() => wx.navigateTo({ url }))
      .catch(() => {})
  },

  openEvent(e) {
    wx.navigateTo({ url: `/pages/event-detail/event-detail?id=${e.currentTarget.dataset.id}` })
  },

  openAgreement(e) {
    wx.navigateTo({ url: `/pages/agreement/agreement?type=${e.currentTarget.dataset.type}` })
  },

  logout() {
    ui.confirm('退出登录', '退出后仍可浏览赛事和作品，报名、投稿、点赞需要重新登录。', '退出登录').then((ok) => {
      if (!ok) return
      auth.clearToken()
      ui.toast('已退出登录')
      this.load()
    })
  },

  deleteAccount() {
    if (this.data.deleting) return
    ui.confirm(
      '注销账号',
      '注销后，你的头像、昵称、城市等资料会被清除，小红花余额和成长值将作废，且无法恢复。有未完成的订单时不能注销。确定要注销吗？',
      '确认注销'
    )
      .then((ok) => {
        if (!ok) throw new Error('')
        this.setData({ deleting: true })
        return api.request('/me', { method: 'DELETE', auth: true })
      })
      .then(() => {
        this.setData({ deleting: false })
        auth.clearToken()
        ui.notice('账号已注销', '感谢你曾经的参与。以后想回来，随时可以重新登录。')
        this.load()
      })
      .catch((err) => {
        this.setData({ deleting: false })
        if (err && err.message) ui.errorToast(err)
      })
  }
})
