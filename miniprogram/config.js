// 运行环境配置。
// - 开发者工具模拟器里的开发版：连本机后端（server 的 dev 服务，端口 8001）
// - 真机上的开发版 / 预览、体验版、正式版：连线上 linghuali.hemogundam.com
//   （上传的开发版在手机上访问不到 127.0.0.1）
const LOCAL = {
  // 与 Windows 本地启动器的 WECHAT_MOCK_LOGIN 配套。
  MOCK_LOGIN: true,
  API_BASE: 'http://127.0.0.1:8001/api/v1',
  ASSET_BASE: 'http://127.0.0.1:8001/static/assets/'
}
const ONLINE = {
  MOCK_LOGIN: false,
  API_BASE: 'https://linghuali.hemogundam.com/api/v1',
  ASSET_BASE: 'https://linghuali.hemogundam.com/static/assets/'
}

let envVersion = 'develop'
try {
  envVersion = wx.getAccountInfoSync().miniProgram.envVersion || 'develop'
} catch (e) {}

let inDevtools = false
try {
  const info = wx.getDeviceInfo ? wx.getDeviceInfo() : wx.getSystemInfoSync()
  inDevtools = info.platform === 'devtools'
} catch (e) {}

// 康养服务（底栏「服务」、服务详情、预约）暂不上线：按审核时的版本内容隐藏入口。
// 恢复时改成 true，并把 pages/services/services 加回 app.json 的 tabBar.list、
// 把服务入口加回 pages/yangge/tabs.wxml，再发新版本提审。
const SERVICES_ENABLED = false

module.exports = Object.assign({ SERVICES_ENABLED, QR_ENV: envVersion === 'release' ? 'release' : 'trial' }, envVersion === 'develop' && inDevtools ? LOCAL : ONLINE)
