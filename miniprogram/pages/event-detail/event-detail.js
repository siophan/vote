const api = require('../../utils/request')
const icons = require('../../utils/icons')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const share = require('../../utils/share')
const workCover = require('../../utils/work-cover')
const nextRanking = require('../../utils/ranking')

const WORKS_PAGE = 20

function workRow(w, eventCover) {
  return Object.assign({}, w, { cover: workCover(w, eventCover), likes: format.number(w.like_count), shares: format.number(w.share_count) })
}

Page({
  data: {
    id: null,
    event: null,
    stats: {},
    works: [],
    winners: [],
    certificate: null,
    expanded: false,
    visibleWorks: [],
    worksTotal: 0,
    worksMore: false,
    worksLoading: false,
    error: '',
    icons: { gift: icons.gift.orange, medal: icons.medal.olive, film: icons.film.olive, flower: icons.flower.orange }
  },

  onLoad(query) {
    this.setData({ id: Number(query.id) })
    this.load()
    if (Number(query.work)) {
      api.get('/submissions/' + Number(query.work)).then(work => {
        if (work.status !== 'approved' || work.event_id !== this.data.id) return
        const from = share.fromQuery(query)
        wx.navigateTo({ url: '/pages/work/work?id=' + work.id + (from ? '&from=' + from : '') })
      }).catch(() => {}) // Until review passes the invitation opens the public event.
    }
  },

  onShow() {
    // 从作品页点赞回来，刷新数字
    if (this._shown) this.load()
    this._shown = true
  },

  viewCertificate(e) {
    const winner = this.data.winners[e.currentTarget.dataset.index]
    if (winner && winner.certificate) this.setData({ certificate: winner })
  },

  closeCertificate() {
    this.setData({ certificate: null })
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  onReachBottom() {
    if (this.data.expanded) this.loadMoreWorks()
  },

  // 刷新（onShow / 下拉）会重排作品列表：作废还在路上的「加载更多」，
  // 序号变了的翻页结果直接丢掉，免得旧的第 N 页覆盖刚刷新的列表
  load() {
    const id = this.data.id
    const loadSeq = this.loadSeq = (this.loadSeq || 0) + 1
    this.worksSeq = (this.worksSeq || 0) + 1
    if (this.data.worksLoading) this.setData({ worksLoading: false })
    return Promise.all([
      api.get(`/events/${id}`),
      api.get(`/season-events/${id}`),
      api.get(`/events/${id}/winners`).catch(() => []),
      api.get(`/events/${id}/submissions`, { page: 1, page_size: WORKS_PAGE })
    ])
      .then(([event, programme, winners, works]) => {
        if (loadSeq !== this.loadSeq) return
        this.worksSeq += 1
        const list = works.items.map(w => workRow(w, event.cover_url))
        const reward = (event.reward_text || '').match(/^(.*) · ([\d,]+ 朵)$/)
        const groupLabel = (programme.groups || []).join(' / ') || event.geo
        this.setData({
          groupLabel, heroLabel: [event.category, programme.season ? programme.season.label + programme.season.title : programme.zone ? programme.zone + '专区 · 全年开放' : '常规赛事'].filter(Boolean).join(' · '),
          rewardCost: reward ? reward[2] : '', rewardName: reward ? reward[1] : event.reward_text,
          event, season: programme.season, honor: programme.honor,
          registrationClosed: event.status_text === '报名已截止' || Boolean(programme.season && programme.season.status !== '进行中'),
          error: '',
          stats: {
            participants: format.number(event.participant_count),
            likes: format.number(event.like_count)
          },
          winners, certificate: null, works: list, visibleWorks: this.data.expanded ? list : list.slice(0, 4),
          worksTotal: works.total,
          worksMore: works.items.length === WORKS_PAGE && works.total > works.items.length,
          worksLoading: false
        })
      })
      .catch((err) => {
        if (loadSeq !== this.loadSeq) return
        this.setData({ error: err.message })
        if (this.data.event) ui.errorToast(err)
      })
  },

  toggleGallery() {
    const expanded = !this.data.expanded
    this.setData({expanded, visibleWorks: expanded ? this.data.works : this.data.works.slice(0, 4)})
  },
  loadMoreWorks() {
    const { works, worksMore, worksLoading, id } = this.data
    if (worksLoading || !worksMore) return
    const seq = this.worksSeq = (this.worksSeq || 0) + 1
    this.setData({ worksLoading: true })
    const read = async (offset, size) => {
      const result = await api.get(`/events/${id}/submissions`, { page: offset / size + 1, page_size: size })
      return { ...result, more: result.items.length === size && offset + size < result.total }
    }
    return nextRanking(works, WORKS_PAGE, read, () => seq === this.worksSeq)
      .then((res) => {
        if (!res || seq !== this.worksSeq) return
        const list = res.rows.map(w => workRow(w, this.data.event.cover_url))
        this.setData({
          works: list, visibleWorks: this.data.expanded ? list : list.slice(0, 4),
          worksTotal: res.total,
          worksMore: res.more,
          worksLoading: false
        })
      })
      .catch((err) => {
        if (seq !== this.worksSeq) return
        this.setData({ worksLoading: false })
        ui.errorToast(err)
      })
  },

  openReward() {
    if(!this.data.event.reward_product_id) return
    wx.navigateTo({ url: '/pages/flower-mall/flower-mall?id=' + this.data.event.reward_product_id })
  },
  goSubmit() {
    wx.navigateTo({ url: `/pages/submit/submit?event_id=${this.data.id}` })
  },

  openWork(e) {
    wx.navigateTo({ url: `/pages/work/work?id=${e.currentTarget.dataset.id}` })
  },

  onShareAppMessage() {
    const event = this.data.event || {}
    return share.card({
      title: event.share_template
        ? share.shareTitle(event.share_template, { event: event.title })
        : `${event.title || '龄花里赛事'}｜${event.desc || '用一条视频参加身边的比赛'}`,
      path: `/pages/event-detail/event-detail?id=${this.data.id}`,
      imageUrl: event.cover_url
    })
  }
})
