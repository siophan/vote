const access = require('./accessibility')

function toast(title) {
  wx.showToast({ title: String(title || ''), icon: 'none', duration: 2300 })
}

function errorToast(err) {
  // 用户在登录页选择暂不登录：不提示
  if (err && err.cancelled) return
  toast((err && err.message) || '出了点问题，请稍后再试')
}

function confirm(title, content, confirmText = '确定') {
  return new Promise((resolve) => {
    wx.showModal({
      title,
      content,
      confirmText,
      confirmColor: '#B5461A',
      cancelColor: '#78685b',
      success: (res) => resolve(!!res.confirm),
      fail: () => resolve(false)
    })
  })
}

// 只有一个「知道了」按钮的提示弹窗，关闭后 resolve
function notice(title, content) {
  return new Promise((resolve) => {
    wx.showModal({
      title,
      content,
      showCancel: false,
      confirmText: '知道了',
      confirmColor: '#B5461A',
      complete: () => resolve()
    })
  })
}

// 与后端一致的视频号链接校验，提前给出友好提示
// Same rules as the server (rules.normalize_video_url): https, a 视频号 host and a
// real path (a bare domain is a homepage, not a video).
function isChannelsUrl(value) {
  const match = /^https:\/\/([^/?#:]+)(?::\d+)?(\/[^?#]*)?([?#].*)?$/i.exec(String(value || '').trim())
  if (!match) return false
  const host = match[1].toLowerCase()
  const hostOk = host === 'weixin.qq.com' || /\.weixin\.qq\.com$/.test(host) || host === 'finder.video.qq.com'
  return hostOk && (match[2] || '').replace(/\/+$/, '') !== ''
}

// The link inside pasted text: a share caption around it, or Chinese glued to its
// end ("…/sph/abc快来看"), is dropped. A link is plain ASCII. Text without a link
// comes back trimmed, so the caller can still say what is wrong with it.
function channelsLink(text) {
  const value = String(text || '').trim()
  const found = value.match(/https?:\/\/[^\s<>"'，。；、）)]+/i)
  return found ? found[0].match(/^[\x21-\x7e]*/)[0] : value
}

// tab 页 onShow 时同步自定义 tabBar 高亮和大字模式（在无障碍设置里切换后回到 tab 页，tabBar 要立即跟上）
function syncTab(page, index) {
  if (typeof page.getTabBar === 'function' && page.getTabBar()) {
    page.getTabBar().setData({ selected: index, largeText: !!access.read().large_text })
  }
}

module.exports = { toast, errorToast, confirm, notice, isChannelsUrl, channelsLink, syncTab }
