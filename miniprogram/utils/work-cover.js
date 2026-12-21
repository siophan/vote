const { asset } = require('./assets')

// Scene illustrations (event-cover-NN.webp) grouped by theme. Works without their
// own cover pick one by id, so neighbouring cards in a list rarely look the same.
// The pools must not overlap: two works in different themes never share a picture.
const pools = {
  yangge: [111, 112, 113, 114, 115, 116, 117, 118, 119, 120],
  family: [16, 19, 20, 24, 28, 42, 63, 102, 104],
  talent: [1, 2, 3, 4, 5, 6, 21, 36, 60, 73, 74, 78, 107],
  health: [7, 8, 10, 34, 83, 84, 86],
  food: [11, 37, 38, 40, 41, 82, 87, 109],
  culture: [13, 14, 29, 72, 75, 79],
  travel: [9, 31, 91, 93, 95, 97, 99, 100]
}

// Checked in order against the work title, then the event title.
const themes = [
  [/秧歌|腰鼓|花灯|扭起来/, 'yangge'],
  [/书法|笔墨|字帖|春联|挥毫|剪纸|国画|刺绣|手作|编织/, 'culture'],
  [/家宴|年夜饭|饺子|菜谱|红烧|羊肉|面点|美食|药膳|面条/, 'food'],
  [/太极|健步|八段锦|晨光拳影|健身|养生|锻炼/, 'health'],
  [/才艺|表演|舞蹈|广场舞|二胡|演唱|唱歌|合唱|京剧|戏曲/, 'talent'],
  [/全家福|祖孙|孙女|孙子|家风|一家|团圆/, 'family'],
  [/旅行|出游|踏青|远方|风景/, 'travel']
]

function themeOf(text) {
  const hit = text && themes.find(([pattern]) => pattern.test(text))
  return hit ? hit[1] : ''
}

function workCover(work, eventCover) {
  if (work.cover_url) return work.cover_url
  const theme = themeOf(work.title) || themeOf(work.event || work.event_title)
  if (!theme) return eventCover
  const pool = pools[theme]
  const n = pool[Math.abs(Math.trunc(Number(work.id)) || 0) % pool.length]
  return asset('event-cover-' + (n < 10 ? '0' + n : n) + '.webp')
}

workCover.pools = pools
module.exports = workCover
