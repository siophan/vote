const api = require('../../utils/request')
const assets = require('../../utils/assets')
const ui = require('../../utils/ui')
const share = require('../../utils/share')
const PAGE_SIZE = 20

// 视频号精选入口：内容方向参考，外链在小程序内不能直接打开，提供复制
const SHOWCASE = [
  { title: '银龄达人秀 · 才艺与生活记录', desc: '适合才艺开放麦、家庭故事和生活方式投稿。', source: '微信派 · 视频号活动', cover: 'category-talent.webp', url: 'https://huacheng.gz-cmc.com/pages/2021/10/15/ee296435e0a24b989e3acc2bebef145e.html' },
  { title: '太极教学与银龄健身', desc: '适合太极、八段锦、健步走和健康生活季。', source: '中国老年人才网 · 视频号案例', cover: 'category-health.webp', url: 'https://www.zglnrc.org.cn/xqws/6333.html' },
  { title: '福寿银龄 · 团队舞蹈专场', desc: '适合广场舞编舞、团队合拍和城市赛。', source: '山东广电 · 福寿银龄', cover: 'category-talent.webp', url: 'https://news.iqilu.com/shandong/shandonggedi/20250915/5850855.shtml' },
  { title: '银龄慢旅行 · 同城路线记录', desc: '适合公园四季摄影、家乡风物和同城慢旅行。', source: '龄花里 · 主题灵感', cover: 'category-travel.webp' },
  { title: '家常食养与厨房记忆', desc: '适合家常菜一招、节气食养和家庭厨房记忆。', source: '国家老年大学 · 视频号课程', cover: 'category-food.webp', url: 'https://lndx.edu.cn/newsInfo/notice/89_344.html' },
  { title: '传统手艺与非遗一分钟', desc: '适合木作、编织、剪纸、书法和非遗展示。', source: '龄花里 · 手作赛事方向', cover: 'category-craft.webp' }
].map((item) => Object.assign({}, item, { coverUrl: assets.asset(item.cover) }))

Page({
  data: {
    seasons: [], events: [], showcase: SHOWCASE, periodId: 0, periodTitle: '', zoneName: '',
    canSubmit: false, hasMore: false, loading: true, error: ''
  },
  onLoad(query = {}) {
    this.calendar = []
    this.limit = PAGE_SIZE
    this.zoneEntries = []
    this.setData({periodId:Number(query.season_id) || 0, zoneName: query.zone ? decodeURIComponent(query.zone) : ''})
  },
  onShow() { return this.refresh() },
  async refresh() {
    const seq = this.seq = (this.seq || 0) + 1
    this.setData({loading:true,error:''})
    try {
      const {seasons} = await api.get('/seasons')
      if (seq !== this.seq) return
      this.calendar = seasons
      if (this.data.zoneName) {
        const {zones} = await api.get('/zones')
        if (seq !== this.seq) return
        this.zoneEntries = (zones.find(z => z.name === this.data.zoneName) || {}).entries || []
      }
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
    if (this.data.zoneName) {
      const entries = this.zoneEntries
      return this.setData({events:entries.slice(0,this.limit), hasMore:entries.length>this.limit, canSubmit:entries.length>0})
    }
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
    this.limit=PAGE_SIZE
    this.setData({periodId:0, zoneName:''})
    this.showEntries()
    wx.pageScrollTo({scrollTop:0,duration:0})
  },
  goSubmit() {
    if (!this.data.canSubmit) return
    const query = this.data.zoneName ? '?zone='+encodeURIComponent(this.data.zoneName)
      : this.data.periodId ? '?season_id='+this.data.periodId : ''
    wx.navigateTo({url:'/pages/submit/submit'+query})
  },
  onShowcase(e) {
    const item = this.data.showcase[e.currentTarget.dataset.index]
    if (item.url) wx.setClipboardData({data:item.url,success:()=>ui.toast('来源链接已复制')})
    else wx.pageScrollTo({selector:'#periods',duration:220})
  },
  onShareAppMessage() {
    if (this.data.zoneName) return {title:'龄花里 · '+this.data.zoneName+'专区',path:share.withFrom('/pages/catalog/catalog?zone='+encodeURIComponent(this.data.zoneName))}
    const query = this.data.periodId ? '?season_id='+this.data.periodId : ''
    return {title:'龄花里赛事目录',path:share.withFrom('/pages/catalog/catalog'+query)}
  }
})
