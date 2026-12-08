const { asset } = require('./assets')

// Design illustrations for submissions that have no video thumbnail.
const themes = [
  [/书法|笔墨|字帖|春联|挥毫/, 'culture'],
  [/太极|健步|八段锦|晨光拳影/, 'health'],
  [/家宴|年夜饭|饺子|菜谱|红烧|羊肉|面点/, 'food'],
  [/剪纸|手作|编织|刺绣/, 'craft'],
  [/才艺|舞蹈|广场舞|二胡|演唱|京剧|戏曲/, 'talent'],
  [/全家福|祖孙|孙女|孙子|家风/, 'family']
]

function workCover(work, eventCover) {
  if (work.cover_url) return work.cover_url
  const theme = themes.find(([pattern]) => pattern.test(work.title))
  return theme ? asset('category-' + theme[1] + '.webp') : eventCover
}

module.exports = workCover
