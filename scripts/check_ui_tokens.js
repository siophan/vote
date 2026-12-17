#!/usr/bin/env node
// UI token check: no raw hex colors, no raw font sizes, no px font units in miniprogram wxss/wxml.
// Usage: node scripts/check_ui_tokens.js [paths...]   (default: miniprogram/)
const fs = require('fs')
const path = require('path')

const root = path.resolve(__dirname, '..')
const mpDir = path.join(root, 'miniprogram')
const appWxss = path.join(mpDir, 'app.wxss')
const exempt = JSON.parse(fs.readFileSync(path.join(__dirname, 'ui_token_exempt.json'), 'utf8'))

const HEX = /#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?\b/g
const FONT_SIZE = /(^|[;{\s"'])font-size\s*:\s*([^;}"']+)/gi

// Blank out /* */ comments but keep newlines so line numbers stay correct.
function stripComments(src) {
  return src.replace(/\/\*[\s\S]*?\*\//g, m => m.replace(/[^\n]/g, ' '))
}

// Blank out the `page {}` and `.large {}` variable blocks of app.wxss (line numbers preserved).
function blankTokenBlocks(src) {
  return src.replace(/(^|\n)\s*(page|\.large)\s*\{[^}]*\}/g, m => m.replace(/[^\n]/g, ' '))
}

function walk(p, out) {
  const st = fs.statSync(p)
  if (st.isDirectory()) {
    for (const n of fs.readdirSync(p)) walk(path.join(p, n), out)
  } else if (/\.(wxss|wxml)$/.test(p)) out.push(p)
}

function checkText(text, file, isWxml, report) {
  const rel = path.relative(mpDir, file)
  const ok = new Set((exempt[rel] || []).map(s => s.toLowerCase()))
  const lines = text.split('\n')
  lines.forEach((line, i) => {
    let scope = line
    if (isWxml) {
      const parts = []
      line.replace(/style\s*=\s*("[^"]*"|'[^']*')/g, (m, v) => { parts.push(v.slice(1, -1)); return m })
      if (!parts.length) return
      scope = parts.join(' ')
    }
    for (const m of scope.matchAll(HEX)) {
      const c = m[0].toLowerCase()
      if (c === '#fff' || c === '#ffffff' || ok.has(c)) continue
      report(file, i + 1, 'color', m[0])
    }
    for (const m of scope.matchAll(FONT_SIZE)) {
      const v = m[2].trim()
      if (v.includes('var(--fs-') || v === 'inherit') continue
      if (/\d\s*px\b/.test(v)) report(file, i + 1, 'px-font', 'font-size: ' + v)
      else report(file, i + 1, 'font-size', 'font-size: ' + v)
    }
  })
}

const args = process.argv.slice(2)
const targets = args.length ? args.map(a => path.resolve(process.cwd(), a)) : [mpDir]
const files = []
for (const t of targets) walk(t, files)

let count = 0
function report(file, line, kind, text) {
  count++
  console.log(`${path.relative(root, file)}:${line}  ${kind}  ${text}`)
}

for (const f of files.sort()) {
  let src = stripComments(fs.readFileSync(f, 'utf8'))
  if (path.resolve(f) === appWxss) src = blankTokenBlocks(src)
  checkText(src, f, f.endsWith('.wxml'), report)
}

console.log(count ? `\n${count} violation(s)` : 'OK: 0 violations')
process.exit(count ? 1 : 0)
