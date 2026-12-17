const { campaignPage, open } = require('./common')
const api = require('../../utils/request')

campaignPage('赛事中心', {
  data: { center: true },
  async loaded(seq) {
    const { items } = await api.get('/yangge/works', { limit: 3 })
    if (seq === this.seq) this.setData({ top: items })
  },
  seasons() { open('seasons') },
  catalog() { open('list') },
  rank() { open('rank') },
  detail(e) { open('detail', this.data.period.id, e.currentTarget.dataset.key) },
  signup(e) {
    const { period } = this.data
    if (!period.events.length) return this.catalog()
    if (period.state !== 'live') return this.detail(e)
    open('signup', period.id, e.currentTarget.dataset.key)
  }
})
