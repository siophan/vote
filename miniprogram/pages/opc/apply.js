const { navigation, goBack, support, roleType, roleName, areaLabel } = require('./common')
const api = require('../../utils/request')
const auth = require('../../utils/auth')
const ui = require('../../utils/ui')
const largeText = require('../../utils/large-text')

Page(Object.assign({}, largeText.mixin, {
  data: {
    ...navigation('入驻申请'),
    directions: ['社区服务', '文化活动', '健康养生', '邻里互助', '好物分享'],
    direction: '文化活动',
    region: [],
    community: '',
    detail: '',
    realName: '',
    phone: '',
    note: '',
    reason: '',
    loading: false,
    loadError: false,
    sending: false
  },

  goBack,

  onLoad(options) {
    const tab = options.tab === 'channel' ? 'channel' : 'manager'
    this.setData({ tab, role: roleName(tab) })
    if (auth.isLoggedIn()) return this.load()
  },

  async load() {
    this.setData({ loading: true, loadError: false })
    try {
      const { application } = await api.get('/me/opc/applications/' + roleType(this.data.tab), null, { auth: true })
      if (!application) return
      if (application.status === 'pending') return this.progress()
      if (application.status === 'rejected') {
        this.setData({
          region: application.region,
          detail: application.community,
          community: areaLabel(application.region, application.community),
          direction: application.direction,
          realName: application.real_name,
          phone: application.phone,
          note: application.note,
          reason: application.reason
        })
      }
    } catch (err) {
      this.setData({ loadError: true })
      ui.errorToast(err)
    } finally {
      this.setData({ loading: false })
    }
  },

  chooseDirection(e) {
    this.setData({ direction: e.currentTarget.dataset.name })
  },

  chooseRegion(e) {
    const region = e.detail.value
    wx.showModal({
      title: '填写街道或社区',
      editable: true,
      placeholderText: '例如 群力社区',
      content: this.data.detail,
      success: ({ confirm, content }) => {
        if (!confirm) return
        const detail = (content || '').trim()
        if (!detail || detail.length > 100) return ui.toast('请填写 1–100 字的街道或社区')
        this.setData({ region, detail, community: areaLabel(region, detail) })
      }
    })
  },

  privacy() {
    wx.navigateTo({ url: '/pages/agreement/agreement?type=privacy' })
  },

  terms() {
    wx.showModal({
      title: this.data.role + '服务协议',
      content: '请联系人工客服获取完整协议，阅读后再办理入驻。',
      confirmText: '联系客服',
      success: ({ confirm }) => { if (confirm) support() }
    })
  },

  progress() {
    wx.redirectTo({ url: '/pages/opc/progress?tab=' + this.data.tab })
  },

  async submit(e) {
    const { realName = "", phone = "", note = "" } = e.detail.value
    const { sending, tab, role, region, detail, direction } = this.data
    if (sending) return
    if (!realName.trim()) return ui.toast('请输入您的真实姓名')
    if (!/^1[3-9]\d{9}$/.test(phone)) return ui.toast('请输入正确的手机号码')
    if (!detail || region.length !== 3) return ui.toast('请选择所在社区')
    this.setData({ sending: true })
    try {
      if (!await ui.confirm('提交' + role + '申请', '确认将填写的资料提交给平台，用于入驻审核和联系您？', '提交')) return
      await api.post('/opc/applications', {
        type: roleType(tab), real_name: realName.trim(), phone, region, community: detail, direction, note: note.trim()
      })
      this.progress()
    } catch (err) {
      ui.errorToast(err)
      if (err.statusCode === 409) {
        // 游客提交时才登录，该账号可能已由运营直接开通，没有申请记录。
        const stack = getCurrentPages()
        const prev = stack[stack.length - 2]
        if (prev && prev.route === 'pages/opc/index' && prev.data.tab === tab) wx.navigateBack()
        else wx.redirectTo({ url: '/pages/opc/index?tab=' + tab })
      }
    } finally {
      this.setData({ sending: false })
    }
  }
}))
