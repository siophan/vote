// 分享归因：启动参数里的 from（分享者的用户 id）。
// 登录和点赞时带给后端；分享出去的路径带上自己的 id。
let launchFrom = null
const ENTRY = 'lhl_pending_entry_v2'
const SIGNUP = 'lhl_signup_entry_v1'
let signup = null

// Freeze only entries received while the signup request was in flight.
function rememberSignup(ticket, id) {
  const entry = readEntry()
  if (!ticket || (!entry.entries && !entry.personal_from)) return
  signup = {id, entry: {...entry, signup_ticket: ticket}, expires: Date.now() + 300000}
  try { wx.setStorageSync(SIGNUP, signup) } catch (_) {}
}

function readSignup() {
  try { signup = signup || wx.getStorageSync(SIGNUP) } catch (_) {}
  if (!signup) return null
  if (signup.expires <= Date.now() || signup.id !== getCachedUserId()) {
    clearSignup()
    return null
  }
  return signup.entry
}

function clearSignup() {
  signup = null
  try { wx.removeStorageSync(SIGNUP) } catch (_) {}
}

// 游客可先收到好友邀请，再扫商业推广码。两项独立保留到成功登录。
const PENDING_MS = 7 * 24 * 60 * 60 * 1000
// 本次运行以内存为准。写缓存失败时仍要登记扫码，网络失败后仍须阻止下单。
let pendingEntry
let storageWarningShown = false

function savedEntry() {
  if (pendingEntry === undefined) {
    try { pendingEntry = wx.getStorageSync(ENTRY) || {} } catch (_) { return {} }
  }
  return pendingEntry
}

function readEntry() {
  try {
    const saved = savedEntry()
    if (saved.expires && saved.expires <= Date.now()) {
      clearEntry()
      return {}
    }
    // Also read guest scans saved by the previous build.
    const entries = saved.entries || [
      ...(saved.source ? [{source: saved.source}] : []),
      ...(saved.invite_code ? [{invite_code: saved.invite_code}] : [])
    ]
    const entry = {}
    if (entries.length) {
      entry.entries = entries
      for (const item of entries) {
        if (item.source && !entry.source) entry.source = item.source
        if (item.invite_code && !entry.invite_code) entry.invite_code = item.invite_code
      }
    }
    if (saved.personal_from) entry.personal_from = saved.personal_from
    return entry
  } catch (_) { return {} }
}

function saveEntries(entries, personal_from) {
  if (!entries.length && !personal_from) return clearEntry()
  pendingEntry = {entries, personal_from: personal_from || null,
    expires: savedEntry().expires || Date.now() + PENDING_MS}
  try {
    wx.setStorageSync(ENTRY, pendingEntry)
  } catch (_) {
    if (!storageWarningShown && wx.showToast) {
      storageWarningShown = true
      wx.showToast({ title: '来源暂存在本次会话，重启后请重新扫码或打开分享链接', icon: 'none', duration: 3500 })
    }
  }
}

// Remove only the entries this request processed. New scans can arrive while waiting.
function consumeEntry(sent) {
  const current = readEntry()
  const processed = sent.entries || []
  const remaining = (current.entries || []).filter(item =>
    !processed.some(old => old.source === item.source && old.invite_code === item.invite_code))
  saveEntries(remaining, current.personal_from !== sent.personal_from ? current.personal_from : null)
}

function rememberEntry(options) {
  const q = (options && options.query) || {}
  let scene = ''
  try { scene = decodeURIComponent(q.scene || '') } catch (_) {}
  const source = q.src || (scene.startsWith('s=') ? scene.slice(2) : '')
  const code = q.invite_code || (scene.startsWith('i=') ? scene.slice(2) : '')
  const entry = readEntry()
  const entries = (entry.entries || []).slice()
  const add = (key, value) => {
    if (entries.some(item => item[key] === value)) return
    if (entries.length === 16) entries.splice(1, 1)
    entries.push({[key]: value})
  }
  if (/^[A-Za-z0-9_-]{27}$/.test(source)) add('source', source)
  if (/^[A-Za-z0-9_-]{1,32}$/.test(code)) add('invite_code', code)
  const from = fromQuery(q)
  if (!source && !code && !entry.personal_from && from && from <= 2147483647) entry.personal_from = from
  saveEntries(entries, entry.personal_from)
  return readEntry()
}

function clearEntry() {
  pendingEntry = {}
  storageWarningShown = false
  try { wx.removeStorageSync(ENTRY) } catch (_) {}
}


