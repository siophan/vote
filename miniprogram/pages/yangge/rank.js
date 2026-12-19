const { campaignPage, player } = require('./common')
const api = require('../../utils/request')
const ui = require('../../utils/ui')
const nextRanking = require('../../utils/ranking')

campaignPage('人气排行榜', {
  ...player,
  data: { tabs: ['60天总榜', '第1期', '第2期', '第3期', '第4期'], rows: [], active: 0 },
  loaded() {
    const period = Number(this.query.period)
    return this.filter(period >= 1 && period <= 4 ? period : 0)
  },
  choose(e) { this.filter(Number(e.currentTarget.dataset.index)).catch(ui.errorToast) },
  onReachBottom() {
    if (this.data.more && !this.data.loading) this.filter(this.data.active, true).catch(ui.errorToast)
  },
  async filter(active, append = false) {
    const ticket = this.ticket = (this.ticket || 0) + 1
    this.query.period = active
    const prev = append ? this.data.rows : []
    this.setData({ active, loading: true, rows: prev })
    try {
      const read = (offset, limit) => api.get('/yangge/works', active ? { offset, limit, period: active } : { offset, limit })
      const result = await nextRanking(prev, 30, read, () => ticket === this.ticket)
      if (!result || ticket !== this.ticket) return
      const rows = result.rows
      this.setData({ rows, podium: rows.slice(0, 3), more: result.more })
    } finally {
      if (ticket === this.ticket) this.setData({ loading: false })
    }
  }
})
