// 分享归因：启动参数里的 from（分享者的用户 id）。
// 登录和点赞时带给后端；分享出去的路径带上自己的 id。
let launchFrom = null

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

// 缓存自己的用户 id：老用户启动后还没有页面读到 /me 时，分享路径也能带 from
function cacheUserId(id) {
  const parsed = parseFrom(id)
  if (!parsed) return
  try {
    wx.setStorageSync(USER_ID_KEY, parsed)
  } catch (e) {}
}

function getCachedUserId() {
  try {
    return parseFrom(wx.getStorageSync(USER_ID_KEY))
  } catch (e) {
    return null
  }
}

function clearCachedUserId() {
  try {
    wx.removeStorageSync(USER_ID_KEY)
  } catch (e) {}
}

// 已登录时在路径后追加 from=<用户 id>
function withFrom(path) {
  const app = typeof getApp === 'function' ? getApp() : null
  const user = app && app.globalData && app.globalData.user
  const id = parseFrom(user && user.id) || getCachedUserId()
  if (!id) return path
  return path + (path.indexOf('?') === -1 ? '?' : '&') + 'from=' + id
}

// 运营配置的分享文案支持 {作品} 和 {赛事} 两个占位符；没有作品的页面用赛事名代替 {作品}
function shareTitle(template, names = {}) {
  const event = names.event || '龄花里赛事'
  const work = names.work || names.event || '龄花里作品'
  return String(template).replace(/\{(作品|赛事)\}/g, (_, key) => (key === '作品' ? work : event))
}

module.exports = {
  shareTitle,
  parseFrom,
  fromQuery,
  captureLaunch,
  getLaunchFrom,
  withFrom,
  cacheUserId,
  getCachedUserId,
  clearCachedUserId
}
