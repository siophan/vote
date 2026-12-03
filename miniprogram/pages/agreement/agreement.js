const agreements = require('../../utils/agreements')
const ui = require('../../utils/ui')

// 《用户协议》/《隐私政策》：?type=user | privacy
Page({
  data: { type: 'user', doc: agreements.user },

  onLoad(query) {
    const type = query.type === 'privacy' ? 'privacy' : 'user'
    const doc = agreements[type]
    this.setData({ type, doc })
    wx.setNavigationBarTitle({ title: doc.title })
  },

  // 微信后台填写的「用户隐私保护指引」
  openWechatGuide() {
    if (!wx.openPrivacyContract) return ui.toast('请升级微信后查看')
    wx.openPrivacyContract({ fail: () => ui.toast('暂时打不开，请稍后再试') })
  }
})
