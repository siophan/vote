const api = require('../../utils/request')
const auth = require('../../utils/auth')
const access = require('../../utils/accessibility')
const ui = require('../../utils/ui')
const largeText = require('../../utils/large-text')
Page({
  data: { largeText: !!access.read().large_text, prefs: access.read(), loggedIn: false, busy: false, ready: false, error: '' },
  onShow() { largeText.mixin.onShow.call(this); this.load() },
  async load() {
    const token = auth.getToken()
    this.setData({ loggedIn: !!token, ready: !token, prefs: access.read(), error: '' })
    if (!token) return
    try {
      const prefs = await api.get('/me/accessibility')
      if (token !== auth.getToken()) return
      access.store(prefs); this.setData({ prefs, ready: true, largeText: !!prefs.large_text })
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
      access.store(prefs); this.setData({ prefs, largeText: !!prefs.large_text })
      if (e.currentTarget.dataset.key === 'narration') { if (prefs.narration) access.speak('mine'); else access.stop() }
    } catch (err) { ui.errorToast(err); this.load() }
    finally { this.setData({ busy: false }) }
  },
  onHide() { access.stop() }, onUnload() { access.stop() },
  async logout() {
    if (await ui.confirm('退出登录','退出后仍可用游客身份浏览。','退出登录')) {
      auth.clearToken(); wx.switchTab({ url: '/pages/mine/mine' })
    }
  },
  async remove() {
    if (this.data.busy || !await ui.confirm('注销账号','注销会清除个人资料，小红花余额和成长值将作废，无法恢复。有未完成的订单时不能注销。','确认注销')) return
    this.setData({ busy: true })
    try { await api.request('/me', { method: 'DELETE', auth: true }); auth.clearToken(); ui.toast('账号已注销'); wx.switchTab({ url: '/pages/mine/mine' }) }
    catch (e) { ui.errorToast(e) } finally { this.setData({ busy: false }) }
  }
})
