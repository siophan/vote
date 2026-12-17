const { navigation, goBack, support, roleType, roleName, areaLabel } = require('./common')
const { beijingDatetime } = require('../../utils/format')
const api = require('../../utils/request')
const auth = require('../../utils/auth')
const largeText = require('../../utils/large-text')

const smsHints = {
  both: '审核结束后，平台会向申请时填写的手机号发送短信。',
  approved: '审核通过后，平台会向您发送短信。',
  rejected: '如申请被驳回，平台会向您发送短信。',
  accepted: '短信通知已提交，请留意查收。',
  failed: '短信未能发送，请以本页审核结果为准。',
  unknown: '短信发送结果待核实，请以本页审核结果为准。'
}

const labels = { pending: '审核中', approved: '已通过', rejected: '已驳回' }

Page({
  data: {
    ...navigation('申请进度'),
    status: '',
    loading: true,
    error: ''
  },

  goBack,
  support,

  onLoad(options) {
    const tab = options.tab === 'channel' ? 'channel' : 'manager'
    this.setData({ tab, role: roleName(tab) })
  },

  onShow() {
    largeText.mixin.onShow.call(this)
    this.visible = true
    this.load()
  },

  onHide() {
    this.visible = false
    clearTimeout(this.timer)
  },

  onUnload() {
    this.onHide()
  },

  async onPullDownRefresh() {
    try { await this.load() } finally { wx.stopPullDownRefresh() }
  },

  async load() {
    if (this.busy) return
    clearTimeout(this.timer)
    if (!auth.isLoggedIn()) {
      this.setData({ loading: false, error: '请登录后查看申请进度', status: '' })
      return
    }
    this.busy = true
    try {
      const { application: row } = await api.get('/me/opc/applications/' + roleType(this.data.tab),
        null, { auth: true, retry: false })
      this.setData(row ? {
        error: '', status: row.status, statusText: labels[row.status],
        smsHint: smsHints[row.sms_status] || '',
        reason: row.reason, direction: row.direction, community: areaLabel(row.region, row.community),
        submittedAt: beijingDatetime(row.created_at), reviewedAt: beijingDatetime(row.reviewed_at)
      } : { status: '', error: '' })
    } catch (err) {
      this.setData({ error: err.message || '暂时无法获取申请进度' })
    } finally {
      this.busy = false
      this.setData({ loading: false })
      if (this.visible && this.data.status === 'pending' && auth.isLoggedIn()) {
        this.timer = setTimeout(() => this.load(), 15000)
      }
    }
  },

  retry() {
    if (auth.isLoggedIn()) return this.load()
    auth.ensureLogin().then(() => this.load()).catch(() => {})
  },

  apply() {
    wx.redirectTo({ url: '/pages/opc/apply?tab=' + this.data.tab })
  },

  center() {
    const pages = getCurrentPages()
    const previous = pages[pages.length - 2]
    if (previous && previous.route === 'pages/opc/index' && previous.data.tab === this.data.tab) {
      wx.navigateBack()
    } else wx.redirectTo({ url: '/pages/opc/index?tab=' + this.data.tab })
  }
})
