const { campaignPage, open, player } = require('./common')
const ui = require('../../utils/ui')
const api = require('../../utils/request')

campaignPage('赛事详情', {
  ...player,
  async loaded(seq) {
    const { period, event } = this.data
    if (!event) throw Error('本期暂无已上架的赛事')
    const { items } = await api.get('/yangge/works', { period: period.id, event: event.key, limit: 2 })
    if (seq === this.seq) this.setData({ works: items })
  },
  seasons() { open('seasons') },
  rank() { open('rank', this.data.period.id) },
  signup() {
    const { period, event } = this.data
    if (period.state !== 'live') return this.seasons()
    open('signup', period.id, event.key)
  },
  rules() { ui.notice('赛事规则', this.data.schedule.rules) }
})
