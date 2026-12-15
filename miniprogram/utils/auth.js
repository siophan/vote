// 登录只由用户主动发起：游客可以浏览，需要登录的操作才打开登录页，
// 用户同意协议后登录，本机模拟器由开发服务提供测试身份。
const config = require('../config')
const share = require('./share')

const TOKEN_KEY = 'lhl_token'
// 记录当天是否已打卡（北京日期），退出登录时清掉
const CHECKIN_DAY_KEY = 'lhl_checkin_day'
const LOGIN_PAGE = '/pages/login/login'

let loginPromise = null
// 等待登录页结果的那一次 ensureLogin：{ promise, resolve, reject }
let pending = null

function getToken() {
  try {
    return wx.getStorageSync(TOKEN_KEY) || ''
  } catch (e) {
    return ''
  }
}

function isLoggedIn() {
  return !!getToken()
}

function setUser(user) {
  const app = getApp()
  if (app && app.globalData) app.globalData.user = user
  if (user) share.cacheUserId(user.id)
}

// 清掉本地登录状态（退出登录、注销、凭证失效）
function clearToken() {
  try {
    wx.removeStorageSync(TOKEN_KEY)
    wx.removeStorageSync(CHECKIN_DAY_KEY)
  } catch (e) {}
  share.clearCachedUserId()
  const app = getApp()
  if (app && app.globalData) app.globalData.user = null
}

function wxLogin() {
  if (config.MOCK_LOGIN) return Promise.resolve('')
  return new Promise((resolve, reject) => {
    wx.login({
      success: (res) => (res.code ? resolve(res.code) : reject(new Error('微信登录失败'))),
      fail: (err) => {
        console.warn('wx.login', err.errMsg)
        reject(new Error('微信登录失败，请重新进入小程序'))
      }
    })
  })
}

function exchange(code) {
  const data = { code }
  // 通过分享链接进来的新用户：把分享者带给后端（只有新建用户时才会绑定邀请）
  const from = share.getLaunchFrom()
  if (from) data.from_user_id = from
  const app = getApp()
  const inviteCode = app && app.globalData && app.globalData.launchInviteCode
  if (inviteCode) data.invite_code = inviteCode
  return new Promise((resolve, reject) => {
    wx.request({
      url: config.API_BASE + '/auth/login',
      method: 'POST',
      data,
      success: (res) => {
        if (res.statusCode === 200 && res.data && res.data.token) {
          resolve(res.data)
        } else {
          reject(new Error((res.data && res.data.detail) || '登录失败，请稍后再试'))
        }
      },
      fail: () => reject(new Error('网络连接失败，请稍后再试'))
    })
  })
}

// 真正的登录：只在登录页用户点按钮后调用。并发调用只会触发一次
function login() {
  if (loginPromise) return loginPromise
  loginPromise = wxLogin()
    .then(exchange)
    .then((data) => {
      wx.setStorageSync(TOKEN_KEY, data.token)
      setUser(data.user)
      return data
    })
  const done = () => {
    loginPromise = null
  }
  loginPromise.then(done, done)
  return loginPromise
}

function cancelledError() {
  const err = new Error('')
  err.cancelled = true
  return err
}

/**
 * 需要登录的操作前调用：已登录直接放行；否则打开登录页，
 * 用户在登录页登录成功后 resolve，不登录就返回则 reject（err.cancelled，调用方不用提示）。
 */
function ensureLogin() {
  if (getToken()) return Promise.resolve()
  if (pending) return pending.promise
  let resolve
  let reject
  const promise = new Promise((res, rej) => {
    resolve = res
    reject = rej
  })
  pending = { promise, resolve, reject }
  wx.navigateTo({ url: LOGIN_PAGE, fail: () => finishLogin(false) })
  return promise
}

// 登录页关闭时调用：ok 表示用户已登录
function finishLogin(ok) {
  const current = pending
  pending = null
  if (!current) return
  if (ok) current.resolve()
  else current.reject(cancelledError())
}

module.exports = {
  CHECKIN_DAY_KEY,
  getToken,
  isLoggedIn,
  clearToken,
  logout: clearToken,
  login,
  ensureLogin,
  finishLogin,
  setUser
}
