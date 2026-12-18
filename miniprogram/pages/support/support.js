const api = require('../../utils/request')
const ui = require('../../utils/ui')
const { content } = require('../../utils/content')
const access = require('../../utils/accessibility')
const largeText = require('../../utils/large-text')

Page({
  data: { contact: {}, faq: [], faqError: false, open: -1 },

  onShow() {
    largeText.mixin.onShow.call(this)
    api.get('/support').then(contact => this.setData({ contact })).catch(ui.errorToast)
    this.loadFaq()
    access.speak('support')
  },
  onHide() { access.stop() },
  onUnload() { access.stop() },

  async loadFaq() {
    try {
      const { items } = await content('faq')
      this.setData({ faq: items, faqError: false })
    } catch (_) {
      this.setData({ faqError: true })
    }
  },

  toggle(e) {
    const index = e.currentTarget.dataset.index
    this.setData({ open: this.data.open === index ? -1 : index })
  },
  preview(e) {
    const url = this.data.contact[e.currentTarget.dataset.kind]
    if (url) wx.previewImage({ current: url, urls: [url] })
    else ui.toast('请添加客服微信，邀请您进群')
  },
  copy() {
    if (!this.data.contact.wechat) return ui.toast('暂未配置客服微信号')
    wx.setClipboardData({ data: this.data.contact.wechat, success: () => ui.toast('客服微信号已复制') })
  },
  call() {
    if (this.data.contact.phone) wx.makePhoneCall({ phoneNumber: this.data.contact.phone })
  }
})
