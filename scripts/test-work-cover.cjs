// node --test scripts/test-work-cover.cjs (no WeChat/network)
const assert = require('node:assert/strict')
const { test } = require('node:test')
global.wx = { getAccountInfoSync: () => ({ miniProgram: { envVersion: 'release' } }) }
const workCover = require('../miniprogram/utils/work-cover')
const file = url => url.split('/').pop()

test('作品自己的封面优先', () => {
  assert.equal(workCover({ id: 1, title: '秧歌', cover_url: 'own.webp' }, 'event.webp'), 'own.webp')
})

test('同一主题的相邻作品轮换不同插图，按 id 固定', () => {
  const covers = [11, 12, 13, 14].map(id => file(workCover({ id, title: '先搞钱', event: '大秧歌扭起来' }, 'e')))
  assert.equal(new Set(covers).size, 4)
  covers.forEach(c => assert.match(c, /^event-cover-11[1-9]|^event-cover-120/))
  assert.equal(file(workCover({ id: 11, title: '先搞钱', event: '大秧歌扭起来' })), covers[0])
})

test('标题优先于赛事名，赛事详情页用 event_title，都不匹配时用赛事封面', () => {
  assert.match(file(workCover({ id: 19, title: '药膳面条', event: '健身养生打卡' })), /^event-cover-/)
  assert.ok(workCover.pools.food.map(n => 'event-cover-' + n + '.webp').includes(file(workCover({ id: 19, title: '药膳面条', event: '健身养生打卡' }))))
  assert.ok(workCover.pools.family.some(n => file(workCover({ id: 5, title: '冬日一角', event_title: '冬日全家福专场' })) === 'event-cover-' + n + '.webp'))
  assert.equal(workCover({ id: 7, title: '无题', event: '同城活动' }, 'event.webp'), 'event.webp')
})

test('各主题插图互不重叠，编号补零', () => {
  const all = Object.values(workCover.pools).flat()
  assert.equal(new Set(all).size, all.length)
  assert.equal(file(workCover({ id: 0, title: '跨年才艺秀' })), 'event-cover-01.webp')
})
