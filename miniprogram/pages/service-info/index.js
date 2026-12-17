const api = require('../../utils/request')
const ui = require('../../utils/ui')
const largeText = require('../../utils/large-text')
const { decorate, openRoom, addCalendar } = require('../../utils/services')
const sections = { kitchen: ['药膳厨房', ['kit', 'course', 'recipe']], travel: ['全部线路', ['trip']], live: ['直播广场', ['live']] }
const kinds = { kit: '料包直供', course: '线上课', recipe: '家常菜谱', trip: '康养旅游', live: '直播广场', academy: '杏林学堂', diet: '药膳食养', retreat: '康养游学' }
Page({
  data: { item: null, rows: [], loading: true, error: '', busy: false, people: 1 },
  onLoad(q) { this.id = Number(q.id); this.section = sections[q.section] || sections.kitchen },
  onShow() { largeText.mixin.onShow.call(this); this.load() },
  async load() {
    const seq = this.seq = (this.seq || 0) + 1
    try {
      if (this.id) {
        const item = decorate(await api.get('/services/' + this.id))
        item.isTrip = item.kind === 'trip' || item.kind === 'retreat'
        if (seq !== this.seq) return
        wx.setNavigationBarTitle({ title: kinds[item.kind] })
        this.setData({ item, people: item.party_size || 1, loading: false, error: '' })
      } else {
        wx.setNavigationBarTitle({ title: this.section[0] })
        const rows = (await api.get('/services')).filter(x => this.section[1].includes(x.kind)).map(decorate)
        if (seq !== this.seq) return
        this.setData({ rows, loading: false, error: '' })
      }
    } catch (e) { if (seq === this.seq) this.setData({ loading: false, error: e.message }) }
  },
  people(e) { this.setData({ people: Number(e.detail.value) + 1 }) },
  async booking(e) {
    if (this.data.busy) return
    const item = this.data.item
    const remove = e.currentTarget.dataset.remove === true
    this.setData({ busy: true })
    try {
      const answer = await api.request('/services/' + item.id + '/booking', { method: remove ? 'DELETE' : 'PUT',
        auth: true, data: remove ? undefined : { party_size: item.isTrip ? this.data.people : 1 } })
      this.seq++
      this.setData({ item: { ...item, party_size: answer.party_size } })
      if (item.isTrip) await this.load()
      if (!remove && item.kind === 'live') {
        if (await ui.confirm('已预约开播提醒', '添加到手机日历，在开播时提醒你。', '添加日历')) addCalendar(item)
      } else ui.toast(remove ? '已取消' : (item.isTrip ? '已登记报名意向' : '报名成功'))
    } catch (e) { ui.errorToast(e) }
    finally { this.setData({ busy: false }) }
  },
  remind() { addCalendar(this.data.item) },
  enterRoom() { openRoom(this.data.item) },
  async product() {
    try {
      const config = await api.get('/shop/config')
      if (!config.cash_pay_enabled) return ui.notice('现金支付暂未开通', '料包已关联商城商品，开放支付后可购买。')
      wx.navigateTo({ url: '/pages/checkout/checkout?id=' + this.data.item.product_id })
    } catch (err) { ui.errorToast(err) }
  }
})
