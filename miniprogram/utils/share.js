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

// 已登录时在路径后追加 from=<用户 id>
function withFrom(path) {
  const app = typeof getApp === 'function' ? getApp() : null
  const user = app && app.globalData && app.globalData.user
  if (!user || !user.id) return path
  return path + (path.indexOf('?') === -1 ? '?' : '&') + 'from=' + user.id
}

module.exports = { parseFrom, fromQuery, captureLaunch, getLaunchFrom, withFrom }
