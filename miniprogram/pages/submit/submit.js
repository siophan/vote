const api = require('../../utils/request')
const ui = require('../../utils/ui')
const share = require('../../utils/share')

Page({
  data: { events: [], selected: null, groups: [], entryGroup: '', title: '', videoUrl: '',
    submitting: false, linkError: '', loadError: '', submitted: null },
  onLoad(query) {
    this.periodId = Number(query.season_id) || null
    this.zoneName = query.zone ? decodeURIComponent(query.zone) : ''
    this.preselectId = Number(query.event_id) || null
    this.setData({ eventLocked: !!this.preselectId })
    this.loadEvents()
  },
  async loadEvents() {
    this.setData({ loadError: '' })
    try {
      const [calendar, zoneList] = await Promise.all([api.get('/seasons'), api.get('/zones').catch(() => ({ zones: [] }))])
      // 常设专区（如大秧歌）和赛期并列可选，专区全年开放
      const zones = zoneList.zones.map(z => ({ id: 'zone:' + z.name, zone: z.name, title: z.name + '专区', entries: z.entries }))
      const seasons = calendar.seasons.concat(zones)
      const period = this.preselectId ? seasons.find(s => s.entries.some(e => e.id === this.preselectId))
        : this.zoneName ? zones.find(z => z.zone === this.zoneName)
        : seasons.find(s => s.id === this.periodId) || calendar.current
      this.setData({seasons})
      if (period) await this.choosePeriod(period)
      else this.setData({events:[],selected:null,loadError:this.preselectId?'该参赛项目已下线':'暂无可选赛期'})
    } catch (err) { this.setData({ loadError: err.message }) }
  },
  async choosePeriod(period) {
    const events = period.entries
    this.periodId = period.id
    this.setData({period,events,selected:null,groups:[],entryGroup:'',season:null,submitted:null,loadError:''})
    if (events.length) await this.selectEvent(events.find(e=>e.id===this.preselectId) || events[0])
  },
  onPeriod(e) {
    this.choosePeriod(this.data.seasons[Number(e.detail.value)]).catch(err=>this.setData({loadError:err.message}))
  },
  async selectEvent(selected) {
    this.setData({ selected, groups: [], entryGroup: '', submitted: null })
    const programme = await api.get('/season-events/' + selected.id)
    if (this.data.selected?.id !== selected.id) return
    this.setData({ groups: programme.groups, entryGroup: programme.groups[0], honor: programme.honor, season: programme.season })
  },
  onPick(e) {
    this.selectEvent(this.data.events[Number(e.detail.value)]).catch(err => this.setData({ loadError: err.message }))
  },
  onGroup(e) { this.setData({ entryGroup: this.data.groups[Number(e.detail.value)] }) },
  onTitle(e) { this.setData({ title: e.detail.value }) },
  onUrl(e) { this.setData({ videoUrl: e.detail.value.trim(), linkError: '' }) },
  paste() {
    wx.getClipboardData({ success: res => {
      const text = String(res.data || '').trim()
      const link = text.match(/https?:\/\/[^\s，。]+/)
      const videoUrl = link ? link[0] : text
      this.setData({ videoUrl, linkError: ui.isChannelsUrl(videoUrl) ? '' : '请粘贴视频号作品链接' })
    } })
  },
  async submit() {
    const { selected, entryGroup, title, videoUrl, submitting, season } = this.data
    if (submitting) return
    if (!selected || !entryGroup) return ui.toast('请选择赛事与组别')
    if (selected.registration_ends_at && Date.parse(selected.registration_ends_at) <= Date.now()) return ui.toast('报名已经截止')
    if (season && season.status !== '进行中') return ui.toast('当前赛期' + season.status)
    if (!ui.isChannelsUrl(videoUrl)) return this.setData({ linkError: '请粘贴有效的视频号作品链接' })
    if (!title.trim()) return ui.toast('请给作品起个名字')
    this.setData({ submitting: true })
    try {
      const submitted = await api.post('/submissions', { event_id: selected.id, entry_group: entryGroup,
        title: title.trim(), video_url: videoUrl })
      this.setData({ submitted, title: '', videoUrl: '', linkError: '' })
    } catch (err) {
      if (err.statusCode === 400 && /视频/.test(err.message)) this.setData({ linkError: err.message })
      else if (!err.cancelled) ui.errorToast(err)
    } finally { this.setData({ submitting: false }) }
  },
  onShareAppMessage() {
    const { submitted, selected } = this.data
    if (!selected) return { title: '龄花里赛事中心', path: '/pages/events/events' }
    const path = '/pages/event-detail/event-detail?id=' + selected.id + (submitted ? '&work=' + submitted.id : '')
    return { title: '我来参加「' + selected.title + '」啦，邀请家人一起来看', path: share.withFrom(path), imageUrl: selected.cover_url }
  }
})
