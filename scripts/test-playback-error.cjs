// node --test scripts/test-playback-error.cjs
const assert = require('node:assert/strict')
const { test } = require('node:test')
const sent = []
global.wx = {
  getAccountInfoSync: () => ({ miniProgram: { envVersion: 'release', version: '1.0.4' } }),
  getDeviceInfo: () => ({ platform: 'ios', model: 'private' }),
  getAppBaseInfo: () => ({ version: '8.0.63' }),
  request(options) { sent.push(options) }
}
const { errorCode, reportPlaybackError } = require('../miniprogram/utils/playback-error')
let page
global.Page = definition => { page = definition }
require('../miniprogram/pages/work/work')

test('提取微信数字错误码，丢弃原始报错、链接和凭证', () => {
  assert.equal(errorCode({ errMsg: 'channel-video:fail 1416106 token/private' }), '1416106')
  assert.equal(errorCode({ errCode: -7 }), '-7')
  assert.equal(errorCode({ errcode: '2003' }), '2003')
  assert.equal(errorCode({ message: 'errCode=1234' }), '1234')
  assert.equal(errorCode({ errMsg: 'token/123456789' }), 'unknown')
  assert.equal(errorCode({ code: 'https://example.org' }), 'unknown')
  assert.equal(errorCode(undefined), 'unknown')
})

test('作品 #99 上报一次并退回复制链接，未上传身份、链接或凭证', () => {
  sent.length = 0
  const work = { id: 99, status: 'approved', feed_token: 'token/private', video_url: 'link' }
  const view = { data: { work }, setData(values) {
    this.data.work.feed_token = values['work.feed_token']
    this.data.videoError = values.videoError
  } }
  const event = {detail: {errMsg: 'channel-video:fail 1416106 token/private'}}
  page.onVideoError.call(view, event)
  page.onVideoError.call(view, event)
  assert.equal(view.data.work.feed_token, null)
  assert.equal(view.data.work.video_url, 'link')
  assert.equal(view.data.videoError, '微信错误码 1416106')
  assert.equal(sent.length, 1)
  assert.match(sent[0].url, /\/submissions\/99\/playback-error$/)
  assert.equal(sent[0].method, 'POST')
  assert.equal(sent[0].header, undefined)
  assert.deepEqual(sent[0].data, {
    environment:'release', platform:'ios', wechat_version:'8.0.63', app_version:'1.0.4', code:'1416106'
  })
})

test('忽略未审核作品和演示作品，网络失败时不影响用户', () => {
  sent.length = 0
  reportPlaybackError({id: 2, status: 'pending'}, 'missing_token')
  reportPlaybackError({id: 2, status: 'approved', is_demo: true}, 'missing_token')
  assert.equal(sent.length, 0)
  reportPlaybackError({id: 2, status: 'approved'}, 'missing_token')
  assert.equal(sent[0].data.code, 'missing_token')
  assert.doesNotThrow(() => sent[0].fail())
  wx.request = () => { throw new Error('offline') }
  assert.doesNotThrow(() => reportPlaybackError({id: 2, status: 'approved'}, 'unknown'))
})
