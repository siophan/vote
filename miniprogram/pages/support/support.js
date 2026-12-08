const api = require('../../utils/request')
const ui = require('../../utils/ui')
const { content } = require('../../utils/content')
const access = require('../../utils/accessibility')
const { contactEmail } = require('../../utils/agreements')
Page({
  data: { contact: {}, email: contactEmail, open: -1, error: '', prefs: {}, faq: [], faqError: '' },
  onShow() { this.setData({ prefs: access.read() }); this.load(); access.speak('support') },
  onHide() { access.stop() }, onUnload() { access.stop() },
  load() { return Promise.all([this.loadContact(), this.loadFaq()]) },
  async loadFaq() {
    try {
      const { items } = await content('faq')
      this.setData({ faq: items.map((row, index) => ({ ...row, index })), open: -1, faqError: '' })
    } catch (e) { this.setData({ faqError: e.message }) }
  },
  async loadContact() {
    try {
      const contact = await api.get('/support')
      this.setData({ contact, email: contact.email || contactEmail, phoneHint: /^400/.test(contact.phone) ? '也可拨打 400 电话' : '也可拨打客服电话', error: '' })
    }
    catch (e) { this.setData({ error: e.message }) }
  },
  toggle(e) { const i = e.currentTarget.dataset.index; this.setData({ open: this.data.open === i ? -1 : i }) },
  qr(e) {
    const url = this.data.contact[e.currentTarget.dataset.field]
    if (url) wx.previewImage({ urls:[url], current:url, showmenu:true })
    else ui.notice('群二维码待更新', '可先联系人工客服咨询入群方式。')
  },
  copy() { const value = this.data.contact.wechat; if (value) wx.setClipboardData({ data: value, success: () => ui.toast('客服微信号已复制') }) },
  contactInfo() {
    const { phone, wechat } = this.data.contact
    const choices = []
    if (wechat) choices.push(['复制客服微信号', () => this.copy()])
    if (phone) choices.push(['拨打客服电话', () => wx.makePhoneCall({ phoneNumber: phone })])
    choices.push(['复制客服邮箱', () => wx.setClipboardData({ data: this.data.email })])
    wx.showActionSheet({ itemList: choices.map(x => x[0]), success: r => choices[r.tapIndex][1]() })
  }
})
