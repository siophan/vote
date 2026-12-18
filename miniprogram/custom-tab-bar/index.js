const tabs = [
  {
    "pagePath": "pages/home/home",
    "text": "首页"
  },
  {
    "pagePath": "pages/events/events",
    "text": "赛事"
  },
  {
    "pagePath": "pages/mall/mall",
    "text": "商城"
  },
  {
    "pagePath": "pages/services/services",
    "text": "服务"
  },
  {
    "pagePath": "pages/mine/mine",
    "text": "我的"
  }
]
const largeText = require('../utils/large-text')

Component({
  properties: {
    compact: Boolean,
    storefront: Boolean,
    sectionPage: { type: Boolean, value: false, observer(value) { if (value) this.setData({ selected: 4 }) } }
  },
  data: {
    selected: 0,
    largeText: false,
    tabs: tabs.map(tab => ({ ...tab, icon: tab.pagePath.split('/')[1] }))
  },
  lifetimes: {
    attached() { largeText.mixin.onShow.call(this) }
  },
  pageLifetimes: {
    // 在无障碍设置里切换大字后回到 tab 页，tabBar 不会重新创建，要在页面 show 时重新读取
    show() { largeText.mixin.onShow.call(this) }
  },
  methods: {
    onTap(e) {
      const index = e.currentTarget.dataset.index
      if (this.data.compact || this.data.sectionPage || this.data.selected !== index) wx.switchTab({ url: '/' + this.data.tabs[index].pagePath })
    }
  }
})
