const agreements = require('../../utils/agreements')
const { content } = require('../../utils/content')
const api = require('../../utils/request')
const ui = require('../../utils/ui')
const largeText = require('../../utils/large-text')

// 《用户协议》/《隐私政策》：?type=user | privacy
Page(Object.assign({}, largeText.mixin, {
  data: { type: 'user', doc: agreements.user },

  onLoad(query) {
    const type = query.type === 'privacy' ? 'privacy' : 'user'
    const doc = agreements[type]
    this.setData({ type, doc })
    wx.setNavigationBarTitle({ title: doc.title })
    Promise.all([content(type), api.get('/support').catch(() => null)]).then(([published, support]) => {
      const email = support?.email || agreements.contactEmail
      const sections = published.sections.map(s => ({ ...s, p: s.p.map(line => line.split(agreements.contactEmail).join(email)) }))
      this.setData({ doc: { ...published, sections } })
      wx.setNavigationBarTitle({ title: published.title })
    }).catch(() => {})
  },

  // 微信后台填写的「用户隐私保护指引」
  openWechatGuide() {
    if (!wx.openPrivacyContract) return ui.toast('请升级微信后查看')
    wx.openPrivacyContract({ fail: () => ui.toast('暂时打不开，请稍后再试') })
  }
}))
