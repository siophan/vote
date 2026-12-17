const api = require('../../utils/request')
const ui = require('../../utils/ui')
const share = require('../../utils/share')
const largeText = require('../../utils/large-text')

const covers = {
  warm: '/pages/invite-poster/art/warm.jpg',
  happy: '/pages/invite-poster/art/happy.jpg',
  gather: '/pages/invite-poster/art/gather.jpg'
}

function prepareStyle(style) {
  const copy = style.text || ''
  const split = copy.lastIndexOf('，') + 1
  return {
    ...style,
    cover: style.custom_cover || covers[style.key] || style.image_url,
    // 保存海报时远程封面加载不了（canvas 远程图片要配 downloadFile 域名），退回包内的插图
    fallbackCover: covers[style.key] || covers.warm,
    lead: copy.slice(0, split),
    ending: copy.slice(split)
  }
}

function loadImage(canvas, path) {
  return new Promise((resolve, reject) => {
    const image = canvas.createImage()
    image.onload = () => resolve(image)
    image.onerror = () => reject(new Error('image ' + path))
    image.src = path
  })
}

function loadCover(canvas, style) {
  if (style.cover === style.fallbackCover) return loadImage(canvas, style.cover)
  return loadImage(canvas, style.cover).catch((err) => {
    console.warn('poster cover fallback', err)
    return loadImage(canvas, style.fallbackCover)
  })
}

// The QR comes from the API: fetch it with wx.request (the request domain is already allowed)
// and keep a local copy, instead of wx.getImageInfo, which needs a downloadFile domain.
function localQr(url) {
  return new Promise((resolve, reject) => {
    wx.request({
      url,
      responseType: 'arraybuffer',
      success(res) {
        if (res.statusCode !== 200 || !res.data || !res.data.byteLength) return reject(new Error('qr ' + res.statusCode))
        const path = wx.env.USER_DATA_PATH + '/invite-qr.jpg'
        wx.getFileSystemManager().writeFile({ filePath: path, data: res.data, success: () => resolve(path), fail: reject })
      },
      fail: reject
    })
  })
}

