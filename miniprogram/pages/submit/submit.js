const api = require('../../utils/request')
const ui = require('../../utils/ui')
const share = require('../../utils/share')
const defaultBackdrop = require('../../utils/assets').asset('competition-entry-room.webp')

Page({
  data: {
    guide: {},
    statusHeight: 20,
    navHeight: 50,
    seasons: [],
    period: null,
    events: [],
    selected: null,
    groups: [],
    groupIndex: 0,
    entryBackdrop: defaultBackdrop,
    entryGroup: '',
    submitMode: 'link',
    finderNickname: '',
    title: '',
    videoUrl: '',
    coverPath: '',
    coverError: '',
    pickingCover: false,
    submitting: false,
    linkError: '',
    loadError: '',
    submitted: null
  },

  onLoad(query) {
    require('../../utils/content').content('guide').then(guide => {
      const parts = guide.shoot_detail.split('{主题}')
      this.setData({ guide, shootStart: parts[0], shootEnd: parts.slice(1).join(''), hasTheme: parts.length > 1 })
    }).catch(() => {})
    this.updateNavigation()
    this.periodId = Number(query.season_id) || null
    this.preselectId = Number(query.event_id) || null
    this.setData({ eventLocked: !!this.preselectId })
    this.loadEvents()
  },

  onResize() {
    this.updateNavigation()
  },

  updateNavigation() {
    const win = wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync()
    const statusHeight = win.statusBarHeight || 0
    const capsule = wx.getMenuButtonBoundingClientRect()
    const navHeight = capsule && capsule.height && capsule.top >= statusHeight
      ? (capsule.top - statusHeight) * 2 + capsule.height
      : 50
    this.setData({ statusHeight, navHeight })
  },

  goBack() {
    if (getCurrentPages().length > 1) return wx.navigateBack()
    wx.switchTab({ url: '/pages/events/events' })
  },

  async loadEvents() {
    this.setData({ loadError: '' })
    try {
      const calendar = await api.get('/seasons')
      const seasons = [...(calendar.seasons || [])]
      const regularEvents = calendar.regular_events || []
      if (regularEvents.length) {
        seasons.push({ id: -1, title: '常规赛事（每半月一期 · 长期开放）', status: '进行中', entries: regularEvents })
      }
      const has = (s) => s.entries.some((e) => e.id === this.preselectId)
      if (this.preselectId && !seasons.some(has)) {
        // A zone event (大秧歌, open all year) is in no season: reached from a work or a share,
        // it takes entries too, so offer its zone as the period.
        const { zones = [] } = await api.get('/zones').catch(() => ({}))
        zones.forEach((z, i) => {
          if (z.entries && z.entries.some((e) => e.id === this.preselectId)) {
            seasons.push({ id: -2 - i, title: z.name + '专区（全年开放）', status: '进行中', entries: z.entries })
          }
        })
      }
      const period = this.preselectId
        ? seasons.find(has)
        : seasons.find((s) => s.id === this.periodId) || calendar.current || seasons[0]
      this.setData({ seasons })
      if (period) await this.choosePeriod(period)
      else this.setData({ events: [], selected: null, loadError: this.preselectId ? '该参赛项目已下线' : '暂无可选赛期' })
    } catch (err) {
      this.setData({ loadError: err.message })
    }
  },

  async choosePeriod(period) {
    if (this.data.submitting) return
    const events = period.entries || []
    this.periodId = period.id
    this.setData({ period, events, selected: null, groups: [], entryGroup: '', season: null, submitted: null, loadError: '' })
    if (events.length) await this.selectEvent(events.find((e) => e.id === this.preselectId) || events[0])
  },

  onPeriod(e) {
    if (this.data.submitting) return
    this.choosePeriod(this.data.seasons[Number(e.detail.value)]).catch((err) => this.setData({ loadError: err.message }))
  },

  async selectEvent(selected) {
    if (this.data.submitting) return
    this.setData({
      selected, groups: [], entryGroup: '', submitted: null, honor: '',
      entryTitle: selected.title, entryBackdrop: defaultBackdrop
    })
    const programme = await api.get('/season-events/' + selected.id)
    if (this.data.selected?.id !== selected.id) return
    this.setData({
      groups: programme.groups, groupIndex: 0,
      entryGroup: programme.groups[0],
      honor: programme.honor,
      entryBackdrop: programme.entry_background_url || defaultBackdrop,
      entryTitle: programme.honor && selected.title === '冬日全家福' ? '冬日暖阳全家福' : selected.title,
      season: programme.season
    })
  },

  onBackdropError(e) {
    if (this.data.entryBackdrop !== defaultBackdrop && e.currentTarget.dataset.src === this.data.entryBackdrop) {
      this.setData({ entryBackdrop: defaultBackdrop })
    }
  },

  onPick(e) {
    if (this.data.submitting) return
    this.selectEvent(this.data.events[Number(e.detail.value)]).catch((err) => this.setData({ loadError: err.message }))
  },

  switchMode(e) {
    if (this.data.submitting) return
    this.pasteTicket = null
    this.setData({ submitMode: e.currentTarget.dataset.mode, linkError: '' })
  },

  copyTopic(e) {
    const data = e.currentTarget.dataset.text
    if (!data) return
    wx.setClipboardData({ data, success: () => ui.toast('已复制话题 ' + data) })
  },

  onGroup(e) { if (!this.data.submitting) this.setData({ groupIndex: Number(e.detail.value), entryGroup: this.data.groups[Number(e.detail.value)] }) },
  onTitle(e) { if (!this.data.submitting) this.setData({ title: e.detail.value }) },
  onFinderNickname(e) { if (!this.data.submitting) this.setData({ finderNickname: e.detail.value }) },
  onUrl(e) { if (!this.data.submitting) this.setData({ videoUrl: e.detail.value.trim(), linkError: '' }) },

  chooseCover(e) {
    if (this.data.submitting || this.data.pickingCover) return
    const video = e.currentTarget.dataset.kind === 'video'
    if (!wx.chooseMedia) return ui.toast('请升级微信后再选择封面')
    this.setData({ pickingCover: true, coverError: '' })
    wx.chooseMedia({
      count: 1,
      mediaType: [video ? 'video' : 'image'],
      sourceType: ['album'],
      sizeType: [video ? 'original' : 'compressed'],
      success: ({ tempFiles }) => {
        const file = tempFiles && tempFiles[0]
        // Never pass the original video to uploadFile.
        const path = file && (video ? file.thumbTempFilePath : file.tempFilePath)
        if (!path) return this.setData({ coverError: '没有取到封面，请从相册选择一张照片' })
        if (!video && file.size > 8 * 1024 * 1024) {
          return this.setData({ coverError: '图片超过 8 MB，请换一张' })
        }
        this.setData({ coverPath: path })
      },
      fail: err => {
        if (!/cancel/i.test(err.errMsg || '')) this.setData({ coverError: '无法选择封面，请检查相册权限，或不选封面直接投稿' })
      },
      complete: () => this.setData({ pickingCover: false })
    })
  },

  clearCover() {
    if (!this.data.submitting && !this.data.pickingCover) this.setData({ coverPath: '', coverError: '' })
  },

  previewCover() {
    if (this.data.coverPath) wx.previewImage({ urls: [this.data.coverPath] })
  },

  paste() {
    if (this.data.submitting || this.data.submitMode !== 'link') return
    const ticket = {}
    this.pasteTicket = ticket
    wx.getClipboardData({
      success: (res) => {
        if (this.pasteTicket !== ticket) return
        const text = String(res.data || '').trim()
        if (!text) return this.setData({ linkError: '剪贴板是空的，请先在视频号里点「复制链接」' })
        const videoUrl = ui.channelsLink(text)
        this.setData({ videoUrl, linkError: ui.isChannelsUrl(videoUrl) ? '' : '剪贴板里不是视频号作品链接，请在视频号里点「复制链接」后再粘贴' })
      },
      // Fails when the privacy guide does not declare the clipboard (errno 112) or
      // the user declined: say so instead of doing nothing.
      fail: () => this.pasteTicket === ticket && this.setData({ linkError: '无法读取剪贴板，请长按上面的输入框，选「粘贴」' })
    })
  },

  async submit() {
    const { selected, entryGroup, title, videoUrl, submitMode, finderNickname, submitting, season } = this.data
    if (submitting || this.data.pickingCover || this.data.submitted) return
    if (!selected || !entryGroup) return ui.toast('请选择赛事与组别')
    if (selected.registration_ends_at && Date.parse(selected.registration_ends_at) <= Date.now()) return ui.toast('报名已经截止')
    if (season && season.status !== '进行中') return ui.toast('当前赛期' + season.status)
    // A pasted share caption is fine: only the link in it is sent.
    const link = submitMode === 'link' && videoUrl ? ui.channelsLink(videoUrl) : ''
    if (submitMode === 'link') {
      if (!ui.isChannelsUrl(link)) return this.setData({ linkError: '请粘贴有效的视频号作品链接' })
    } else {
      if (!finderNickname.trim()) return ui.toast('请填写您的视频号昵称')
    }
    if (!title.trim()) return ui.toast('请给作品起个名字')

    const { coverPath } = this.data
    this.pasteTicket = null
    this.setData({ submitting: true, coverError: '' })
    try {
      const payload = {
        event_id: selected.id,
        entry_group: entryGroup,
        title: title.trim(),
        submit_mode: submitMode,
        video_url: link || null,
        finder_nickname: submitMode === 'platform_find' ? finderNickname.trim() : null
      }
      const submitted = coverPath
        ? await api.upload('/submissions/with-cover', coverPath, 'file', { data: JSON.stringify(payload) })
        : await api.post('/submissions', payload)
      if (!submitted || !submitted.id) throw new Error('未收到投稿结果，请先查看我的作品')
      this.setData({ submitted, title: '', videoUrl: '', finderNickname: '', linkError: '', coverPath: '' })
    } catch (err) {
      if (coverPath && (err.statusCode === 413 || /图片|封面|上传失败/.test(err.message))) {
        const coverError = err.statusCode === 413 ? '图片过大，请换一张或移除封面' : err.message
        this.setData({ coverError })
        ui.toast(coverError)
      } else if (submitMode === 'link' && err.statusCode === 400 && /视频/.test(err.message)) this.setData({ linkError: err.message })
      else if (!err.cancelled) ui.errorToast(err)
    } finally {
      this.setData({ submitting: false })
    }
  },

  // After a successful entry the form is replaced by the share button; this brings it back.
  another() { this.setData({ submitted: null }) },

  onShareAppMessage() {
    const { submitted, selected } = this.data
    if (!selected) return { title: '龄花里赛事中心', path: '/pages/events/events' }
    const eventId = (submitted && submitted.event_id) || selected.id
    const path = '/pages/event-detail/event-detail?id=' + eventId + (submitted ? '&work=' + submitted.id : '')
    const title = selected.share_template
      ? share.shareTitle(selected.share_template, { work: submitted && submitted.title, event: selected.title })
      : '我来参加「' + selected.title + '」啦，欢迎亲友一起来看看'
    const cover = submitted && submitted.status === 'approved' && submitted.cover_url
    return share.card({ title, path, imageUrl: cover || selected.cover_url })
  }
})
