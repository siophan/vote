const { API_BASE } = require('../config')

// Never forward a component's raw detail: it may contain a URL or feed token.
function errorCode(detail) {
  if (!detail) return 'unknown'
  for (const value of [detail.errCode, detail.errcode, detail.errorCode, detail.code, detail]) {
    if ((typeof value === 'number' || typeof value === 'string') && /^-?\d{1,10}$/.test(String(value))) {
      return String(value)
    }
  }
  for (const msg of [detail.errMsg, detail.message, detail]) {
    if (typeof msg !== 'string') continue
    const match = msg.match(/\b(?:fail|err(?:or)?code|code)[\s:=]+(-?\d{1,10})(?![\w/])/i)
    if (match) return match[1]
  }
  return 'unknown'
}

function version(value) {
  return typeof value === 'string' && /^\d{1,5}(?:\.\d{1,5}){1,3}$/.test(value) ? value : ''
}

function reportPlaybackError(work, code) {
  if (!work || work.status !== 'approved' || work.is_demo || !Number.isInteger(work.id) || work.id <= 0) return
  let app = {}, platform = 'other', wechatVersion = ''
  try { app = wx.getAccountInfoSync().miniProgram || {} } catch (e) {}
  try { platform = (wx.getDeviceInfo ? wx.getDeviceInfo() : wx.getSystemInfoSync()).platform } catch (e) {}
  try { wechatVersion = (wx.getAppBaseInfo ? wx.getAppBaseInfo() : wx.getSystemInfoSync()).version } catch (e) {}
  const data = {
    code,
    platform: ['ios', 'android', 'ohos', 'windows', 'mac', 'devtools'].includes(platform) ? platform : 'other',
    environment: ['release', 'trial', 'develop'].includes(app.envVersion) ? app.envVersion : 'unknown',
    app_version: version(app.version),
    wechat_version: version(wechatVersion)
  }
  // Keep this anonymous, even when logged in. No retries or user-facing network errors.
  try {
    wx.request({
      url: API_BASE + '/submissions/' + work.id + '/playback-error',
      method: 'POST', data, timeout: 5000, fail() {}
    })
  } catch (e) {}
}

module.exports = { errorCode, reportPlaybackError }
