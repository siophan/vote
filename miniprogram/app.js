const auth = require('./utils/auth')
const api = require('./utils/request')
const format = require('./utils/format')
const share = require('./utils/share')
const ui = require('./utils/ui')

App({
  globalData: {
    user: null
  },

  onLaunch(options) {
    // 先暂存分享来源，登录时要带给后端
    share.captureLaunch(options)
    share.rememberEntry(options)
  },

  onShow(options) {
    // 热启动时从新的分享卡片进来，query 里也会带 from（点赞时使用）
    share.captureLaunch(options)
    this.captureInviteCode(options)
    // A cold start may have a token but no cached profile. Bind first, then read /me.
    if (auth.isLoggedIn() && !this.globalData.user) {
      const token = auth.getToken()
      const task = Promise.resolve(this.recordingSource)
        .then(() => token === auth.getToken() ? api.get('/me') : null)
        .catch(() => {})
        .finally(() => {
          if (this.restoringProfile === task) this.restoringProfile = null
        })
      this.restoringProfile = task
    }
    this.dailyCheckin()
  },

  captureInviteCode(options) {
    if (options) share.rememberEntry(options)
    const token = auth.getToken()
    if (!token) return
    if (this.recordingSource && this.recordingToken === token) return this.recordingSource
    const first = share.readSignup() || share.readEntry()
    if (!first.entries && !first.signup_ticket) return
    const drain = async () => {
      let pending = first
      while (token === auth.getToken()) {
        try {
          const res = await api.post('/opc/bind', pending, {auth: false})
          if (token !== auth.getToken()) return
          if (res.state === 'pending') ui.toast(res.message)
        } catch (err) {
          // Transient failures leave the original entry available for retry.
          if (token !== auth.getToken() || ![400, 409].includes(err.statusCode)) return
          if (err.statusCode === 409) ui.errorToast(err)
        }
        if (pending.signup_ticket) share.clearSignup()
        share.consumeEntry(pending)
        const next = share.readEntry()
        if (!next.entries || JSON.stringify(next.entries) === JSON.stringify(pending.entries)) return
        pending = next
      }
    }
    this.recordingToken = token
    const task = drain().finally(() => {
      if (this.recordingSource === task) {
        this.recordingSource = null
        this.recordingToken = null
      }
    })
    this.recordingSource = task
    return task
  },

  async ensureSource() {
    const token = auth.getToken()
    if (!token) throw new Error('请登录后重新确认订单')
    await this.captureInviteCode()
    if (token !== auth.getToken()) throw new Error('下单账号已变更')
    if (share.readSignup() || share.readEntry().entries || this.recordingSource) {
      throw new Error('服务来源尚未登记成功，请检查网络后重试，本次未下单')
    }
  },

  // 已登录用户每天第一次打开时打卡一次（游客不打卡；登录成功后登录页会再调一次）。
  // 记住北京日期，同一天从后台切回来不再请求、不再提示
  dailyCheckin() {
    const token = auth.getToken()
    if (!token) return
    const id = this.globalData.user?.id || share.getCachedUserId()
    const today = format.chinaDay()
    let last
    try {
      last = wx.getStorageSync(auth.CHECKIN_DAY_KEY)
    } catch (e) {}
    if (id && last?.id === id && last.day === today) return
    if (this.checkinToken === token) return this.checkinPromise
    this.checkinToken = token
    const task = api
      // auth: false：凭证失效时只清掉登录状态，不自动弹出登录页
      .post('/me/checkin', null, { auth: false })
      .then((res) => {
        if (token !== auth.getToken()) return
        const user = this.globalData.user
        // 冷启动时资料可能在请求期间才恢复，按响应时的用户编号记录。
        const owner = user?.id || id || share.getCachedUserId()
        // 冻结期间不登记当天，解冻后当天仍可打卡；其余情况（含已在其他设备打卡）当天不再请求。
        const recorded = res.recorded === undefined ? res.bonus > 0 : res.recorded
        if (owner && recorded) {
          try {
            wx.setStorageSync(auth.CHECKIN_DAY_KEY, { id: owner, day: today })
          } catch (e) {}
        }
        if (user && res.flower_balance !== undefined) user.flower_balance = res.flower_balance
        if (res.bonus > 0 && require('./utils/accessibility').read().checkin_notice) ui.toast(`今日打卡 +${res.bonus} 朵小红花`)
      })
      .catch(() => {}) // 打卡失败不打扰用户，下次进入再试
      .finally(() => {
        if (this.checkinPromise === task) {
          this.checkinToken = null
          this.checkinPromise = null
        }
      })
    this.checkinPromise = task
    return task
  }
})
