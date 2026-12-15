const auth = require('./utils/auth')
const api = require('./utils/request')
const format = require('./utils/format')
const share = require('./utils/share')
const ui = require('./utils/ui')

App({
  globalData: {
    user: null,
    // 从小红花页跳到商城时预选的分类
    mallCategory: null
  },

  onLaunch(options) {
    // 先暂存分享来源，登录时要带给后端
    share.captureLaunch(options)
    this.captureInviteCode(options)
    // 不在启动时登录：游客可以直接浏览，用户在登录页主动点登录才登录。
    // 老用户已有登录凭证但没缓存用户 id 时，补取一次，分享路径才带得上 from
    if (auth.isLoggedIn() && !share.getCachedUserId()) {
      api
        .get('/me')
        .then((user) => auth.setUser(user))
        .catch(() => {})
    }
  },

  onShow(options) {
    // 热启动时从新的分享卡片进来，query 里也会带 from（点赞时使用）
    share.captureLaunch(options)
    this.captureInviteCode(options)
    this.dailyCheckin()
  },

  captureInviteCode(options) {
    const query = options && options.query || {}
    let code = query.invite_code
    if (!code && query.scene) {
      try {
        const match = /^i=([A-Za-z0-9_-]{1,24})$/.exec(decodeURIComponent(query.scene))
        if (match) code = match[1]
      } catch (_) { return }
    }
    if (code) this.globalData.launchInviteCode = String(code).trim()
  },

  // 已登录用户每天第一次打开时打卡一次（游客不打卡；登录成功后登录页会再调一次）。
  // 记住北京日期，同一天从后台切回来不再请求、不再提示
  dailyCheckin() {
    if (!auth.isLoggedIn()) return
    const today = format.chinaDay()
    let last = ''
    try {
      last = wx.getStorageSync(auth.CHECKIN_DAY_KEY) || ''
    } catch (e) {}
    if (last === today || this._checkingIn) return
    this._checkingIn = true
    this.checkinPromise = api
      // auth: false：凭证失效时只清掉登录状态，不自动弹出登录页
      .post('/me/checkin', null, { auth: false })
      .then((res) => {
        try {
          wx.setStorageSync(auth.CHECKIN_DAY_KEY, today)
        } catch (e) {}
        if (this.globalData.user && res.flower_balance !== undefined) this.globalData.user.flower_balance = res.flower_balance
        if (res.bonus > 0 && require('./utils/accessibility').read().checkin_notice) ui.toast(`今日打卡 +${res.bonus} 朵小红花`)
      })
      .catch(() => {}) // 打卡失败不打扰用户，下次进入再试
      .then(() => {
        this._checkingIn = false
        this.checkinPromise = null
      })
  }
})
