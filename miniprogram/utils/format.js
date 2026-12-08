const eventCategoryNames = { '亲情': '家庭亲情', '才艺': '才艺舞台', '文化': '怀旧金曲', '美食': '美食食养', '手作': '手作民俗', '健康': '健康活力' }

function eventCategory(name) {
  return eventCategoryNames[name] || name
}

function number(value) {
  const n = Number(value || 0)
  return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

// 分 → 元，39.90
function yuan(fen) {
  return (Math.round(Number(fen || 0)) / 100).toFixed(2)
}

function pad(n) {
  return n < 10 ? '0' + n : String(n)
}

// ISO8601 → 2026-11-26 14:03
function datetime(iso) {
  if (!iso) return ''
  // ISO8601 带 T 的格式在 iOS / Android 上都能直接解析；去掉微秒避免个别机型失败
  const d = new Date(String(iso).replace(/(\.\d{3})\d+/, '$1'))
  if (isNaN(d.getTime())) return String(iso).slice(0, 16).replace('T', ' ')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function date(iso) {
  return datetime(iso).slice(0, 10)
}

// ISO8601（带时区偏移）→ 北京时间 2026-11-26 14:03，不受手机时区影响
function beijingDatetime(iso) {
  if (!iso) return ''
  const t = new Date(String(iso).replace(/(\.\d{3})\d+/, '$1')).getTime()
  if (isNaN(t)) return ''
  const d = new Date(t + 8 * 3600 * 1000)
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`
}

// 北京日期 2026-11-26，用来判断「今天」是否已打卡
function chinaDay(now) {
  return new Date((now || Date.now()) + 8 * 3600 * 1000).toISOString().slice(0, 10)
}

const SUBMISSION_STATUS = {
  pending: { text: '审核中', tone: 'wait' },
  approved: { text: '已通过', tone: 'ok' },
  rejected: { text: '未通过', tone: 'bad' }
}

module.exports = { number, yuan, datetime, date, beijingDatetime, chinaDay, eventCategory, SUBMISSION_STATUS }
