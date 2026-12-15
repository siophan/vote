const api = require('../../utils/request')
const { content } = require('../../utils/content')
const ui = require('../../utils/ui')
const share = require('../../utils/share')
const PAGE_SIZE = 20


Page({
  data: {
    seasons: [], events: [], showcase: [], periodId: 0, periodTitle: '',
    canSubmit: false, hasMore: false, loading: true, error: ''
  },
  onLoad(query = {}) {
    this.regular = query.kind === 'regular'
    this.zone = query.zone ? decodeURIComponent(query.zone) : ''
    this.calendar = []
    this.limit = PAGE_SIZE
    this.setData({periodId:Number(query.season_id) || 0})
  },
  onShow() { return this.refresh() },
  async refresh() {
    const seq = this.seq = (this.seq || 0) + 1
    this.setData({loading:true,error:''})
    if (!this.regular && !this.zone) {
      content('showcase').then(({items}) => {
        if (seq === this.seq) this.setData({showcase:items})
      }).catch(() => { if (seq === this.seq) this.setData({showcase:[]}) })
    }
    try {
      const {seasons, regular_events = []} = await api.get('/seasons')
      if (seq !== this.seq) return
      if (this.regular) {
        this.setData({periodId:-1, periodTitle:'常规赛事', events:regular_events, hasMore:false, canSubmit:regular_events.length>0})
        return
      }
      if (this.zone) {
        const {zones} = await api.get('/zones')
        if (seq !== this.seq) return
        const entries = (zones.find(z => z.name === this.zone) || {}).entries || []
        this.setData({periodId:-1, periodTitle:this.zone+'专区', events:entries, hasMore:false, canSubmit:entries.length>0})
        return
      }
      this.calendar = seasons
      this.setData({seasons: seasons.map(s => ({
        id:s.id, title:s.title, dates:s.dates, count:s.entries.length, cover:s.cover_url
      }))})
      this.showEntries()
    } catch (err) {
      if (seq === this.seq) this.setData({error:err.message})
    } finally {
      if (seq === this.seq) this.setData({loading:false})
    }
  },
  showEntries() {
    const selected = this.calendar.find(s => s.id === this.data.periodId)
    const entries = selected?.entries || []
    this.setData({
      periodTitle:selected?.title || '本期赛事', events:entries.slice(0,this.limit), hasMore:entries.length>this.limit,
      canSubmit:this.data.periodId ? entries.length>0 : this.calendar.some(s=>s.entries.length>0)
    })
  },
  openPeriod(e) {
    wx.navigateTo({url:'/pages/catalog/catalog?season_id='+e.currentTarget.dataset.id})
  },
  loadMore() {
    if (!this.data.hasMore) return
    this.limit += PAGE_SIZE
    this.showEntries()
  },
  onReachBottom() { this.loadMore() },
  onPullDownRefresh() { return this.refresh().finally(()=>wx.stopPullDownRefresh()) },
  allPeriods() {
    if (this.regular || this.zone) { wx.redirectTo({url:"/pages/catalog/catalog"}); return }
    this.limit=PAGE_SIZE
    this.setData({periodId:0})
    this.showEntries()
    wx.pageScrollTo({scrollTop:0,duration:0})
  },
  goSubmit() {
    if (!this.data.canSubmit) return
    const query = this.zone ? '?zone='+encodeURIComponent(this.zone) : this.data.periodId ? '?season_id='+this.data.periodId : ''
    wx.navigateTo({url:'/pages/submit/submit'+query})
  },
  onShowcase(e) {
    const item = this.data.showcase[e.currentTarget.dataset.index]
    if (item.url) wx.setClipboardData({data:item.url,success:()=>ui.toast('来源链接已复制')})
    else wx.pageScrollTo({selector:'#periods',duration:220})
  },
  onShareAppMessage() {
    if (this.zone) return {title:'龄花里 · '+this.zone+'专区',path:share.withFrom('/pages/catalog/catalog?zone='+encodeURIComponent(this.zone))}
    const query = this.regular ? '?kind=regular' : (this.data.periodId ? '?season_id='+this.data.periodId : '')
    return {title:'龄花里赛事目录',path:share.withFrom('/pages/catalog/catalog'+query)}
  }
})
