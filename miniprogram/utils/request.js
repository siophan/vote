const config = require('../config')
const auth = require('./auth')
const share = require('./share')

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
    const version = auth.getProfileVersion()
    if (token) header.Authorization = 'Bearer ' + token
    wx.request({
      url: config.API_BASE + path,
      method,
      data: method === 'GET' ? cleanQuery(data) : data,
      header,
      success: (res) => {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          if (token && token === auth.getToken()) {
            if (path === '/opc/bind') auth.setSource(res.data.share_source)
            if (path === '/me' && method !== 'DELETE') auth.setUser(res.data, version, method !== 'GET')
            if (path === '/me/center') auth.setUser(res.data.profile, version)
          }
          return resolve(res.data)
        }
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

function sendFile(path, filePath, name, formData) {
  return new Promise((resolve, reject) => {
    const token = auth.getToken()
    wx.uploadFile({
      url: config.API_BASE + path,
      filePath,
      name,
      formData,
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

// 只有读取请求可以在重新登录后重发。写入和上传必须由发起操作的会话完成。
function withLogin(sendOnce, options) {
  let resent = false
  let token = auth.getToken()
  function checkSession() {
    if (!options.write || token === auth.getToken()) return
    if (options.submission) throw new Error('登录状态已变更，请确认账号后重新投稿')
    throw Object.assign(new Error('登录状态已变更，请重新确认'), {cancelled: true})
  }
  const attempt = async () => {
    // 游客发起操作时允许先完成首次登录。
    if (!token && options.auth) token = auth.getToken()
    checkSession()
    if (options.submission) {
      if (!token) throw new Error('登录状态已变更，请确认账号后重新投稿')
      // A first submission must not race a pending signup invitation.
      if (share.readSignup()) {
        await getApp().captureInviteCode()
        checkSession()
        if (share.readSignup()) throw new Error('邀请登记尚未完成，请检查网络后重新投稿')
      }
    }
    let result
    try {
      result = await sendOnce()
    } catch (err) {
      checkSession()
      if (err.statusCode !== 401) throw err
      const current = auth.getToken()
      if (current !== err.token) {
        if (!current || resent || options.write || options.retry === false) throw err
        resent = true
        return attempt()
      }
      auth.clearToken(true) // preserve the scan when a stale session requires login
      if (options.write || resent || !options.auth || options.retry === false) throw err
      resent = true
      return auth.ensureLogin().then(attempt)
    }
    checkSession()
    return result
  }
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
  return withLogin(() => send(path, method, options.data), {
    ...options, write: method !== 'GET', submission: path === '/submissions' && method === 'POST'
  })
}

// 上传都需要登录，401 的处理同 request
function upload(path, filePath, name = 'file', formData = {}) {
  return withLogin(() => sendFile(path, filePath, name, formData), {
    auth: true, write: true, submission: path === '/submissions/with-cover'
  })
}

module.exports = {
  request,
  upload,
  get: (path, data, opts = {}) => request(path, Object.assign({ data }, opts)),
  post: (path, data, opts = {}) => request(path, Object.assign({ method: 'POST', data, auth: true }, opts)),
  patch: (path, data, opts = {}) => request(path, Object.assign({ method: 'PATCH', data, auth: true }, opts))
}
