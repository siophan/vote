const api = require('../../utils/request')
const ui = require('../../utils/ui')

Page({
  data: {
    tab: 'manager',
    data: {},
    activeRole: null,
    bindCode: '',
    binding: false
  },

  onLoad(options) {
    const tab = options.tab === 'channel' ? 'channel' : 'manager'
    this.setData({ tab })
    this.load()
  },

  async load() {
    try {
      const data = await api.get('/me/opc', null, { auth: true })
      this.setData({ data })
      this.syncRole()
    } catch (err) {
      if (!err.cancelled) ui.errorToast(err)
    }
  },

  setTab(e) {
    this.setData({ tab: e.currentTarget.dataset.tab })
    this.syncRole()
  },

  syncRole() {
    const { tab, data } = this.data
    this.setData({ activeRole: tab === 'channel' ? data.channel_center : data.manager })
  },

  copyCode() {
    const code = this.data.activeRole && this.data.activeRole.invite_code
    if (code) wx.setClipboardData({ data: code, success: () => ui.toast('专属码已复制') })
  },

  onBindInput(e) {
    this.setData({ bindCode: e.detail.value.trim() })
  },

  async submitBind() {
    if (!this.data.bindCode || this.data.binding) return ui.toast('请输入专属码')
    this.setData({ binding: true })
    try {
      // 已归属其他服务者时后端返回 409 和有效期，走下面的 errorToast 显示后端文案
      const res = await api.post('/opc/bind', { invite_code: this.data.bindCode })
      ui.toast((res && res.message) || '归属服务码绑定成功')
      this.setData({ bindCode: '' })
    } catch (err) {
      if (!err.cancelled) ui.errorToast(err)
    } finally {
      this.setData({ binding: false })
    }
  }
})
