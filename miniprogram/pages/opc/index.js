const { asset } = require('../../utils/assets')
const auth = require('../../utils/auth')
const { navigation, goBack, support, roleType } = require('./common')
const config = require('../../config')
const api = require('../../utils/request')
const ui = require('../../utils/ui')

const managerTitle = 'OPC 社区主理人'

function displayTiers(rows) {
  return (rows || []).map(row => ({
    ...row, threshold: String(row.min_gmv).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  }))
}

function tabState(tab) {
  return { tab, navTitle: tab === 'channel' ? '渠道服务中心' : managerTitle }
}

Page({
  data: {
    ...navigation(managerTitle),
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
    qrEnv: config.QR_ENV,
    hasStatements: false,
    billRows: [],
    billItems: [],
    selectedBill: 0,
    states: {waiting:'待过退货期', ready:'待结算', adjusting:'下期冲回', settled:'已结算',
      pending_hold:'暂挂', reversed:'已冲正', excluded:'不计分润', unpaid:'待付款'},
    binding: false
  },

  onLoad(options) {
    const tab = options.tab === 'channel' ? 'channel' : 'manager'
    this.setData(tabState(tab))
  },

  goBack,
  support,

  onShow() {
    if (auth.isLoggedIn()) return this.load()
    this.billRequest = (this.billRequest || 0) + 1
    this.billDetail = (this.billDetail || 0) + 1
    this.setData({hasStatements:false, billItems:[], billRows:[], selectedBill:0})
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
      const token = auth.getToken()
      const data = await api.get('/me/opc', null, { auth: true })
      if (!token || token !== auth.getToken()) return this.onShow()
      this.setData({ data: { ...data, tier_table: displayTiers(data.tier_table) } })
      this.syncRole()
    } catch (err) {
      this.setData({ loadError: true })
      if (!err.cancelled) ui.errorToast(err)
    } finally {
      this.setData({ loading: false })
    }
  },

  setTab(e) {
    this.setData(tabState(e.currentTarget.dataset.tab))
    this.syncRole()
  },

  syncRole() {
    const { tab, data } = this.data
    const role = (tab === 'channel' ? data.channel_center : data.manager) || null
    this.setData({
      hasStatements: (data.statement_roles || []).includes(roleType(tab)),
      activeRole: role, billRows: [], billMore: false, billItems: [], selectedBill: 0, billError: false,
      roleLedgers: role ? (data.ledgers || []).filter(r =>
        (tab === 'channel' ? r.channel_id : r.manager_id) === role.id) : [],
      qrError: false,
      qrUrl: role && role.promotion_source
        ? config.API_BASE + '/opc/qr/' + role.promotion_source + '?env=' + config.QR_ENV : '',
      application: (data.applications && data.applications[roleType(tab)]) || null
    })
    this.billRequest = (this.billRequest || 0) + 1
    this.billDetail = (this.billDetail || 0) + 1
    if ((role || this.data.hasStatements) && auth.isLoggedIn()) this.loadBills()
  },

  async loadBills() {
    const role = this.data.activeRole
    if (!role && !this.data.hasStatements) return
    const seq = ++this.billRequest
    const rows = this.data.billRows
    this.setData({ billError: false, loadingBills: true })
    try {
      const filter = this.data.data.statement_roles ? {role:roleType(this.data.tab)} : {pid:role.id}
      const page = await api.get('/me/opc/bills', { ...filter, offset: rows.length }, { auth: true })
      if (seq !== this.billRequest) return
      const items = page.items.map(b => ({ ...b, total: (b.due / 100).toFixed(2),
        current: (b.amount / 100).toFixed(2), previous: (b.carry / 100).toFixed(2) }))
      this.setData({ billRows: rows.concat(items), billMore: page.more })
    } catch (_) {
      if (seq === this.billRequest) this.setData({ billError: true })
    } finally {
      if (seq === this.billRequest) this.setData({ loadingBills: false })
    }
  },

  async viewBill(e) {
    const id = Number(e.currentTarget.dataset.id)
    if (!this.data.activeRole && !this.data.hasStatements) return
    const seq = this.billDetail = (this.billDetail || 0) + 1
    if (this.data.selectedBill === id) return this.setData({ selectedBill: 0, billItems: [] })
    try {
      const res = await api.get('/me/opc/bills/' + id, null, { auth: true })
      if (seq !== this.billDetail) return
      this.setData({ selectedBill: id, billItems: res.items.map(line => ({ ...line,
        total: (line.amount / 100).toFixed(2), net: (line.profit / 100).toFixed(2) })) })
    } catch (err) { if (!err.cancelled) ui.errorToast(err) }
  },

  qrFailed(e) {
    if (e.currentTarget.dataset.url === this.data.qrUrl) this.setData({ qrError: true })
  },

  onShareAppMessage() {
    const role = this.data.activeRole
    if (!role || !role.promotion_source) return { title: '龄花里', path: '/pages/home/home' }
    return { title: role.name + ' 邀您参加龄花里赛事',
      path: '/pages/home/home?src=' + role.promotion_source }
  },

  async savePromotion() {
    if (this.data.saving || !this.data.qrUrl || this.data.qrError) return
    const { qrUrl, activeRole, tab } = this.data
    this.setData({ saving: true })
    try {
      const info = await new Promise((resolve, reject) =>
        wx.getImageInfo({ src: qrUrl, success: resolve, fail: reject }))
      const canvas = await new Promise(resolve => wx.createSelectorQuery().in(this)
        .select('#promotionCanvas').fields({ node: true }).exec(r => resolve(r[0] && r[0].node)))
      if (!canvas) throw new Error('画布未就绪')
      canvas.width = 750
      canvas.height = 1050
      const ctx = canvas.getContext('2d')
      const qr = canvas.createImage()
      await new Promise((resolve, reject) => { qr.onload = resolve; qr.onerror = reject; qr.src = info.path })
      ctx.fillStyle = '#fff8ef'
      ctx.fillRect(0, 0, 750, 1050)
      ctx.fillStyle = '#d64b22'
      ctx.fillRect(0, 0, 750, 232)
      ctx.textAlign = 'center'
      ctx.fillStyle = '#ffffff'
      ctx.font = 'bold 54px sans-serif'
      ctx.fillText('龄花里 · 邀您来参赛', 375, 106)
      ctx.font = '30px sans-serif'
      ctx.fillText('银龄花开，相聚龄花里', 375, 172)
      ctx.fillStyle = '#36271f'
      ctx.font = 'bold 40px sans-serif'
      ctx.fillText(activeRole.name, 375, 322, 680)
      ctx.font = '28px sans-serif'
      ctx.fillText((tab === 'manager' ? '社区主理人' : '渠道服务中心') + ' · ' + activeRole.invite_code, 375, 380, 680)
      ctx.drawImage(qr, 155, 430, 440, 440)
      ctx.fillStyle = '#ae3e1e'
      ctx.font = 'bold 34px sans-serif'
      ctx.fillText('微信长按识别小程序码', 375, 940)
      ctx.font = '24px sans-serif'
      ctx.fillText(config.QR_ENV === 'trial' ? '体验版 · 仅限体验成员' : '扫码进入龄花里首页', 375, 998)
      const file = await new Promise((resolve, reject) =>
        wx.canvasToTempFilePath({ canvas, fileType: 'png', success: resolve, fail: reject }, this))
      await new Promise((resolve, reject) =>
        wx.saveImageToPhotosAlbum({ filePath: file.tempFilePath, success: resolve, fail: reject }))
      ui.toast('推广海报已保存')
    } catch (err) {
      ui.toast('保存未完成，请检查网络及相册权限')
    } finally { this.setData({ saving: false }) }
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
      // 有效归属或待首单来源冲突时保留已有记录
      const res = await api.post('/opc/bind', { invite_code: this.data.bindCode })
      ui.toast((res && res.message) || '已登记服务码')
      this.setData({ bindCode: '' })
    } catch (err) {
      if (!err.cancelled) ui.errorToast(err)
    } finally {
      this.setData({ binding: false })
    }
  }
})
