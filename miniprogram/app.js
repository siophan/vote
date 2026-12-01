const auth = require('./utils/auth')
const api = require('./utils/request')
const format = require('./utils/format')
const share = require('./utils/share')
const ui = require('./utils/ui')

const CHECKIN_DAY_KEY = 'lhl_checkin_day'

App({
  globalData: {
    user: null,
    // 从小红花页跳到商城时预选的分类
    mallCategory: null
  },

  onLaunch(options) {
    // 先暂存分享来源，登录时要带给后端
    share.captureLaunch(options)
    // wx.login 是静默登录，不打扰用户；失败时各页面请求会再次尝试
    auth
      .ensureLogin()
      .then(() => {
        // 老用户已有登录凭证但没缓存用户 id 时，补取一次，分享路径才带得上 from
        if (!share.getCachedUserId()) return api.get('/me', null, { auth: true }).then((user) => auth.setUser(user))
      })
      .catch(() => {})
  },

  onShow(options) {
    // 热启动时从新的分享卡片进来，query 里也会带 from（点赞时使用）
    share.captureLaunch(options)
    this.dailyCheckin()
  },

  // 每天第一次打开时打卡一次。记住北京日期，同一天从后台切回来不再请求、不再提示
  dailyCheckin() {
    const today = format.chinaDay()
    let last = ''
    try {
      last = wx.getStorageSync(CHECKIN_DAY_KEY) || ''
    } catch (e) {}
    if (last === today || this._checkingIn) return
    this._checkingIn = true
    this.checkinPromise = api
      .post('/me/checkin')
      .then((res) => {
        try {
          wx.setStorageSync(CHECKIN_DAY_KEY, today)
        } catch (e) {}
        if (this.globalData.user && res.flower_balance !== undefined) this.globalData.user.flower_balance = res.flower_balance
        if (res.bonus > 0) ui.toast(`今日打卡 +${res.bonus} 朵小红花`)
      })
      .catch(() => {}) // 打卡失败不打扰用户，下次进入再试
      .then(() => {
        this._checkingIn = false
        this.checkinPromise = null
      })
  }
})
