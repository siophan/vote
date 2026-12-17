const { asset } = require('../../utils/assets')
const auth = require('../../utils/auth')
const { navigation, goBack, support, roleType } = require('./common')
const api = require('../../utils/request')
const ui = require('../../utils/ui')
const largeText = require('../../utils/large-text')

Page({
  data: {
    ...navigation('OPC 主理人中心'),
    benefits: [
      { icon: 'identity', title: '专属身份', desc: '主理人专属认证标识' },
      { icon: 'resources', title: '社区资源', desc: '优先对接平台活动资源' },
      { icon: 'growth', title: '成长赋能', desc: '运营培训与工具支持' },
      { icon: 'partner', title: '服务伙伴', desc: '一对一专属客服协助' }
    ],
    communityImage: asset('opc-community.png'),
    codeFocus: false,
    loading: true,
    loadError: false,
    tab: 'manager',
    data: {},
    activeRole: null,
    application: null,
    bindCode: '',
    binding: false
  },

  onLoad(options) {
    const tab = options.tab === 'channel' ? 'channel' : 'manager'
    this.setData({ tab })
  },

  goBack,
  support,

  onShow() {
    largeText.mixin.onShow.call(this)
    if (auth.isLoggedIn()) return this.load()
    this.setData({ loading: false, loadError: false, data: {}, activeRole: null, application: null })
  },

  apply() {
    const { tab, application } = this.data
    if (application && application.status === 'pending') return this.progress()
    wx.navigateTo({ url: '/pages/opc/apply?tab=' + tab })
  },

  progress() {
    const tab = this.data.tab
    auth.ensureLogin()
      .then(() => wx.navigateTo({ url: '/pages/opc/progress?tab=' + tab }))
      .catch(ui.errorToast)
  },

  openBenefit(e) {
    if (e.currentTarget.dataset.icon === 'partner') support()
  },

  focusCode() {
    wx.pageScrollTo({ selector: '.card', duration: 0, success: () => this.setData({ codeFocus: true }) })
  },

  blurCode() {
    this.setData({ codeFocus: false })
  },

  async load() {
    this.setData({ loading: true, loadError: false })
    try {
      const data = await api.get('/me/opc', null, { auth: true })
      this.setData({ data })
      this.syncRole()
    } catch (err) {
      this.setData({ loadError: true })
      if (!err.cancelled) ui.errorToast(err)
    } finally {
      this.setData({ loading: false })
    }
  },

  setTab(e) {
    this.setData({ tab: e.currentTarget.dataset.tab })
    this.syncRole()
  },

  syncRole() {
    const { tab, data } = this.data
    this.setData({
      activeRole: (tab === 'channel' ? data.channel_center : data.manager) || null,
      application: (data.applications && data.applications[roleType(tab)]) || null
    })
  },

  copyCode() {
    const code = this.data.activeRole && this.data.activeRole.invite_code
    if (code) wx.setClipboardData({ data: code, success: () => ui.toast('专属码已复制') })
  },

  onBindInput(e) {
    this.setData({ bindCode: e.detail.value.trim() })
  },

  async submitBind() {
    if (this.data.binding) return
    if (!this.data.bindCode) return ui.toast('请输入专属码')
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
