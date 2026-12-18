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
Component({
  properties: {
    compact: Boolean,
    storefront: Boolean,
    sectionPage: { type: Boolean, value: false, observer(value) { if (value) this.setData({ selected: 4 }) } }
  },
  data: {
    selected: 0,
    tabs: tabs.map(tab => ({ ...tab, icon: tab.pagePath.split('/')[1] }))
  },
  methods: {
    onTap(e) {
      const index = e.currentTarget.dataset.index
      if (this.data.compact || this.data.sectionPage || this.data.selected !== index) wx.switchTab({ url: '/' + this.data.tabs[index].pagePath })
    }
  }
})
