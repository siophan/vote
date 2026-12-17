const { campaignPage, selection, open } = require('./common')
const ui = require('../../utils/ui')
const api = require('../../utils/request')
const auth = require('../../utils/auth')

campaignPage('报名投稿', {
  data: { link: '', mine: [], statusText: { pending: '待审核', approved: '已通过', rejected: '已驳回' } },
  loaded() {
    this.setData({ mine: [], more: false, eventIndex: Math.max(0, this.data.period.events.findIndex(e => e.key === this.data.event?.key)) })
    if (auth.isLoggedIn()) return this.loadMine()
  },
  async loadMine() {
    const seq = this.seq
    try {
      const { mine } = this.data
      const res = await api.get('/yangge/mine', { offset: mine.length }, { retry: false })
      if (seq === this.seq) this.setData({ mine: mine.concat(res.items), more: res.more })
    } catch (err) { if (err.statusCode !== 401) ui.errorToast(err) }
  },
  choosePeriod() {
    const { periods, schedule } = this.data
    wx.showActionSheet({
      itemList: periods.map(p => '第' + p.id + '期 · ' + p.name + ' · ' + p.status),
      success: res => {
        this.query = { period: periods[res.tapIndex].id }
        this.setData({ ...selection(schedule, this.query), eventIndex: 0 })
      }
    })
  },
  chooseEvent(e) {
    const event = this.data.period.events[e.detail.value]
    this.query.event = event.key
    this.setData({ event, eventIndex: Number(e.detail.value) })
  },
  help() { wx.navigateTo({ url: '/pages/support/support' }) },
  input(e) { this.setData({ link: e.detail.value }) },
  paste() {
    wx.getClipboardData({
      success: res => {
        const link = ui.channelsLink(res.data)
        if (!ui.isChannelsUrl(link)) return ui.toast('请先复制视频号作品链接')
        this.setData({ link })
      },
      fail: () => ui.toast('请长按输入框手动粘贴')
    })
  },
  async submit() {
    const { period, event, link, submitting } = this.data
    if (submitting) return
    if (!event || period.state !== 'live') return open('seasons')
    if (!ui.isChannelsUrl(ui.channelsLink(link))) return ui.toast('请粘贴有效的视频号作品链接')
    this.setData({ submitting: true })
    try {
      await api.post('/yangge/works', { period: period.id, event: event.key, video_url: link.trim() })
      this.setData({ link: '' })
      await this.refresh()
      ui.notice('已提交报名', '第' + period.id + '期 · ' + event.title + '\n可在本页「我的报名」查看审核结果。')
    } catch (err) { ui.errorToast(err) }
    finally { this.setData({ submitting: false }) }
  }
})
