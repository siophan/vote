// node --test scripts/test-submission-cover.cjs (no WeChat/network)
const assert = require('node:assert/strict')
const { test } = require('node:test')
const tick = () => new Promise(setImmediate)
const posts = [], messages = []
let token, page, clipboard
global.getApp = () => ({ globalData: {} })
global.wx = {
  getStorageSync: key => key === 'lhl_token' ? token : '',
  getDeviceInfo: () => ({ platform: 'devtools' }),
  showToast: o => messages.push(o.title),
  getClipboardData: o => { clipboard = o },
  navigateTo() {},
  request: o => posts.push(o),
  uploadFile: o => posts.push(o)
}
global.Page = p => {
  page = p
  p.setData = changes => Object.assign(p.data, changes)
}
require('../miniprogram/pages/submit/submit')
const submit = page
require('../miniprogram/pages/work/work')
const work = page
const auth = require('../miniprogram/utils/auth')
const mode = value => submit.switchMode({ currentTarget: { dataset: { mode: value } } })

function reset(coverPath = 'thumb.jpg') {
  token = 'A'
  posts.length = messages.length = 0
  Object.assign(submit.data, {
    selected: { id: 1, title: '甲', cover_url: 'event.jpg' }, entryGroup: 'G',
    title: '家人', submitMode: 'link', videoUrl: 'https://weixin.qq.com/sph/abc',
    coverPath, finderNickname: '用户', linkError: '', submitted: null
  })
}

test('平台代找不携带隐藏链接，延迟到达的剪贴板结果不覆盖草稿，错误可见', async () => {
  reset()
  submit.onUrl({ detail: { value: '错误链接' } })
  submit.paste()
  mode('platform_find')
  clipboard.success({ data: '另一个链接' })
  const done = submit.submit()
  await tick()
  assert.equal(JSON.parse(posts[0].formData.data).video_url, null)
  posts[0].success({ statusCode: 400, data: JSON.stringify({ detail: '视频号昵称有误' }) })
  await done
  assert.equal(messages.at(-1), '视频号昵称有误')
  mode('link')
  assert.equal(submit.data.videoUrl, '错误链接')
})

test('提交时锁定表单并拦截连点，待审核分享使用原赛事图', async () => {
  reset()
  const done = submit.submit()
  await tick()
  await submit.submit()
  await submit.selectEvent({ id: 2, title: '乙' })
  mode('platform_find')
  submit.onTitle({ detail: { value: '另一件' } })
  assert.equal(posts.length, 1)
  assert.equal(submit.data.submitMode, 'link')
  assert.equal(submit.data.title, '家人')
  assert.equal(submit.data.coverPath, 'thumb.jpg')
  posts[0].success({ statusCode: 200, data: JSON.stringify({
    id: 25, event_id: 1, status: 'pending', cover_url: 'private.jpg'
  }) })
  await done
  const card = submit.onShareAppMessage()
  assert.match(card.path, /event-detail\?id=1&work=25/)
  assert.equal(card.imageUrl, 'event.jpg')
})

test('切换账号后不重发投稿', async () => {
  reset()
  const done = submit.submit()
  await tick()
  assert.equal(posts[0].header.Authorization, 'Bearer A')
  token = 'B'
  posts[0].success({ statusCode: 401, data: '{}' })
  await done
  assert.equal(posts.length, 1)
  assert.match(messages.at(-1), /确认账号/)
  assert.equal(submit.data.coverPath, 'thumb.jpg')
  assert.equal(submit.data.title, '家人')
})

for (const value of ['link', 'platform_find']) {
  test('未选封面时不提交，提示从视频取封面：' + value, async () => {
    reset('')
    mode(value)
    await submit.submit()
    assert.equal(posts.length, 0)
    assert.equal(messages.at(-1), '请选择作品封面')
    assert.match(submit.data.coverError, /从视频取封面/)
    assert.equal(submit.data.submitting, false)
  })
}

test('游客首次登录可以正常提交', async () => {
  reset()
  token = ''
  const done = submit.submit()
  await tick()
  assert.equal(posts.length, 0)
  token = 'C'
  auth.finishLogin(true)
  await tick()
  assert.equal(posts[0].header.Authorization, 'Bearer C')
  posts[0].success({ statusCode: 200, data: '{"id":26,"event_id":1}' })
  await done
  assert.equal(submit.data.submitted.id, 26)
})

test('作品分享仅在通过审核后附带独立封面', () => {
  work.data.id = 25
  work.data.work = { status: 'pending', cover_url: 'work.webp' }
  assert.equal(work.onShareAppMessage().imageUrl, undefined)
  work.data.work.status = 'approved'
  const card = work.onShareAppMessage()
  assert.equal(card.imageUrl, 'work.webp')
  assert.match(card.path, /work\?id=25/)
})
