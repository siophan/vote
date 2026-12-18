#!/usr/bin/env node
// UI token check: no raw hex colors, no raw font sizes, no px font units in miniprogram wxss/wxml.
// Usage: node scripts/check_ui_tokens.js [paths...]   (default: miniprogram/)
const fs = require('fs')
const path = require('path')

const root = path.resolve(__dirname, '..')
const mpDir = path.join(root, 'miniprogram')
const appWxss = path.join(mpDir, 'app.wxss')
const exempt = JSON.parse(fs.readFileSync(path.join(__dirname, 'ui_token_exempt.json'), 'utf8'))

const HEX = /#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{4}|[0-9a-fA-F]{3})(?![0-9a-zA-Z_-])/g
const FUNC_COLOR = /\b(?:rgb|hsl)\(/gi
const FONT_SIZE = /(^|[;{\s"'])font-size\s*:\s*([^;}"']+)/gi
const FONT_SHORT = /(^|[;{\s"'])font\s*:\s*([^;}"']+)/gi
const COLOR_PROP = /(^|[;{\s"'])(color|background(?:-color)?|border(?:-[a-z-]+)?|outline(?:-color)?|fill|stroke|text-shadow|box-shadow)\s*:\s*([^;}"']+)/gi
// white is treated like #fff (allowed); transparent / inherit / currentColor are never flagged.
const NAMED = new Set(('black red orange green gray grey blue yellow purple pink brown gold silver navy teal olive maroon ' +
  'cyan magenta lime aqua fuchsia beige ivory coral tomato crimson salmon khaki violet indigo orchid plum tan snow ' +
  'azure bisque linen lavender turquoise chocolate firebrick darkred darkgreen darkblue darkgray darkgrey lightgray ' +
  'lightgrey lightblue lightgreen lightyellow lightpink skyblue royalblue steelblue hotpink goldenrod').split(' '))

function blank(m) { return m.replace(/[^\n]/g, ' ') }
// Blank out comments but keep newlines so line numbers stay correct.
function stripComments(src, isWxml) {
  return isWxml ? src.replace(/<!--[\s\S]*?-->/g, blank) : src.replace(/\/\*[\s\S]*?\*\//g, blank)
}

// Blank out the `page {}` and `.large {}` variable blocks of app.wxss (line numbers preserved).
function blankTokenBlocks(src) {
  return src.replace(/(^|\n)\s*(page|\.large)\s*\{[^}]*\}/g, blank)
}

function walk(p, out) {
  const st = fs.statSync(p)
  if (st.isDirectory()) {
    for (const n of fs.readdirSync(p)) walk(path.join(p, n), out)
  } else if (/\.(wxss|wxml)$/.test(p)) out.push(p)
}

function checkScope(scope, line, ok, file, report) {
  for (const m of scope.matchAll(HEX)) {
    const c = m[0].toLowerCase()
    if (c === '#fff' || c === '#ffffff' || ok.has(c)) continue
    report(file, line, 'color', m[0])
  }
  for (const m of scope.matchAll(FUNC_COLOR)) report(file, line, 'color', m[0] + '...)')
  for (const m of scope.matchAll(COLOR_PROP)) {
    const v = m[3].replace(/url\([^)]*\)/g, ' ').replace(/var\([^)]*\)/g, ' ')
    for (const w of v.toLowerCase().match(/[a-z]+/g) || []) {
      if (NAMED.has(w)) report(file, line, 'color', m[2] + ': ' + m[3].trim())
    }
  }
  const size = (kind, v) => {
    v = v.trim()
    if (/\d\s*px\b/.test(v)) report(file, line, 'px-font', kind + ': ' + v)
    else report(file, line, 'font-size', kind + ': ' + v)
  }
  for (const m of scope.matchAll(FONT_SIZE)) {
    const v = m[2].trim()
    if (v.includes('var(--fs-') || v === 'inherit') continue
    size('font-size', v)
  }
  for (const m of scope.matchAll(FONT_SHORT)) {
    const v = m[2].trim()
    if (v.includes('var(--fs-')) continue
    if (/\d(?:px|rpx|em|rem|pt|%)|\b(?:xx?-)?(?:small|large)\b|\b(?:medium|smaller|larger)\b/i.test(v)) size('font', v)
  }
}

function checkFile(src, file, report) {
  const isWxml = file.endsWith('.wxml')
  const rel = path.relative(mpDir, file)
  const ok = new Set((exempt[rel] || []).map(s => s.toLowerCase()))
  if (isWxml) {
    // style="..." / style='...' values, possibly spanning lines; report the starting line
    for (const m of src.matchAll(/style\s*=\s*("[^"]*"|'[^']*')/g)) {
      const line = src.slice(0, m.index).split('\n').length
      checkScope(m[1].slice(1, -1), line, ok, file, report)
    }
  } else {
    src.split('\n').forEach((l, i) => checkScope(l, i + 1, ok, file, report))
  }
}

const args = process.argv.slice(2)
const targets = args.length ? args.map(a => path.resolve(process.cwd(), a)) : [mpDir]
const missing = targets.filter((t) => !fs.existsSync(t))
if (missing.length) {
  for (const t of missing) console.error(`check_ui_tokens: path not found: ${path.relative(process.cwd(), t) || t}`)
  process.exit(2)
}
const files = []
for (const t of targets) walk(t, files)

let count = 0
function report(file, line, kind, text) {
  count++
  console.log(`${path.relative(root, file)}:${line}  ${kind}  ${text}`)
}

for (const f of files.sort()) {
  let src = stripComments(fs.readFileSync(f, 'utf8'), f.endsWith('.wxml'))
  if (path.resolve(f) === appWxss) src = blankTokenBlocks(src)
  checkFile(src, f, report)
}

console.log(count ? `\n${count} violation(s)` : 'OK: 0 violations')
process.exit(count ? 1 : 0)
