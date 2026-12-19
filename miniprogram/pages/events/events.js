const api = require('../../utils/request')
const auth = require('../../utils/auth')
const ui = require('../../utils/ui')
const share = require('../../utils/share')
const format = require('../../utils/format')
const workCover = require('../../utils/work-cover')
const access = require('../../utils/accessibility')

Page({
  data: { seasons: [], regularEvents: [], current: null, participants: '0', ranks: [], works: [], visibleWorks: [],
    expanded: false, rankError: '', workError: '', error: '', saving: false },
  onShow() {
    this.setData({ largeRankText: access.read().large_text })
    require('../../utils/content').showBrand(this)
    ui.syncTab(this)
    this.load()
    clearInterval(this.refreshTimer)
    this.refreshTimer = setInterval(() => this.load(), 60000)
  },
  onHide() { clearInterval(this.refreshTimer) },
  onUnload() { clearInterval(this.refreshTimer) },
  load() {
    const token = auth.getToken()
    const ticket = this.calendarTicket = {}
    const active = () => this.calendarTicket === ticket && auth.getToken() === token
    return api.get('/seasons').then(({ seasons, current, regular_events }) => {
      if (!active()) return
      const periods = seasons.map(s => ({ ...s, eventNames: s.entries.map(e => e.title).join(' / ') }))
      const themeCount = seasons.reduce((count, s) => count + s.entries.length, 0)
      const months = seasons.length ? Number(seasons[0].start.slice(5, 7)) + '月—' + Number(seasons[seasons.length - 1].end.slice(5, 7)) + '月 · ' : ''
      const regularEvents = (regular_events || []).map(e => ({
        ...e,
        cardCover: (e.cover_url || '').endsWith('/wellness.webp') ? require('../../utils/assets').asset('theme-scene-30.webp') : e.cover_url,
        badge: e.category || ({'常规赛事 · 民俗风采赛':'民俗风采','常规赛事 · 日常锻炼坚持赛':'健康养生'})[e.track] || (e.track || '').split('·').pop().trim() || '常规赛'
      }))
      this.setData({ seasons: periods, regularEvents, scheduleSummary: months + seasons.length + '期' + themeCount + '场' + (regularEvents.length ? '＋常规赛事' : ''), error: '' })
      return this.showPeriod(seasons.find(s => s.id === this.chosenPeriod) || current)
    }).catch(e => { if (active()) this.setData({ error: e.message }) })
  },
  showPeriod(current) {
    const ticket = this.requestVersion = (this.requestVersion || 0) + 1
    const update = data => { if (ticket === this.requestVersion) this.setData(data) }
    if (!current || current.id !== this.data.current?.id) update({ranks:[], works:[], visibleWorks:[], expanded:false, rankError:'', workError:''})
    update({current, participants: format.number(current?.participants || 0)})
    if (!current) return
    return Promise.all([
      api.get('/rankings', { season_id: current.id, limit: 3 })
        .then(rows => {
          const ranks = rows.map(row => {
            const meta = [row.event_title, row.city].filter(Boolean).join(' · ')
            return { ...row, meta, likes: format.number(row.like_count) }
          })
          update({ ranks, rankError: '' })
        })
        .catch(e => update({ ranks: [], rankError: e.message })),
      api.get('/works/feed', { season_id: current.id, order: 'popular', limit: 40 })
        .then(rows => {
          const works = rows.map(work => ({ ...work, cover: workCover(work, work.cover), likes: format.number(work.likes), shares: format.number(work.shares) }))
          update({ works, visibleWorks: this.data.expanded ? works : works.slice(0, 4), workError: '' })
        })
        .catch(e => update({ works: [], visibleWorks: [], workError: e.message }))
    ])
  },
  toggleWorks() {
    const expanded = !this.data.expanded
    this.setData({ expanded, visibleWorks: expanded ? this.data.works : this.data.works.slice(0, 4) })
  },
  reserve(e) {
    const season = this.data.seasons.find(s => s.id === Number(e.currentTarget.dataset.id))
    if (!season || this.data.saving) return
    if (season.saved) {
      wx.showActionSheet({ itemList: ['添加到手机日历', '取消赛期预约'], success: res => {
        if (res.tapIndex === 0) this.addReminder(season)
        else this.saveReservation(season, false)
      } })
    } else this.saveReservation(season, true)
  },
  saveReservation(season, enabled) {
    if (this.data.saving) return
    this.setData({ saving: true })
    return api.request('/seasons/' + season.id + '/reservation', { method: enabled ? 'PUT' : 'DELETE', auth: true })
      .then(() => {
        // Reads started before the write completed can still contain the old booking.
        this.calendarTicket = null
        const update = s => s && s.id === season.id ? { ...s, saved: enabled } : s
        this.setData({ seasons: this.data.seasons.map(update), current: update(this.data.current), error: '' })
        if (enabled) {
          wx.showModal({ title: '预约成功', content: '需要在开赛时提醒你吗？',
            confirmText: '添加日历', cancelText: '暂不提醒',
            success: res => { if (res.confirm) this.addReminder(season) } })
        } else ui.toast('已取消预约')
      }).catch(e => { if (!e.cancelled) ui.errorToast(e) })
      .finally(() => this.setData({ saving: false }))
  },
  reminders() {
    const upcoming = this.data.seasons.filter(s => s.status === '即将开始')
    if (!upcoming.length) return ui.toast('暂无待开赛的赛期')
    const pick = start => {
      const hasMore = upcoming.length - start > 6
      const batch = upcoming.slice(start, start + (hasMore ? 5 : 6))
      const itemList = batch.map(s => s.title + ' · ' + s.dates)
      if (hasMore) itemList.push('更多赛期 ›')
      wx.showActionSheet({ itemList, success: ({tapIndex}) => {
        if (tapIndex === batch.length) pick(start + batch.length)
        else this.addReminder(batch[tapIndex])
      } })
    }
    pick(0)
  },
  addReminder(season) {
    if (!wx.addPhoneCalendar) return ui.toast('请在支持日历的手机微信中设置提醒')
    const day = Date.parse(season.start + 'T00:00:00+08:00') / 1000
    wx.addPhoneCalendar({ title: '龄花里 · ' + season.title + '开赛', startTime: day, endTime: day + 3600,
      alarm: true, alarmOffset: 0, success: () => ui.toast('已添加开赛日历提醒'),
      fail: e => { if (!/cancel/.test(e.errMsg || '')) ui.toast('日历提醒未添加，请检查日历权限') } })
  },
  openCatalog() {
    const period = this.data.current
    if (period) wx.navigateTo({url:'/pages/catalog/catalog?season_id='+period.id})
  },
  openPeriod(e) {
    this.chosenPeriod = Number(e.currentTarget.dataset.id)
    this.showPeriod(this.data.seasons.find(s => s.id === this.chosenPeriod))
    wx.pageScrollTo({scrollTop:0,duration:220})
  },
  onPullDownRefresh() { this.load().finally(() => wx.stopPullDownRefresh()) },
  onShareAppMessage() { return share.card({ title: '龄花里赛事中心', path: '/pages/events/events' }) }
})
