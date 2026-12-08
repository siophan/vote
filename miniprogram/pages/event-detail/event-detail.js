const api = require('../../utils/request')
const icons = require('../../utils/icons')
const format = require('../../utils/format')
const ui = require('../../utils/ui')
const share = require('../../utils/share')
const workCover = require('../../utils/work-cover')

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
    worksTotal: 0,
    worksPage: 1,
    worksLoading: false,
    error: '',
    icons: { gift: icons.gift.orange, user: icons.user.olive, flower: icons.flower.orange }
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

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  onReachBottom() {
    this.loadMoreWorks()
  },

  load() {
    const id = this.data.id
    return Promise.all([
      api.get(`/events/${id}`),
      api.get(`/season-events/${id}`),
      api.get(`/events/${id}/submissions`, { page: 1, page_size: WORKS_PAGE })
    ])
      .then(([event, programme, works]) => {
        this.setData({
          event, season: programme.season, zone: programme.zone || '', honor: programme.honor,
          error: '',
          stats: {
            participants: format.number(event.participant_count),
            likes: format.number(event.like_count)
          },
          works: works.items.map(w => workRow(w, event.cover_url)),
          worksTotal: works.total,
          worksPage: 1
        })
      })
      .catch((err) => {
        this.setData({ error: err.message })
        if (this.data.event) ui.errorToast(err)
      })
  },

  loadMoreWorks() {
    const { works, worksTotal, worksPage, worksLoading, id } = this.data
    if (worksLoading || works.length >= worksTotal) return
    this.setData({ worksLoading: true })
    api
      .get(`/events/${id}/submissions`, { page: worksPage + 1, page_size: WORKS_PAGE })
      .then((res) => {
        const seen = {}
        works.forEach((w) => (seen[w.id] = true))
        this.setData({
          works: works.concat(res.items.filter((w) => !seen[w.id]).map(w => workRow(w, this.data.event.cover_url))),
          worksTotal: res.total,
          worksPage: worksPage + 1,
          worksLoading: false
        })
      })
      .catch((err) => {
        this.setData({ worksLoading: false })
        ui.errorToast(err)
      })
  },

  openReward() {
    if(!this.data.event.reward_product_id) return
    getApp().globalData.mallRewardId=this.data.event.reward_product_id
    wx.switchTab({url:'/pages/mall/mall'})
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
      title: `${event.title || '龄花里赛事'}｜${event.desc || '用一条视频参加身边的比赛'}`,
      path: share.withFrom(`/pages/event-detail/event-detail?id=${this.data.id}`),
      imageUrl: event.cover_url
    }
  }
})
