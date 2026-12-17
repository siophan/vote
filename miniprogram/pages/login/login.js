const auth = require('../../utils/auth')
const assets = require('../../utils/assets')
const ui = require('../../utils/ui')
const largeText = require('../../utils/large-text')

// 登录页：用户勾选协议、点「微信一键登录」后才登录。
// 由 auth.ensureLogin() 打开；页面关闭时把结果告诉等待中的操作。
Page(Object.assign({}, largeText.mixin, {
  data: {
    logo: assets.logo,
    agreed: false,
    loggingIn: false
  },

  onLoad() {
    require('../../utils/content').showBrand(this)
    // 登录页不分享
    wx.hideShareMenu()
  },

  // 没登录就离开（点返回或「暂不登录」）：告诉等待中的操作用户放弃了
  onUnload() {
    if (!this.loggedIn) auth.finishLogin(false)
  },

  toggleAgree() {
    this.setData({ agreed: !this.data.agreed })
  },

  openAgreement(e) {
    wx.navigateTo({ url: `/pages/agreement/agreement?type=${e.currentTarget.dataset.type}` })
  },

  login() {
    if (this.data.loggingIn) return
    if (this.data.agreed) return this.doLogin()
    // 不默认勾选；未勾选时再问一次，用户点同意才继续
    ui.confirm('请阅读并同意协议', '登录前请阅读并同意《用户协议》和《隐私政策》。', '同意并登录').then((ok) => {
      if (!ok) return
      this.setData({ agreed: true })
      this.doLogin()
    })
  },

  doLogin() {
    this.setData({ loggingIn: true })
    auth
      .login()
      .then(() => {
        this.loggedIn = true
        this.setData({ loggingIn: false })
        getApp().dailyCheckin()
        ui.toast('登录成功')
        // 回到上一页之后再放行等待中的操作，它们可能要接着跳转页面
        this.leave(() => auth.finishLogin(true))
      })
      .catch((err) => {
        this.setData({ loggingIn: false })
        ui.errorToast(err)
      })
  },

  later() {
    this.leave()
  },

  leave(done) {
    const complete = () => done && done()
    // 正常都是从别的页面打开的；万一是直接打开（没有上一页），回首页
    if (getCurrentPages().length > 1) wx.navigateBack({ complete })
    else wx.switchTab({ url: '/pages/home/home', complete })
  }
}))