// 只接受正整数；其余一律丢弃
function parseFrom(value) {
  const text = String(value === undefined || value === null ? '' : value).trim()
  if (!/^\d+$/.test(text)) return null
  const n = Number(text)
  return Number.isSafeInteger(n) && n > 0 ? n : null
}

// from 可能在页面 query（from=12），也可能包在 scene 里（scene=from%3D12 或 12）
function fromQuery(query) {
  if (!query) return null
  let found = parseFrom(query.from)
  if (found) return found
  if (query.scene) {
    let scene = String(query.scene)
    try {
      scene = decodeURIComponent(scene)
    } catch (e) {}
    const match = /(?:^|[&?])from=(\d+)/.exec(scene)
    found = parseFrom(match ? match[1] : scene)
  }
  return found
}

function captureLaunch(options) {
  const found = fromQuery(options && options.query)
  if (found) launchFrom = found
}

function getLaunchFrom() {
  return launchFrom
}

const USER_ID_KEY = 'lhl_user_id'
const SOURCE_KEY = 'lhl_share_owner_v2'
let currentUserId

function cacheProfile(user) {
  if (!user || !parseFrom(user.id)) return
  cacheUserId(user.id)
  try {
    if (user.share_source) wx.setStorageSync(SOURCE_KEY, { id: user.id, source: user.share_source })
    else wx.removeStorageSync(SOURCE_KEY)
  } catch (_) {}
}

function cachedSource(id) {
  try {
    const cached = wx.getStorageSync(SOURCE_KEY)
    return cached && cached.id === id ? cached.source : null
  } catch (_) { return null }
}

// 缓存自己的用户 id：老用户启动后还没有页面读到 /me 时，分享路径也能带 from
function cacheUserId(id) {
  const parsed = parseFrom(id)
  if (!parsed) return
  currentUserId = parsed
  try {
    wx.setStorageSync(USER_ID_KEY, parsed)
  } catch (e) {}
}

function getCachedUserId() {
  if (currentUserId !== undefined) return currentUserId
  try {
    return parseFrom(wx.getStorageSync(USER_ID_KEY))
  } catch (e) {
    return null
  }
}

function clearCachedUserId(keepEntry = false) {
  currentUserId = null
  if (!keepEntry) {
    clearSignup()
    launchFrom = null
    clearEntry()
  }
  try {
    wx.removeStorageSync(USER_ID_KEY)
    wx.removeStorageSync(SOURCE_KEY)
  } catch (e) {}
}

// 已登录时在路径后追加 from=<用户 id>
function withFrom(path) {
  const app = typeof getApp === 'function' ? getApp() : null
  const user = app && app.globalData && app.globalData.user
  const id = parseFrom(user && user.id) || getCachedUserId()
  if (!id) return path
  const source = user ? user.share_source : cachedSource(id)
  if (source && !/[?&]src=/.test(path)) {
    path += (path.includes('?') ? '&' : '?') + 'src=' + encodeURIComponent(source)
  }
  return path + (path.indexOf('?') === -1 ? '?' : '&') + 'from=' + id
}

// 微信分享在来源登记期间等待登记结果；同步路径仅用本人已确认的来源。
function card(details) {
  const app = typeof getApp === 'function' ? getApp() : null
  const build = () => Object.assign({}, details, {path: withFrom(details.path)})
  const result = build()
  if (app && (app.recordingSource || app.restoringProfile)) {
    // 冷启动的用户编号可能还没恢复，按本次登录凭证判断能否补齐分享参数。
    const auth = require('./auth')
    const token = auth.getToken()
    const id = app.globalData.user?.id || getCachedUserId()
    result.promise = Promise.all([app.recordingSource, app.restoringProfile]).then(() => {
      const current = app.globalData.user?.id || getCachedUserId()
      return token && token === auth.getToken() && (!id || id === current)
        ? build() : Object.assign({}, details)
    })
  }
  return result
}

// 运营配置的分享文案支持 {作品} 和 {赛事} 两个占位符；没有作品的页面用赛事名代替 {作品}
function shareTitle(template, names = {}) {
  const event = names.event || '龄花里赛事'
  const work = names.work || names.event || '龄花里作品'
  return String(template).replace(/\{(作品|赛事)\}/g, (_, key) => (key === '作品' ? work : event))
}

module.exports = {
  rememberEntry, readEntry, clearEntry, consumeEntry, rememberSignup, readSignup, clearSignup,
  shareTitle,
  parseFrom,
  fromQuery,
  captureLaunch,
  getLaunchFrom,
  withFrom, card, cacheProfile,
  cacheUserId,
  getCachedUserId,
  clearCachedUserId
}
