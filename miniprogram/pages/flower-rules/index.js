const api = require('../../utils/request')
const largeText = require('../../utils/large-text')

Page({
  data: { rules: null, flowerRate: null, rulesError: false, rateError: false },

  onShow() {
    largeText.mixin.onShow.call(this)
    this.loadRules()
    this.loadRate()
  },

  async loadRules() {
    this.setData({ rulesError: false })
    try {
      const { rules } = await api.get('/flower-rules')
      this.setData({ rules })
    } catch {
      this.setData({ rules: null, rulesError: true })
    }
  },

  async loadRate() {
    this.setData({ rateError: false })
    try {
      const config = await api.get('/shop/config')
      this.setData({ flowerRate: config.flower_rate })
    } catch {
      this.setData({ flowerRate: null, rateError: true })
    }
  }
})