function saveFailure(err) {
  const msg = (err && (err.errMsg || err.message)) || ''
  if (/auth deny|authorize/i.test(msg)) return ['需要相册权限', '请在小程序设置中开启「保存到相册」权限后重试。']
  if (/privacy|scope is not declared|errno":?112/i.test(msg)) return ['暂时无法保存', '保存到相册的权限还未开通，请先点击「发给好友」邀请。（' + msg + '）']
  if (/cancel/i.test(msg)) return null
  return ['海报保存失败', '请稍后重试，或点击「发给好友」邀请。' + (msg ? '（' + msg + '）' : '')]
}

function wrapCopy(ctx, style, width) {
  const lines = [[]]
  let used = 0
  for (const [part, color] of [[style.lead, '#33291f'], [style.ending, style.color_dark]]) {
    for (const char of part) {
      const advance = ctx.measureText(char).width
      if (used + advance > width && used > 0) {
        lines.push([])
        used = 0
      }
      lines[lines.length - 1].push({ char, color, advance })
      used += advance
    }
  }
  return lines
}

Page(Object.assign({}, largeText.mixin, {
  data: {
    poster: {},
    styles: [],
    selectedIdx: 0,
    activeStyle: null,
    initial: '龄',
    saving: false
  },

  onLoad() {
    this.load()
  },

  async load() {
    try {
      const poster = await api.get('/me/invite-poster', null, { auth: true })
      const styles = (poster.styles || []).map(prepareStyle)
      this.setData({
        poster,
        styles,
        selectedIdx: 0,
        activeStyle: styles[0] || null,
        initial: (poster.nickname || '龄').slice(0, 1)
      })
    } catch (err) {
      if (!err.cancelled) ui.errorToast(err)
    }
  },

  selectStyle(e) {
    const idx = Number(e.currentTarget.dataset.idx)
    const activeStyle = this.data.styles[idx]
    if (!activeStyle) return
    this.setData({ selectedIdx: idx, activeStyle })
  },

  copyCode() {
    const code = this.data.poster.invite_code
    if (!code) return
    wx.setClipboardData({ data: code, success: () => ui.toast('邀请码已复制') })
  },

  qrFailed() {
    this.setData({ 'poster.qr_url': '' })
  },

  async savePoster() {
    if (!this.data.poster.qr_url) return ui.toast('小程序码暂不可用，请使用发给好友')
    if (this.data.saving || !this.data.activeStyle) return
    this.setData({ saving: true })
    try {
      const tempPath = await this.renderCanvas()
      await new Promise((resolve, reject) => {
        wx.saveImageToPhotosAlbum({
          filePath: tempPath,
          success: resolve,
          fail: reject
        })
      })
      ui.toast('海报已保存到相册')
    } catch (err) {
      console.error('save poster', err)
      const failure = saveFailure(err)
      if (failure) ui.notice(failure[0], failure[1])
    } finally {
      this.setData({ saving: false })
    }
  },

  renderCanvas() {
    const { poster, activeStyle, initial } = this.data
    return new Promise((resolve, reject) => {
      const q = wx.createSelectorQuery().in(this)
      q.select('#posterCanvas')
        .fields({ node: true, size: true })
        .exec(async (res) => {
          try {
            const canvas = res && res[0] && res[0].node
            if (!canvas) return reject(new Error('canvas unavailable'))
            const width = 356
            const [cover, qr] = await Promise.all([
              loadCover(canvas, activeStyle),
              localQr(poster.qr_url).then((path) => loadImage(canvas, path))
            ])
            const ctx = canvas.getContext('2d')
            ctx.font = 'bold 15.75px sans-serif'
            const lines = wrapCopy(ctx, activeStyle, width - 27)
            const userY = 272 + 16 + lines.length * 24 + 24
            const qrY = userY + 24
            const height = qrY + 100
            canvas.width = width * 3
            canvas.height = height * 3
            ctx.scale(3, 3)
            const paper = ctx.createLinearGradient(0, 272, 0, height)
            paper.addColorStop(0, '#fffefb')
            paper.addColorStop(1, '#fff9f3')
            ctx.fillStyle = paper
            ctx.fillRect(0, 0, width, height)
            ctx.drawImage(cover, 0, 0, width, 272)
            ctx.font = 'bold 15.75px sans-serif'
            ctx.textBaseline = 'middle'
            lines.forEach((line, index) => {
              let x = (width - line.reduce((sum, item) => sum + item.advance, 0)) / 2
              for (const item of line) {
                ctx.fillStyle = item.color
                ctx.fillText(item.char, x, 300 + index * 24)
                x += item.advance
              }
            })

            ctx.font = 'bold 13.5px sans-serif'
            let name = poster.nickname || '银龄生活家'
            while (name.length > 1 && ctx.measureText(name).width > 140) {
              name = Array.from(name).slice(0, -2).join('') + '…'
            }
            const invite = '诚邀您一起参赛'
            const nameWidth = ctx.measureText(name).width
            const left = (width - 38 - nameWidth - ctx.measureText(invite).width) / 2
            ctx.fillStyle = activeStyle.color
            ctx.beginPath()
            ctx.arc(left + 15, userY, 15, 0, Math.PI * 2)
            ctx.fill()
            ctx.textAlign = 'center'
            ctx.fillStyle = '#ffffff'
            ctx.fillText(initial, left + 15, userY)
            ctx.textAlign = 'left'
            ctx.fillStyle = activeStyle.color_dark
            ctx.fillText(name, left + 36, userY)
            ctx.fillStyle = '#6b5c50'
            ctx.fillText(invite, left + 39 + nameWidth, userY)
            const tip = '扫码报名 · 一起参赛赢小红花'
            ctx.font = '12px sans-serif'
            const qrX = (width - 114 - ctx.measureText(tip).width) / 2
            ctx.fillStyle = '#ffffff'
            ctx.fillRect(qrX, qrY, 100, 100)
            ctx.strokeStyle = '#eee7dd'
            ctx.strokeRect(qrX + .5, qrY + .5, 99, 99)
            ctx.drawImage(qr, qrX + 5, qrY + 5, 90, 90)
            ctx.fillStyle = activeStyle.color_dark
            ctx.font = 'bold 14px sans-serif'
            ctx.fillText('长按识别二维码', qrX + 114, qrY + 42)
            ctx.fillStyle = '#7a6b5b'
            ctx.font = '12px sans-serif'
            ctx.fillText(tip, qrX + 114, qrY + 64)

            wx.canvasToTempFilePath({
              canvas,
              fileType: 'png',
              success: (r) => resolve(r.tempFilePath),
              fail: reject
            })
          } catch (e) {
            reject(e)
          }
        })
    })
  },

  onShareAppMessage() {
    const { poster, activeStyle } = this.data
    const basePath = '/pages/home/home' + (poster.invite_code ? '?invite_code=' + poster.invite_code : '')
    return {
      title: (activeStyle ? activeStyle.title + '｜' : '') + '花样银龄，和我一起参加龄花里赛事！',
      path: share.withFrom(basePath),
      imageUrl: activeStyle ? activeStyle.cover : ''
    }
  }
}))
