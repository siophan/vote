const { asset } = require('./assets')
const { getCachedUserId } = require('./share')
const defaults = { large_text: false, narration: false, checkin_notice: true }
function key() { return 'accessibility_' + (getCachedUserId() || 'guest') }
function read() {
  try { return Object.assign({}, defaults, wx.getStorageSync(key()) || {}) } catch (e) { return { ...defaults } }
}
function store(value) { wx.setStorageSync(key(), value) }
let player
function stop() { if (player) { player.destroy(); player = null } }
function speak(page) {
  stop()
  if (!read().narration) return
  player = wx.createInnerAudioContext()
  player.src = asset('guide-' + page + '.wav')
  player.play()
}
module.exports = { read, store, speak, stop }
