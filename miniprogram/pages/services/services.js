const api = require('../../utils/request')
const ui = require('../../utils/ui')
const { decorate, openRoom, addCalendar } = require('../../utils/services')

Page({
  data: { kitchen: [], recipes: [], trips: [], feature: null, streams: [], upcoming: [], loading: true, error: '', booking: false },
  onShow() { require('../../utils/content').showBrand(this); ui.syncTab(this, 3); this.load() },
  onPullDownRefresh() { this.load().finally(() => wx.stopPullDownRefresh()) },
  async load() {
    const seq = this.seq = (this.seq || 0) + 1
    try {
      const rows = (await api.get('/services')).map(decorate)
      if (seq !== this.seq) return
      this.items = rows
      const streams = rows.filter(x => x.kind === 'live' && x.state === 'live')
      this.setData({ kitchen: rows.filter(x => x.kind === 'kit' || x.kind === 'course').slice(0,2),
        recipes: rows.filter(x => x.kind === 'recipe').slice(0,2), trips: rows.filter(x => x.kind === 'trip').slice(0,2),
        feature: streams[0] || null, streams: streams.slice(1,3), upcoming: rows.filter(x => x.kind === 'live' && x.state === 'upcoming').slice(0,1),
        loading: false, error: '' }, () => {
        const topic = getApp().globalData.homeLiveTopic
        if (!topic) return
        delete getApp().globalData.homeLiveTopic
        const room = streams.slice(0,3).find(x => x.topic === topic)
        this.scroll(room ? '#room-' + room.id : '#live')
      })
    } catch (e) { if (seq === this.seq) this.setData({ error: e.message, loading: false }) }
  },
  scroll(selector) { wx.nextTick(() => wx.pageScrollTo({ selector, duration: 220 })) },
  jump(e) { this.scroll('#' + e.currentTarget.dataset.section) },
  foodEvent() { wx.switchTab({url:'/pages/events/events'}) },
  all(e) { wx.navigateTo({ url: '/pages/service-info/index?section=' + e.currentTarget.dataset.section }) },
  open(e) {
    const id = Number(e.currentTarget.dataset.id)
    const item = (this.items || []).find(x => x.id === id)
    if (!item || !openRoom(item)) wx.navigateTo({ url: '/pages/service-info/index?id=' + id })
  },
  async reserve(e) {
    const id = Number(e.currentTarget.dataset.id)
    const item = this.data.upcoming.find(x => x.id === id)
    if (!item || this.data.booking) return
    if (item.party_size) return this.open(e)
    this.setData({ booking: true })
    try {
      await api.request('/services/' + id + '/booking', { method: 'PUT', auth: true, data: { party_size: 1 } })
      this.load()
      if (await ui.confirm('已预约开播提醒', '添加到手机日历，在开播时提醒你。', '添加日历')) addCalendar(item)
    } catch (e) { if (!e.cancelled) ui.errorToast(e) }
    finally { this.setData({ booking: false }) }
  }
})
