const format = require('./format')

function decorate(item) {
  const date = item.starts_at ? format.beijingDatetime(item.starts_at) : ''
  const today = format.chinaDay()
  const distance = date ? Math.round((Date.parse(date.slice(0, 10) + 'T00:00:00Z') - Date.parse(today + 'T00:00:00Z')) / 86400000) : 0
  let when = date ? date.slice(5).replace('-', '/') : ''
  if (date) {
    const hour = date.slice(11)
    const day = new Date(today + 'T00:00:00Z').getUTCDay() || 7
    if (item.kind === 'course' && distance >= 0 && distance <= 7 - day) {
      when = '本周' + '日一二三四五六'[new Date(date.slice(0, 10) + 'T00:00:00Z').getUTCDay()] + ' ' + hour
    } else if (distance === 0 || distance === 1) {
      when = (distance === 0 ? '今' : '明') + (Number(hour.slice(0, 2)) >= 18 ? '晚 ' : '天 ') + hour
    }
  }
  const money = item.price_cents / 100
  return { ...item, when, name: item.author ? item.author + '《' + item.work_title + '》' : item.title,
    price: Number.isInteger(money) ? format.number(money) : format.yuan(item.price_cents).replace(/0$/, ''),
    audience: item.viewers >= 10000 ? (item.viewers / 10000).toFixed(1).replace(/\.0$/, '') + '万人在看' : format.number(item.viewers) + ' 人在看' }
}
function openRoom(item) {
  if (!item.room_appid || item.state !== 'live') return false
  wx.navigateToMiniProgram({ appId: item.room_appid, path: item.room_path || '',
    fail: err => { if (!/cancel/.test(err.errMsg || '')) wx.showToast({ title: '暂时无法打开直播间', icon: 'none' }) } })
  return true
}
function addCalendar(item) {
  if (!wx.addPhoneCalendar) return wx.showToast({ title: '请在支持日历的微信中添加提醒', icon: 'none' })
  const start = Date.parse(item.starts_at) / 1000
  wx.addPhoneCalendar({ title: item.title, startTime: start, endTime: start + 3600, alarm: true, alarmOffset: 0,
    fail: e => { if (!/cancel/i.test(e.errMsg || '')) wx.showToast({ title: '请检查手机日历权限', icon: 'none' }) } })
}
module.exports = { decorate, openRoom, addCalendar }
