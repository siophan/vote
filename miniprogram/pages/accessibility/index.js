const api = require('../../utils/request')
const auth = require('../../utils/auth')
const access = require('../../utils/accessibility')
const ui = require('../../utils/ui')
Page({
  data: { prefs: access.read(), loggedIn: false, busy: false, ready: false, error: '' },
  onShow() { this.load() },
  async load() {
    const token = auth.getToken()
    this.setData({ loggedIn: !!token, ready: !token, prefs: access.read(), error: '' })
    if (!token) return
    try {
      const prefs = await api.get('/me/accessibility')
      if (token !== auth.getToken()) return
      access.store(prefs); this.setData({ prefs, ready: true })
    } catch (e) { this.setData({ error: e.message }) }
  },
  async change(e) {
    if (this.data.busy || !this.data.ready) return
    const prefs = { ...this.data.prefs, [e.currentTarget.dataset.key]: e.detail.value }
    const token = auth.getToken()
    this.setData({ busy: true })
    try {
      if (token) await api.request('/me/accessibility', { method: 'PUT', auth: true, data: prefs })
      if (token !== auth.getToken()) return this.load()
      access.store(prefs); this.setData({ prefs })
      if (e.currentTarget.dataset.key === 'narration') { if (prefs.narration) access.speak('mine'); else access.stop() }
    } catch (err) { ui.errorToast(err); this.load() }
    finally { this.setData({ busy: false }) }
  },
  onHide() { access.stop() }, onUnload() { access.stop() },
  async logout() {
    const token = auth.getToken()
    if (this.data.busy || !token) return
    if (await ui.confirm('退出登录','退出后仍可用游客身份浏览。','退出登录') && token === auth.getToken()) {
      auth.clearToken(); wx.switchTab({ url: '/pages/mine/mine' })
    }
  },
  async remove() {
    const token = auth.getToken()
    if (this.data.busy || !token) return
    this.setData({ busy: true })
    try {
      if (!await ui.confirm('注销账号','注销会清除个人资料，小红花余额和成长值将作废，无法恢复。有未完成的订单时不能注销。','确认注销')) return
      if (token !== auth.getToken()) return
      await api.request('/me', { method: 'DELETE', auth: true, retry: false })
      if (token !== auth.getToken()) return
      auth.clearToken()
      ui.toast('账号已注销')
      wx.switchTab({ url: '/pages/mine/mine' })
    } catch (e) {
      ui.errorToast(e)
    } finally {
      this.setData({ busy: false, loggedIn: auth.isLoggedIn() })
    }
  }
})
