// Existing shared links now open the corresponding section of the member centre.
const largeText = require('../../utils/large-text')

Page(Object.assign({}, largeText.mixin, {
  onLoad(query) {
    getApp().globalData.memberIntent = query.rules ? 'rules' : (query.ranking ? 'ranking' : '')
    wx.switchTab({ url: '/pages/mine/mine' })
  }
}))
