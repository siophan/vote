const api = require('../../utils/request')
const icons = require('../../utils/icons')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const share = require('../../utils/share')
const workCover = require('../../utils/work-cover')
const largeText = require('../../utils/large-text')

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
    worksPage: 1,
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
    largeText.mixin.onShow.call(this)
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
          worksPage: 1,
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
    const { works, worksTotal, worksPage, worksLoading, id } = this.data
    if (worksLoading || works.length >= worksTotal) return
    const seq = this.worksSeq = (this.worksSeq || 0) + 1
    this.setData({ worksLoading: true })
    api
      .get(`/events/${id}/submissions`, { page: worksPage + 1, page_size: WORKS_PAGE })
      .then((res) => {
        if (seq !== this.worksSeq) return
        const seen = {}
        works.forEach((w) => (seen[w.id] = true))
        const list = works.concat(res.items.filter(w => !seen[w.id]).map(w => workRow(w, this.data.event.cover_url)))
        this.setData({
          works: list, visibleWorks: this.data.expanded ? list : list.slice(0, 4),
          worksTotal: res.total,
          worksPage: worksPage + 1,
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
    return {
      title: event.share_template || `${event.title || '龄花里赛事'}｜${event.desc || '用一条视频参加身边的比赛'}`,
      path: share.withFrom(`/pages/event-detail/event-detail?id=${this.data.id}`),
      imageUrl: event.cover_url
    }
  }
})
