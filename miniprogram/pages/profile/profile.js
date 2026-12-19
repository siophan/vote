const api = require('../../utils/request')
const auth = require('../../utils/auth')
const icons = require('../../utils/icons')
const ui = require('../../utils/ui')

Page({
  data: {
    ready: false,
    loading: false,
    avatarUrl: '',
    nickname: '',
    region: [],
    community: '',
    saving: false,
    uploading: false,
    icons: { user: icons.user.olive, chevron: icons.chevron.muted }
  },

  onLoad() {
    return this.loadProfile()
  },

  onShow() {
    if (this.formToken && this.formToken !== auth.getToken()) this.resetForm()
  },

  resetForm() {
    this.formToken = null
    this.setData({ ready: false, loading: false, saving: false, uploading: false,
      avatarUrl: '', nickname: '', region: [], community: '' })
  },

  async loadProfile() {
    if (this.data.loading) return
    this.resetForm()
    this.setData({ loading: true })
    try {
      await auth.ensureLogin()
      const token = auth.getToken()
      if (!token) return
      const user = await api.get('/me', null, { retry: false })
      if (token !== auth.getToken()) return
      this.formToken = token
      this.setData({
        ready: true, avatarUrl: user.avatar_url || '', nickname: user.nickname || '',
        region: user.city ? ['', user.city, user.district || ''] : [],
        community: user.community || ''
      })
    } catch (err) {
      ui.errorToast(err)
    } finally {
      this.setData({ loading: false })
    }
  },

  currentForm(token) {
    if (!token || token !== this.formToken) return false
    if (token === auth.getToken()) return true
    this.resetForm()
    return false
  },

  onChooseAvatar(e) {
    const token = this.formToken
    if (!this.currentForm(token) || this.data.saving) return
    const tempPath = e.detail.avatarUrl
    if (!tempPath) return
    if (this.data.uploading) return ui.toast('头像还在上传，请稍等')
    // 先显示本地图；上传失败就换回原来的头像。本地临时路径在有的机型上也是 http:// 开头，
    // 所以保存时只提交上传接口返回的地址
    const previous = this.data.avatarUrl
    this.setData({ uploading: true, avatarUrl: tempPath })
    return api
      .upload('/me/avatar', tempPath)
      .then((res) => {
        if (!this.currentForm(token)) return
        if (!res.avatar_url) throw new Error('头像上传失败，请重试')
        this.setData({ avatarUrl: res.avatar_url, uploading: false })
      })
      .catch((err) => {
        if (!this.currentForm(token)) return
        this.setData({ uploading: false, avatarUrl: previous })
        ui.errorToast(err)
      })
  },

  onNickname(e) {
    this.setData({ nickname: e.detail.value })
  },

  onRegion(e) {
    this.setData({ region: e.detail.value })
  },

  onCommunity(e) {
    this.setData({ community: e.detail.value })
  },

  save() {
    const token = this.formToken
    if (!this.currentForm(token)) return
    const { nickname, region, community, uploading, saving } = this.data
    if (saving) return
    if (uploading) return ui.toast('头像还在上传，请稍等')
    const name = nickname.trim()
    if (!name) return ui.toast('请填写昵称')
    const body = { nickname: name, community: community.trim() }
    if (region.length) {
      body.city = region[1] || ''
      body.district = region[2] || ''
    }
    // 头像在上传接口里已经保存，这里不再提交（后端只接受清空或原样回传）
    this.setData({ saving: true })
    return api
      .patch('/me', body)
      .then(() => {
        if (!this.currentForm(token)) return
        this.setData({ saving: false })
        ui.toast('资料已保存')
        setTimeout(() => { if (this.currentForm(token)) wx.navigateBack() }, 600)
      })
      .catch((err) => {
        if (!this.currentForm(token)) return
        this.setData({ saving: false })
        ui.errorToast(err)
      })
  }
})
