const { campaignPage, open } = require('./common')

campaignPage('赛事目录', {
  loaded() { this.select(this.data.period) },
  select(period) {
    this.query.period = period.id
    const next = this.data.periods[period.id]
    const short = date => date.replace('.0', '.')
    this.setData({ period, end: short(period.end), nextStart: next ? short(next.start) : '' })
  },
  seasons() { open('seasons') },
  choose() {
    const periods = this.data.periods
    wx.showActionSheet({
      itemList: periods.map(p => '第' + p.id + '期 · ' + p.name + ' · ' + p.status),
      success: res => this.select(periods[res.tapIndex])
    })
  },
  signup() { open('signup', this.data.period.id) },
  detail(e) { open('detail', this.data.period.id, e.currentTarget.dataset.key) }
})
