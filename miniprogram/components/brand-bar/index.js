const {content, imageUrl} = require('../../utils/content')
const assets = require('../../utils/assets')

Component({
  properties: { home: Boolean },
  options: { addGlobalClass: true },
  data: {
    logo: assets.logo,
    statusBar: 20,
    navHeight: 44,
    rightGap: 100
  },
  pageLifetimes: { show() { this.loadBrand() } },
  methods: { loadBrand() { content('brand').then(brand => this.setData({ brand, logo: imageUrl(brand.logo) })).catch(() => {}) } },
  lifetimes: {
    attached() {
      this.loadBrand()
      const win = wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync()
      const statusBar = win.statusBarHeight || 20
      let navHeight = 44
      let rightGap = 100
      try {
        const capsule = wx.getMenuButtonBoundingClientRect()
        navHeight = (capsule.top - statusBar) * 2 + capsule.height
        rightGap = win.windowWidth - capsule.left + 8
      } catch (e) {}
      this.setData({ statusBar, navHeight, rightGap })
    }
  }
})
