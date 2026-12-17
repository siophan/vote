const api = require('../../utils/request')
const auth = require('../../utils/auth')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const largeText = require('../../utils/large-text')

Page({
  data: { works: [], loading: true, error: '', needLogin: false },

  onShow() {
    largeText.mixin.onShow.call(this)
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  // 没登录（或登录已失效、在登录页选了暂不登录）时不自动打开登录页，否则回到本页 onShow 又会打开，
  // 用户出不去；显示登录提示，点按钮再登录
  load() {
    if (!auth.isLoggedIn()) {
      this.setData({ loading: false, error: '', needLogin: true, works: [] })
      return Promise.resolve()
    }
    return api
      .get('/me/submissions', null, { auth: true })
      .then((works) =>
        this.setData({
          loading: false,
          error: '',
          needLogin: false,
          works: works.map((w) =>
            Object.assign({}, w, {
              statusInfo: format.SUBMISSION_STATUS[w.status] || { text: w.status, tone: '' },
              created: format.datetime(w.created_at),
              likes: format.number(w.like_count)
            })
          )
        })
      )
      .catch((err) => {
        if (err.cancelled) return this.setData({ loading: false, error: '', needLogin: true, works: [] })
        this.setData({ loading: false, error: err.message })
      })
  },

  login() {
    auth
      .ensureLogin()
      .then(() => this.load())
      .catch(ui.errorToast)
  },

  open(e) {
    wx.navigateTo({ url: `/pages/work/work?id=${e.currentTarget.dataset.id}` })
  },

  goSubmit() {
    wx.navigateTo({ url: '/pages/submit/submit' })
  }
})
