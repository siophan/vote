const { asset } = require('../../utils/assets')

// 首页展示本期赛事方案中的奖品与参考金额。实际库存和兑换报价由商城提供。
module.exports = [
  {
    name: '艾草暖腰带', cover: asset('reward-warm-belt.webp'),
    description: '健身打卡、太极和健步走赛事季奖励', value: '680.00', flowers: 520
  },
  {
    name: '轻食食养礼盒', cover: asset('reward-food-box.webp'),
    description: '家常菜、面点和节气食养赛事奖励', value: '520.00', flowers: 420
  },
  {
    name: '舞台麦克风支架', cover: asset('category-talent.webp'),
    description: '才艺秀赛事人气奖励，唱出高光时刻', value: '420.00', flowers: 420
  },
  {
    name: '书法字帖套装', cover: asset('category-craft.webp'),
    description: '手作与书法赛事奖励，含笔墨纸砚', value: '360.00', flowers: 300
  }
]
