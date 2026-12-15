const api = require('../../utils/request')
const ui = require('../../utils/ui')

// Only replace the original demo thumbnails. Edited catalogue images take precedence.
const designCovers = {
  academy: { 'category-food.webp': 'yu', 'wellness.webp': 'mao', 'category-culture.webp': 'chen', 'category-health.webp': 'li' },
  diet: { 'reward-food-box.webp': 'yam', 'reward-herbal-tea.webp': 'tremella', 'v9-event-winter-feast.jpg': 'lamb', 'reward-grain-box.webp': 'porridge' },
  retreat: { 'journey.webp': 'hotspring', 'category-travel.webp': 'watertown', 'warm-life.webp': 'seaside', 'category-family.webp': 'manor' }
}

function withCover(item) {
  const covers = designCovers[item.kind]
  const name = item.demo && covers && covers[item.image]
  return { ...item, cover: name ? '/pages/services/assets/' + name + '.jpg' : item.image_url }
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
