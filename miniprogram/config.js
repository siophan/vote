// 运行环境配置。
// - 开发者工具模拟器里的开发版：连本机后端（server 的 dev 服务，端口 8001）
// - 真机上的开发版 / 预览、体验版、正式版：连线上 vote.jh8.ai
//   （上传的开发版在手机上访问不到 127.0.0.1）
const LOCAL = {
  API_BASE: 'http://127.0.0.1:8001/api/v1',
  ASSET_BASE: 'http://127.0.0.1:8001/static/assets/'
}
const ONLINE = {
  API_BASE: 'https://vote.jh8.ai/api/v1',
  ASSET_BASE: 'https://vote.jh8.ai/static/assets/'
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

module.exports = envVersion === 'develop' && inDevtools ? LOCAL : ONLINE
