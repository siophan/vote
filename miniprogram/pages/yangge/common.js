function header(title) {
  const { statusBarHeight = 0 } = wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync()
  const rect = wx.getMenuButtonBoundingClientRect()
  const height = rect && rect.height ? Math.max(44, 2 * (rect.top - statusBarHeight) + rect.height) : 44
  return { title, statusBarHeight, height }
}

function back() {
  if (getCurrentPages().length > 1) wx.navigateBack()
  else wx.switchTab({ url: '/pages/home/home' })
}

function open(page, period, event) {
  const path = 'pages/yangge/' + page
  const stack = getCurrentPages()
  const current = stack[stack.length - 1]
  const prev = stack[stack.length - 2]
  if (prev && prev.route === path && (!period || prev.data.period?.id === period) && !event) {
    return wx.navigateBack()
  }
  const url = '/' + path + (period ? '?period=' + period : '') + (event ? '&event=' + event : '')
  if (stack.length >= 9 || (current && current.route === path)) return wx.redirectTo({ url })
  wx.navigateTo({ url })
}

const api = require('../../utils/request')
const ui = require('../../utils/ui')
const largeText = require('../../utils/large-text')

function shortDate(iso) {
  return Number(iso.slice(5, 7)) + '.' + iso.slice(8)
}

function selection(schedule, query) {
  const period = schedule.periods.find(p => p.id === Number(query.period)) || schedule.periods[schedule.current - 1]
  const event = period.events.find(e => e.key === query.event) || period.events[0]
  return { period, event: event || null }
}

async function refresh() {
  const seq = this.seq = (this.seq || 0) + 1
  try {
    const data = await api.get('/yangge')
    if (this.seq !== seq) return
    const periods = data.periods.map(p => ({
      ...p, start: shortDate(p.start), end: shortDate(p.end), startISO: p.start,
      events: p.events.map(e => {
        const image = e.image || './assets/' + (['health', 'final'].includes(e.key) ? 'health' : 'dance') + '.jpg'
        return { ...e, image, cover: e.cover || (e.key === 'dance' && !e.image ? './assets/cover.jpg' : image) }
      })
    }))
    const schedule = { ...data, periods }
    const selected = selection(schedule, this.query)
    if (this.query.event && this.query.event !== selected.event?.key) throw Error('该赛事已下架')
    this.setData({ schedule, periods, ...selected, ready: true, error: '', player: null })
    await this.loaded?.(seq)
  } catch (err) {
    if (seq === this.seq) this.setData({ error: err.message || '加载失败', ready: false })
  }
}

function campaignPage(title, { data, ...methods }) {
  Page({
    data: { nav: header(title), ready: false, ...data },
    back, refresh,
    onLoad(query) { this.query = query || {} },
    onShow() { largeText.mixin.onShow.call(this); this.refresh() },
    onUnload() { this.seq++ },
    ...methods
  })
}

const player = {
  preview(e) {
    const work = (this.data.works || this.data.rows)[e.currentTarget.dataset.index]
    const period = this.data.periods[work.period - 1]
    this.setData({ player: work, videoFailed: false, canVote: period.state === 'live' })
  },
  closeVideo() { this.setData({ player: null }) },
  videoError() { this.setData({ videoFailed: true }) },
  copyVideo() { wx.setClipboardData({ data: this.data.player.video_url }) },
  async vote() {
    const w = this.data.player
    if (!w || w.liked || this.voting || !this.data.canVote) return
    this.voting = true
    try {
      const result = await api.post('/yangge/works/' + w.id + '/vote', {})
      ui.toast(result.added ? '点赞成功' : '你已经点过赞了')
      await this.refresh()
    } catch (err) { ui.errorToast(err) }
    finally { this.voting = false }
  }
}

module.exports = { open, campaignPage, selection, player }
