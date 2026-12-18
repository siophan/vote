const { tabs, tabIndex } = require('../utils/tabs')

// 分区页（商城子页、客服等）高亮「我的」
const MINE = tabIndex('pages/mine/mine')

Component({
  properties: {
    compact: Boolean,
    storefront: Boolean,
    sectionPage: { type: Boolean, value: false, observer(value) { if (value) this.setData({ selected: MINE }) } }
  },
  data: {
    selected: 0,
    tabs
  },
  methods: {
    onTap(e) {
      const index = e.currentTarget.dataset.index
      if (this.data.compact || this.data.sectionPage || this.data.selected !== index) wx.switchTab({ url: '/' + this.data.tabs[index].pagePath })
    }
  }
})
