const config = require('../config')
const auth = require('./auth')

function detailOf(data) {
  if (!data) return ''
  const detail = data.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail.length) return '提交的内容格式不正确'
  return ''
}

function cleanQuery(data) {
  if (!data) return data
  const out = {}
  Object.keys(data).forEach((key) => {
    const value = data[key]
    if (value !== undefined && value !== null && value !== '') out[key] = value
  })
  return out
}

// 每个请求记下发出时用的凭证（err.token），收到 401 时据此判断是不是旧凭证的回复
function send(path, method, data) {
  return new Promise((resolve, reject) => {
    const header = { 'content-type': 'application/json' }
    const token = auth.getToken()
    if (token) header.Authorization = 'Bearer ' + token
    wx.request({
      url: config.API_BASE + path,
      method,
      data: method === 'GET' ? cleanQuery(data) : data,
      header,
      success: (res) => {
        if (res.statusCode >= 200 && res.statusCode < 300) return resolve(res.data)
        const err = new Error(detailOf(res.data) || `请求失败（${res.statusCode}）`)
        err.statusCode = res.statusCode
        err.token = token
        reject(err)
      },
      fail: () => {
        const err = new Error('网络连接失败，请稍后再试')
        err.statusCode = 0
        reject(err)
      }
    })
  })
}

function sendFile(path, filePath, name) {
  return new Promise((resolve, reject) => {
    const token = auth.getToken()
    wx.uploadFile({
      url: config.API_BASE + path,
      filePath,
      name,
      header: token ? { Authorization: 'Bearer ' + token } : {},
      success: (res) => {
        let data = {}
        try {
          data = JSON.parse(res.data)
        } catch (e) {}
        if (res.statusCode >= 200 && res.statusCode < 300) return resolve(data)
        const err = new Error(detailOf(data) || '上传失败')
        err.statusCode = res.statusCode
        err.token = token
        reject(err)
      },
      fail: () => {
        const err = new Error('上传失败，请稍后再试')
        err.statusCode = 0
        reject(err)
      }
    })
  })
}

/**
 * 发请求并处理 401（凭证过期或账号已注销），最多重发一次：
 * - 401 属于发请求时的旧凭证、其间用户已重新登录：保留新凭证，用新凭证重发；
 * - 失效的就是当前凭证：清掉本地登录状态；auth 请求再让用户重新登录一次后重发。
 */
function withLogin(sendOnce, options) {
  let resent = false
  const attempt = () =>
    sendOnce().catch((err) => {
      if (err.statusCode !== 401) throw err
      const current = auth.getToken()
      if (current && current !== err.token) {
        if (resent) throw err
        resent = true
        return attempt()
      }
      auth.clearToken()
      if (resent || !options.auth || options.retry === false) throw err
      resent = true
      return auth.ensureLogin().then(attempt)
    })
  const start = options.auth ? auth.ensureLogin() : Promise.resolve()
  return start.then(attempt)
}

/**
 * request('/events', { data, method, auth })
 * 已登录时所有请求都带凭证。
 * auth: true 表示这个操作必须登录：未登录时打开登录页，用户登录后再发请求。
 * 401 的处理见 withLogin；retry: false 时不再让用户重新登录。
 */
function request(path, options = {}) {
  const method = options.method || 'GET'
  return withLogin(() => send(path, method, options.data), options)
}

// 上传都需要登录，401 的处理同 request
function upload(path, filePath, name = 'file') {
  return withLogin(() => sendFile(path, filePath, name), { auth: true })
}

module.exports = {
  request,
  upload,
  get: (path, data, opts = {}) => request(path, Object.assign({ data }, opts)),
  post: (path, data, opts = {}) => request(path, Object.assign({ method: 'POST', data, auth: true }, opts)),
  patch: (path, data, opts = {}) => request(path, Object.assign({ method: 'PATCH', data, auth: true }, opts))
}
