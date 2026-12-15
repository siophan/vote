const api = require('../../utils/request')
const format = require('../../utils/format')

const PAGE_SIZE = 30

Page({
  data: { balance: '0', items: [], total: 0, page: 0, hasMore: true, loading: false, error: '' },

  onLoad() {
    this.reload()
  },

  onPullDownRefresh() {
    this.reload().then(() => wx.stopPullDownRefresh())
  },

  onReachBottom() {
    this.loadMore()
  },

  // 刷新时作废还在路上的「加载更多」：序号变了的结果直接丢掉，免得第 N 页拼到清空后的列表上
  reload() {
    this.seq = (this.seq || 0) + 1
    this.setData({ items: [], page: 0, hasMore: true, total: 0, loading: false })
    return this.loadMore()
  },

  loadMore() {
    if (this.data.loading || !this.data.hasMore) return Promise.resolve()
    const seq = this.seq
    const page = this.data.page + 1
    this.setData({ loading: true })
    return api
      .get('/flowers/ledger', { page, page_size: PAGE_SIZE }, { auth: true })
      .then((res) => {
        if (seq !== this.seq) return
        const items = this.data.items.concat(
          res.items.map((it) =>
            Object.assign({}, it, {
              time: format.datetime(it.created_at),
              deltaText: (it.delta > 0 ? '+' : '') + it.delta
            })
          )
        )
        this.setData({
          balance: format.number(res.balance),
          items,
          total: res.total,
          page,
          hasMore: items.length < res.total,
          loading: false,
          error: ''
        })
      })
      .catch((err) => {
        if (seq !== this.seq) return
        this.setData({ loading: false, error: err.message })
      })
  }
})
