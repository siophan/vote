const api = require('../../utils/request')
const ui = require('../../utils/ui')
const largeText = require('../../utils/large-text')

// The server serves each item's picture (the design photos for untouched demo items, see
// service_catalog.display_image); the page only exposes it as `cover`.
function withCover(item) {
  return { ...item, cover: item.image_url }
}

Page({
  data: {
    leadCourse: null,
    otherCourses: [],
    academyCount: 0,
    diet: [],
    retreat: [],
    activeVideo: null,
    loading: true,
    error: ''
  },

  onShow() {
    largeText.mixin.onShow.call(this)
    ui.syncTab(this, 3)
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    const seq = (this.seq = (this.seq || 0) + 1)
    try {
      const data = await api.get('/services/v3')
      if (seq !== this.seq) return
      const academy = (data.academy || []).map(withCover)
      const diet = (data.diet || []).map(withCover)
      const retreat = (data.retreat || []).map(withCover)
      const leadCourse = academy.find((x) => x.featured) || academy[0] || null
      const otherCourses = academy.filter((x) => !leadCourse || x.id !== leadCourse.id)
      this.allMap = {}
      ;[...academy, ...diet, ...retreat].forEach((item) => {
        this.allMap[item.id] = item
      })
      this.setData({
        leadCourse,
        otherCourses,
        academyCount: academy.length,
        diet,
        retreat,
        loading: false,
        error: ''
      })
    } catch (e) {
      if (seq === this.seq) this.setData({ error: e.message, loading: false })
    }
  },

  jump(e) {
    const selector = e.currentTarget.dataset.target
    if (selector) wx.pageScrollTo({ selector, duration: 240 })
  },

  openVideo(e) {
    const item = this.allMap && this.allMap[Number(e.currentTarget.dataset.id)]
    if (!item) return
    this.setData({ activeVideo: item })
  },

  closeVideo() {
    this.setData({ activeVideo: null })
  },

  openRetreat(e) {
    wx.navigateTo({ url: '/pages/service-info/index?id=' + e.currentTarget.dataset.id })
  },

  noop() {}
})
